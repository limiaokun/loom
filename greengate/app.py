"""FastAPI application for the GreenGate MVP."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from greengate import __version__
from greengate.classify import classify_failure
from greengate.evidence import build_evidence
from greengate.store import RunStore
from greengate.webhook import parse_workflow_run, verify_signature

ROOT = Path(__file__).resolve().parents[1]
WEB_INDEX = ROOT / "web" / "index.html"


@dataclass(frozen=True)
class Settings:
    webhook_secret: str
    db_path: Path
    host: str = "127.0.0.1"
    port: int = 8790

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            webhook_secret=os.getenv("GREENGATE_WEBHOOK_SECRET", ""),
            db_path=Path(os.getenv("GREENGATE_DB", ".greengate/greengate.sqlite3")),
            host=os.getenv("GREENGATE_HOST", "127.0.0.1"),
            port=int(os.getenv("GREENGATE_PORT", "8790")),
        )


class ClassifyRequest(BaseModel):
    logs: str = Field(min_length=1)
    job_name: str | None = None


def _run_dict(record: Any) -> dict[str, Any]:
    return record.to_dict()


def create_app(settings: Settings | None = None, store: RunStore | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = store or RunStore(settings.db_path)

    app = FastAPI(
        title="GreenGate",
        version=__version__,
        description="AI CI repair with evidence-backed Draft PRs",
    )
    app.state.settings = settings
    app.state.store = store

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/")
    def index() -> Any:
        if WEB_INDEX.is_file():
            return FileResponse(WEB_INDEX)
        return JSONResponse({"name": "GreenGate", "version": __version__})

    @app.post("/webhook/github")
    async def github_webhook(request: Request) -> JSONResponse:
        body = await request.body()
        signature = request.headers.get("X-Hub-Signature-256")
        if not verify_signature(settings.webhook_secret, body, signature):
            raise HTTPException(status_code=401, detail="invalid_signature")
        event = request.headers.get("X-GitHub-Event", "")
        if event != "workflow_run":
            return JSONResponse({"ok": True, "ignored": True, "reason": "event"}, status_code=202)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="invalid_json") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="invalid_payload")
        try:
            failure = parse_workflow_run(
                payload, delivery_id=request.headers.get("X-GitHub-Delivery")
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if failure is None:
            return JSONResponse(
                {"ok": True, "ignored": True, "reason": "not_a_failed_workflow"},
                status_code=202,
            )
        record = store.create_run(failure, payload=payload)
        return JSONResponse({"ok": True, "run": _run_dict(record)}, status_code=202)

    @app.get("/api/runs")
    def list_runs(limit: int = 50) -> dict[str, Any]:
        return {"runs": [_run_dict(record) for record in store.list_runs(limit=limit)]}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(record)}

    @app.post("/api/runs/{run_id}/classify")
    def classify(run_id: str, payload: ClassifyRequest) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        assessment = classify_failure(payload.logs, job_name=payload.job_name)
        failure_payload = store.get_payload(run_id) or {}
        # Reconstruct enough of the original failure to build evidence.
        from greengate.models import WorkflowFailure

        failure = WorkflowFailure(
            repository=record.repository,
            workflow_name=record.workflow_name,
            workflow_run_id=record.workflow_run_id,
            run_url=record.run_url,
            branch=record.branch,
            sha=record.sha,
            conclusion=record.conclusion,
            event=(failure_payload.get("workflow_run") or {}).get("event")
            if isinstance(failure_payload.get("workflow_run"), dict)
            else None,
            actor=None,
            delivery_id=None,
            received_at=record.created_at,
        )
        evidence = replace(
            build_evidence(
                failure,
                assessment,
                log_text=payload.logs,
                sandbox_mode="not_started",
            ),
            run_id=record.id,
        )
        updated = store.update_assessment(
            run_id, assessment, evidence=evidence.to_dict(), status="classified"
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {
            "run": _run_dict(updated),
            "assessment": assessment.to_dict(),
            "evidence_digest": evidence.digest(),
        }

    return app
