"""FastAPI application for the GreenGate MVP."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from greengate import __version__
from greengate.classify import classify_failure
from greengate.evidence import build_evidence
from greengate.runner import Runner, RunSettings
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
    auto_process: bool = False
    agent_backend: str = "codex"
    agent_model: str = ""
    agent_command: str = ""
    agent_env_allowlist: tuple[str, ...] = ()
    test_command: str = ""
    dry_run: bool = False
    sandbox_policy: str = "required"
    sandbox_image: str = "greengate-sandbox:latest"
    sandbox_network: str = "none"
    rerun_flaky: bool = True

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            webhook_secret=os.getenv("GREENGATE_WEBHOOK_SECRET", ""),
            db_path=Path(os.getenv("GREENGATE_DB", ".greengate/greengate.sqlite3")),
            host=os.getenv("GREENGATE_HOST", "127.0.0.1"),
            port=int(os.getenv("GREENGATE_PORT", "8790")),
            auto_process=os.getenv("GREENGATE_AUTO_PROCESS", "1").lower()
            in {"1", "true", "yes", "on"},
            agent_backend=os.getenv("GREENGATE_AGENT_BACKEND", "codex"),
            agent_model=os.getenv("GREENGATE_AGENT_MODEL", ""),
            agent_command=os.getenv("GREENGATE_AGENT_COMMAND", ""),
            agent_env_allowlist=tuple(
                item.strip()
                for item in os.getenv("GREENGATE_AGENT_ENV_ALLOWLIST", "").split(",")
                if item.strip()
            ),
            test_command=os.getenv("GREENGATE_TEST_COMMAND", ""),
            dry_run=os.getenv("GREENGATE_DRY_RUN", "").lower() in {"1", "true", "yes", "on"},
            sandbox_policy=os.getenv("GREENGATE_SANDBOX_POLICY", "required"),
            sandbox_image=os.getenv("GREENGATE_SANDBOX_IMAGE", "greengate-sandbox:latest"),
            sandbox_network=os.getenv("GREENGATE_SANDBOX_NETWORK", "none"),
            rerun_flaky=os.getenv("GREENGATE_RERUN_FLAKY", "1").lower()
            not in {"0", "false", "no", "off"},
        )


class ClassifyRequest(BaseModel):
    logs: str = Field(min_length=1)
    job_name: str | None = None


class ApproveRequest(BaseModel):
    note: str | None = None
    actor: str = "operator"


def _run_dict(record: Any) -> dict[str, Any]:
    return record.to_dict()


def create_app(
    settings: Settings | None = None,
    store: RunStore | None = None,
    runner: Runner | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = store or RunStore(settings.db_path)
    runner = runner or Runner(
        store,
        RunSettings(
            agent_backend=settings.agent_backend,
            agent_model=settings.agent_model,
            agent_command=settings.agent_command,
            env_allowlist=settings.agent_env_allowlist,
            test_command=settings.test_command,
            dry_run=settings.dry_run,
            sandbox_policy=settings.sandbox_policy,
            sandbox_image=settings.sandbox_image,
            sandbox_network=settings.sandbox_network,
            rerun_flaky=settings.rerun_flaky,
        ),
    )

    app = FastAPI(
        title="GreenGate",
        version=__version__,
        description="AI CI repair with evidence-backed Draft PRs",
    )
    app.state.settings = settings
    app.state.store = store
    app.state.runner = runner

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/")
    def index() -> Any:
        if WEB_INDEX.is_file():
            return FileResponse(WEB_INDEX)
        return JSONResponse({"name": "GreenGate", "version": __version__})

    @app.post("/webhook/github")
    async def github_webhook(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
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
        if settings.auto_process and record.status == "received":
            background_tasks.add_task(runner.process, record.id)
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

    @app.post("/api/runs/{run_id}/process")
    def process(run_id: str) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        updated = runner.process(run_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(updated)}

    @app.get("/api/runs/{run_id}/patch")
    def get_patch(run_id: str) -> JSONResponse:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        patch_text = store.get_patch(run_id)
        if patch_text is None:
            raise HTTPException(status_code=404, detail="patch_not_found")
        return JSONResponse({"run_id": run_id, "patch": patch_text})

    @app.post("/api/runs/{run_id}/approve")
    def approve(run_id: str, payload: ApproveRequest) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if record.approval_status != "pending":
            raise HTTPException(status_code=409, detail="approval_not_pending")
        updated = runner.approve(run_id, actor=payload.actor, note=payload.note)
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(updated)}

    @app.post("/api/runs/{run_id}/reject")
    def reject(run_id: str, payload: ApproveRequest) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if record.approval_status != "pending":
            raise HTTPException(status_code=409, detail="approval_not_pending")
        updated = runner.reject(run_id, actor=payload.actor, note=payload.note)
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(updated)}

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
