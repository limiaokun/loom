"""FastAPI application for the GreenGate MVP."""

from __future__ import annotations

import hmac
import json
import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from greengate import __version__
from greengate.classify import classify_failure
from greengate.eval import build_eval
from greengate.evidence import build_evidence
from greengate.github import check_client_for_repository, client_for_repository
from greengate.models import EvidenceBundle
from greengate.pr_gate import verify_pr_and_check
from greengate.predicate import build_statement, statement_digest
from greengate.runner import Runner, RunSettings
from greengate.sandbox import docker_available
from greengate.store import RunStore
from greengate.usage import build_usage
from greengate.verifier import verify_patch
from greengate.webhook import (
    parse_workflow_run,
    parse_workflow_run_result,
    verify_signature,
)

ROOT = Path(__file__).resolve().parents[1]
WEB_INDEX = ROOT / "web" / "index.html"
_FINAL_STATUSES = frozenset(
    {"pr_opened", "approval_required", "approved", "resolved", "processing"}
)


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
    agent_clear_proxy: bool = True
    git_transport: str = "auto"
    public_url: str = ""
    verify_api_token: str = ""
    verify_roots: tuple[str, ...] = ()
    auto_verify_pr: bool = False
    sandbox_policy: str = "required"
    sandbox_image: str = "greengate-sandbox:latest"
    sandbox_network: str = "none"
    rerun_flaky: bool = True
    max_tokens: int = 0
    verification_enabled: bool = True
    verification_runs: int = 3
    verification_negative_runs: int = 1
    allow_test_changes: bool = False
    cost_per_1k_tokens: float = 0.0
    max_cost_usd: float = 0.0
    approval_token: str = ""
    api_token: str = ""
    allowed_repositories: tuple[str, ...] = ()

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
            agent_clear_proxy=os.getenv("GREENGATE_AGENT_CLEAR_PROXY", "1").lower()
            not in {"0", "false", "no", "off"},
            git_transport=os.getenv("GREENGATE_GIT_TRANSPORT", "auto"),
            public_url=os.getenv("GREENGATE_PUBLIC_URL", ""),
            verify_api_token=os.getenv("GREENGATE_VERIFY_API_TOKEN", ""),
            verify_roots=tuple(
                item.strip()
                for item in os.getenv("GREENGATE_VERIFY_ROOTS", "").split(",")
                if item.strip()
            ),
            auto_verify_pr=os.getenv("GREENGATE_AUTO_VERIFY_PR", "").lower()
            in {"1", "true", "yes", "on"},
            sandbox_policy=os.getenv("GREENGATE_SANDBOX_POLICY", "required"),
            sandbox_image=os.getenv("GREENGATE_SANDBOX_IMAGE", "greengate-sandbox:latest"),
            sandbox_network=os.getenv("GREENGATE_SANDBOX_NETWORK", "none"),
            rerun_flaky=os.getenv("GREENGATE_RERUN_FLAKY", "1").lower()
            not in {"0", "false", "no", "off"},
            max_tokens=int(os.getenv("GREENGATE_MAX_TOKENS", "0") or "0"),
            verification_enabled=os.getenv("GREENGATE_VERIFICATION_ENABLED", "1").lower()
            not in {"0", "false", "no", "off"},
            verification_runs=int(os.getenv("GREENGATE_VERIFY_RUNS", "3") or "3"),
            verification_negative_runs=int(os.getenv("GREENGATE_VERIFY_NEGATIVE_RUNS", "1") or "1"),
            allow_test_changes=os.getenv("GREENGATE_ALLOW_TEST_CHANGES", "").lower()
            in {"1", "true", "yes", "on"},
            cost_per_1k_tokens=float(os.getenv("GREENGATE_COST_PER_1K_TOKENS", "0") or "0"),
            max_cost_usd=float(os.getenv("GREENGATE_MAX_COST_USD", "0") or "0"),
            approval_token=os.getenv("GREENGATE_APPROVAL_TOKEN", ""),
            api_token=os.getenv("GREENGATE_API_TOKEN", ""),
            allowed_repositories=tuple(
                item.strip().lower()
                for item in os.getenv("GREENGATE_ALLOWED_REPOSITORIES", "").split(",")
                if item.strip()
            ),
        )


class ClassifyRequest(BaseModel):
    logs: str = Field(min_length=1)
    job_name: str | None = None


class VerifyRequest(BaseModel):
    repo_path: str = Field(min_length=1)
    patch: str = Field(min_length=1)
    test_command: str | None = None
    runs: int = Field(default=3, ge=1, le=10)
    negative_runs: int = Field(default=1, ge=1, le=10)
    allow_test_changes: bool = False


class ApproveRequest(BaseModel):
    note: str | None = None
    actor: str = "operator"


def _run_dict(record: Any) -> dict[str, Any]:
    return record.to_dict()


_AGENT_EXECUTABLES = {
    "claude-code": "claude",
    "codex": "codex",
    "cursor-agent": "cursor-agent",
    "deepseek-harness": "dsh",
}


def _agent_installed(backend: str, command: str) -> bool:
    if command.strip():
        candidate = Path(command.strip().strip('"').strip("'"))
        if candidate.is_file() or shutil.which(command.strip()):
            return True
    name = _AGENT_EXECUTABLES.get(backend)
    return bool(name and shutil.which(name))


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
            clear_proxy=settings.agent_clear_proxy,
            git_transport=settings.git_transport,
            public_url=settings.public_url,
            sandbox_policy=settings.sandbox_policy,
            sandbox_image=settings.sandbox_image,
            sandbox_network=settings.sandbox_network,
            rerun_flaky=settings.rerun_flaky,
            max_tokens=settings.max_tokens,
            verification_enabled=settings.verification_enabled,
            verification_runs=settings.verification_runs,
            verification_negative_runs=settings.verification_negative_runs,
            allow_test_changes=settings.allow_test_changes,
            cost_per_1k_tokens=settings.cost_per_1k_tokens,
            max_cost_usd=settings.max_cost_usd,
        ),
        check_client_factory=check_client_for_repository,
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
        try:
            store.list_runs(limit=1)
            db_ok = True
        except Exception:  # noqa: BLE001
            db_ok = False
        return {"ok": db_ok, "version": __version__, "db": db_ok}

    @app.get("/metrics")
    def metrics() -> PlainTextResponse:
        runs = store.list_runs(limit=200)
        status_counts: dict[str, int] = {}
        class_counts: dict[str, int] = {}
        for record in runs:
            status_counts[record.status] = status_counts.get(record.status, 0) + 1
            class_counts[record.failure_class] = class_counts.get(record.failure_class, 0) + 1
        lines = [f"greengate_runs_total {len(runs)}"]
        lines += [
            f'greengate_runs{{status="{status}"}} {count}'
            for status, count in sorted(status_counts.items())
        ]
        lines += [
            f'greengate_failure_class{{class="{failure}"}} {count}'
            for failure, count in sorted(class_counts.items())
        ]
        lines.append(
            "greengate_approvals_pending "
            f"{sum(1 for record in runs if record.approval_status == 'pending')}"
        )
        return PlainTextResponse("\n".join(lines) + "\n")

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
        try:
            payload = json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="invalid_json") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="invalid_payload")
        if event == "pull_request":
            if not settings.auto_verify_pr:
                return JSONResponse(
                    {"ok": True, "ignored": True, "reason": "pr_verification_disabled"},
                    status_code=202,
                )
            action = payload.get("action")
            if action not in {"opened", "synchronize", "reopened", "ready_for_review"}:
                return JSONResponse(
                    {"ok": True, "ignored": True, "reason": "pr_action"},
                    status_code=202,
                )
            pr = payload.get("pull_request")
            repo = payload.get("repository")
            repo_name = repo.get("full_name") if isinstance(repo, dict) else None
            number = pr.get("number") if isinstance(pr, dict) else None
            head_repo = (pr.get("head") or {}).get("repo") if isinstance(pr, dict) else None
            head_name = head_repo.get("full_name") if isinstance(head_repo, dict) else None
            if not repo_name or not number:
                raise HTTPException(status_code=400, detail="invalid_pull_request")
            if (
                settings.allowed_repositories
                and str(repo_name).lower() not in settings.allowed_repositories
            ):
                return JSONResponse(
                    {"ok": True, "ignored": True, "reason": "repository_not_allowed"},
                    status_code=202,
                )
            if head_name and str(head_name).lower() != str(repo_name).lower():
                return JSONResponse(
                    {"ok": True, "ignored": True, "reason": "fork_pr"},
                    status_code=202,
                )
            background_tasks.add_task(
                verify_pr_and_check,
                int(number),
                client=client_for_repository(str(repo_name)),
                test_command=settings.test_command,
                runs=settings.verification_runs,
                negative_runs=settings.verification_negative_runs,
                allow_test_changes=settings.allow_test_changes,
                public_url=settings.public_url,
            )
            return JSONResponse(
                {"ok": True, "queued": True, "pull_request": int(number)},
                status_code=202,
            )
        if event != "workflow_run":
            return JSONResponse({"ok": True, "ignored": True, "reason": "event"}, status_code=202)
        result = parse_workflow_run_result(payload)
        repo_name = None
        repository_obj = payload.get("repository")
        if isinstance(repository_obj, dict):
            repo_name = repository_obj.get("full_name")
        if (
            settings.allowed_repositories
            and repo_name
            and str(repo_name).lower() not in settings.allowed_repositories
        ):
            return JSONResponse(
                {"ok": True, "ignored": True, "reason": "repository_not_allowed"},
                status_code=202,
            )
        if result is not None and result["conclusion"] == "success":
            existing = store.get_by_workflow(result["repository"], result["workflow_run_id"])
            if existing is not None and existing.status in {
                "received",
                "classified",
                "rerun_requested",
                "rerun_failed",
            }:
                updated = store.update_from_webhook(
                    existing.id,
                    conclusion="success",
                    run_attempt=result["run_attempt"],
                    status="resolved",
                    payload=payload,
                )
                store.add_event(existing.id, "resolved", "workflow succeeded after rerun")
                return JSONResponse(
                    {"ok": True, "run": _run_dict(updated) if updated else None},
                    status_code=202,
                )
            return JSONResponse(
                {"ok": True, "ignored": True, "reason": "success_not_tracked"},
                status_code=202,
            )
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
        if failure.branch and failure.branch.startswith(("greengate/", "bot/")):
            return JSONResponse(
                {"ok": True, "ignored": True, "reason": "bot_branch"},
                status_code=202,
            )
        record = store.create_run(failure, payload=payload)
        if record.status == "received":
            store.add_event(
                record.id,
                "received",
                f"{failure.workflow_name} failed on {failure.branch or 'default'}",
            )
        if settings.auto_process and record.status == "received":
            background_tasks.add_task(runner.process, record.id)
        return JSONResponse({"ok": True, "run": _run_dict(record)}, status_code=202)

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        runs = store.list_runs(limit=200)
        by_status: dict[str, int] = {}
        by_class: dict[str, int] = {}
        for record in runs:
            by_status[record.status] = by_status.get(record.status, 0) + 1
            by_class[record.failure_class] = by_class.get(record.failure_class, 0) + 1
        return {
            "ok": True,
            "version": __version__,
            "runs": len(runs),
            "by_status": by_status,
            "by_class": by_class,
            "settings": {
                "agent_backend": settings.agent_backend,
                "agent_model": settings.agent_model or "(default)",
                "git_transport": settings.git_transport,
                "public_url": settings.public_url or None,
                "verify_api_enabled": bool(settings.verify_api_token and settings.verify_roots),
                "auto_verify_pr": settings.auto_verify_pr,
                "sandbox_policy": settings.sandbox_policy,
                "sandbox_image": settings.sandbox_image,
                "test_command": settings.test_command or None,
                "auto_process": settings.auto_process,
                "dry_run": settings.dry_run,
                "max_tokens": settings.max_tokens,
                "verification_enabled": settings.verification_enabled,
                "verification_runs": settings.verification_runs,
                "verification_negative_runs": settings.verification_negative_runs,
                "allow_test_changes": settings.allow_test_changes,
                "cost_per_1k_tokens": settings.cost_per_1k_tokens,
                "max_cost_usd": settings.max_cost_usd,
                "approval_token_required": bool(settings.approval_token),
                "api_token_required": bool(settings.api_token),
                "allowed_repositories": list(settings.allowed_repositories),
                "agent_installed": _agent_installed(settings.agent_backend, settings.agent_command),
            },
            "docker_available": docker_available(),
        }

    @app.get("/api/usage")
    def usage(days: int = 30) -> dict[str, Any]:
        return build_usage(store, days)

    @app.get("/api/eval")
    def eval_summary(days: int = 30) -> dict[str, Any]:
        return build_eval(store, days)

    @app.get("/api/runs")
    def list_runs(
        limit: int = 50,
        offset: int = 0,
        sort: str = "created_at",
        order: str = "desc",
        status: str | None = None,
        failure_class: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        if status or failure_class or q:
            # Filtering is Python-side over at most 200 runs ordered by the requested
            # sort/order, so filtered totals only cover that 200-run window.
            runs = store.list_runs(limit=200, order=order, order_by=sort)
            if status:
                runs = [r for r in runs if r.status == status]
            if failure_class:
                runs = [r for r in runs if r.failure_class == failure_class]
            if q:
                needle = q.lower()
                runs = [
                    r
                    for r in runs
                    if needle in r.repository.lower()
                    or needle in r.workflow_name.lower()
                    or needle in r.id.lower()
                ]
            total = len(runs)
            page = runs[offset : offset + limit]
        else:
            total = store.count_runs()
            page = store.list_runs(limit=limit, offset=offset, order=order, order_by=sort)
        return {
            "runs": [_run_dict(record) for record in page],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/runs/{run_id}/events")
    def get_events(run_id: str) -> dict[str, Any]:
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"events": store.list_events(run_id)}

    @app.post("/api/runs/{run_id}/verify-evidence")
    def verify_evidence(run_id: str, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not record.evidence:
            raise HTTPException(status_code=409, detail="evidence_missing")
        try:
            bundle = EvidenceBundle(**record.evidence)
        except TypeError as exc:
            raise HTTPException(status_code=422, detail=f"evidence_invalid: {exc}") from exc
        recomputed = bundle.digest()
        stored_digest = record.evidence_digest or record.evidence.get("evidence_digest")
        digest_ok = bool(stored_digest) and hmac.compare_digest(str(stored_digest), recomputed)
        patch_text = store.get_patch(run_id) or ""
        patch_ok = True
        if bundle.patch_sha256:
            import hashlib

            patch_ok = hashlib.sha256(patch_text.encode()).hexdigest() == bundle.patch_sha256
        return {
            "ok": digest_ok and patch_ok,
            "evidence_digest": recomputed,
            "stored_digest": stored_digest,
            "digest_matches": digest_ok,
            "patch_sha256_matches": patch_ok,
        }

    @app.post("/api/runs/{run_id}/retry")
    def retry(run_id: str, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if record.status in _FINAL_STATUSES:
            raise HTTPException(status_code=409, detail="run_already_finalized")
        if not store.reset_for_retry(run_id):
            raise HTTPException(status_code=409, detail="run_not_retryable")
        store.add_event(run_id, "retry_requested", "retry requested from API")
        updated = runner.process(run_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(updated)}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(record)}

    @app.post("/api/runs/{run_id}/process")
    def process(run_id: str, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        updated = runner.process(run_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="not_found")
        return {"run": _run_dict(updated)}

    @app.get("/api/runs/{run_id}/predicate")
    def get_predicate(run_id: str, request: Request) -> JSONResponse:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        verification = ((record.evidence or {}).get("metadata") or {}).get("verification")
        predicate = verification.get("predicate") if isinstance(verification, dict) else None
        if not isinstance(predicate, dict):
            raise HTTPException(status_code=404, detail="predicate_not_found")
        headers = {"Content-Disposition": f'attachment; filename="greengate-{run_id}.intoto.json"'}
        return JSONResponse(predicate, headers=headers)

    @app.get("/api/runs/{run_id}/evidence")
    def get_evidence(run_id: str, request: Request, download: bool = False) -> JSONResponse:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if not record.evidence:
            raise HTTPException(status_code=409, detail="evidence_missing")
        try:
            bundle = EvidenceBundle(**record.evidence)
        except TypeError as exc:
            raise HTTPException(status_code=422, detail=f"evidence_invalid: {exc}") from exc
        payload = dict(record.evidence)
        payload["evidence_digest"] = bundle.digest()
        headers = (
            {"Content-Disposition": f'attachment; filename="greengate-{run_id}.json"'}
            if download
            else None
        )
        return JSONResponse(payload, headers=headers)

    @app.get("/api/runs/{run_id}/patch")
    def get_patch(run_id: str, request: Request) -> JSONResponse:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        patch_text = store.get_patch(run_id)
        if patch_text is None:
            raise HTTPException(status_code=404, detail="patch_not_found")
        return JSONResponse({"run_id": run_id, "patch": patch_text})

    def _check_api_token(request: Request) -> None:
        if not settings.api_token:
            return
        supplied = request.headers.get("X-GreenGate-Token", "")
        if not supplied:
            authorization = request.headers.get("Authorization", "")
            if authorization.lower().startswith("bearer "):
                supplied = authorization[7:]
        if not hmac.compare_digest(supplied, settings.api_token):
            raise HTTPException(status_code=401, detail="invalid_api_token")

    def _check_approval_token(request: Request) -> None:
        if not settings.approval_token:
            return
        supplied = request.headers.get("X-GreenGate-Approval-Token", "")
        if not hmac.compare_digest(supplied, settings.approval_token):
            raise HTTPException(status_code=401, detail="invalid_approval_token")

    @app.post("/api/verify")
    def verify_endpoint(payload: VerifyRequest, request: Request) -> dict[str, Any]:
        if not settings.verify_api_token or not settings.verify_roots:
            raise HTTPException(status_code=503, detail="verify_api_disabled")
        supplied = request.headers.get("X-GreenGate-Verify-Token", "")
        if not hmac.compare_digest(supplied, settings.verify_api_token):
            raise HTTPException(status_code=401, detail="invalid_verify_token")
        repo_path = Path(payload.repo_path).expanduser().resolve()
        allowed = False
        for root in settings.verify_roots:
            try:
                repo_path.relative_to(Path(root).expanduser().resolve())
                allowed = True
                break
            except ValueError:
                continue
        if not allowed:
            raise HTTPException(status_code=403, detail="repo_path_not_allowed")
        if not repo_path.is_dir():
            raise HTTPException(status_code=422, detail="repo_path_not_found")
        test_command = (payload.test_command or settings.test_command).strip()
        if not test_command:
            raise HTTPException(status_code=422, detail="test_command_missing")
        result = verify_patch(
            repo_path,
            payload.patch,
            test_command,
            runs=payload.runs,
            negative_runs=payload.negative_runs,
            allow_test_changes=payload.allow_test_changes,
        )
        statement = build_statement(repo_path, result, repository=payload.repo_path)
        return {
            "verification": result.to_dict(),
            "predicate": statement,
            "predicate_digest": statement_digest(statement),
        }

    @app.post("/api/runs/{run_id}/approve")
    def approve(run_id: str, payload: ApproveRequest, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        _check_approval_token(request)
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
    def reject(run_id: str, payload: ApproveRequest, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        _check_approval_token(request)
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
    def classify(run_id: str, payload: ClassifyRequest, request: Request) -> dict[str, Any]:
        _check_api_token(request)
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="not_found")
        if record.status in _FINAL_STATUSES:
            raise HTTPException(status_code=409, detail="run_already_finalized")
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
