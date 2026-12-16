"""GitHub webhook verification and workflow_run parsing."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

from greengate.models import WorkflowFailure

_FAILED_CONCLUSIONS = {"failure", "timed_out"}


def verify_signature(secret: str, body: bytes, signature: str | None) -> bool:
    if not secret or not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    actual = signature.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, actual)


def parse_workflow_run_result(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return a completed workflow result, success or failure, without throwing."""
    if payload.get("action") != "completed":
        return None
    run = payload.get("workflow_run")
    if not isinstance(run, dict):
        return None
    repository = payload.get("repository")
    repo_name = repository.get("full_name") if isinstance(repository, dict) else None
    run_id = run.get("id")
    if not repo_name or run_id is None:
        return None
    return {
        "repository": str(repo_name),
        "workflow_run_id": int(run_id),
        "conclusion": str(run.get("conclusion") or "").lower(),
        "run_attempt": int(run.get("run_attempt") or 1),
        "branch": run.get("head_branch"),
        "workflow_name": str(run.get("name") or "workflow"),
    }


def parse_workflow_run(
    payload: dict[str, Any],
    *,
    delivery_id: str | None = None,
) -> WorkflowFailure | None:
    if payload.get("action") != "completed":
        return None
    run = payload.get("workflow_run")
    if not isinstance(run, dict):
        return None
    conclusion = str(run.get("conclusion") or "").lower()
    if conclusion not in _FAILED_CONCLUSIONS:
        return None
    repository = payload.get("repository")
    repo_name = repository.get("full_name") if isinstance(repository, dict) else None
    if not repo_name:
        raise ValueError("missing repository.full_name")
    workflow_name = str(run.get("name") or run.get("workflow_name") or "workflow")
    run_id = run.get("id")
    if run_id is None:
        raise ValueError("missing workflow_run.id")
    actor = None
    actor_obj = run.get("actor")
    if isinstance(actor_obj, dict):
        actor = actor_obj.get("login")
    return WorkflowFailure(
        repository=str(repo_name),
        workflow_name=workflow_name,
        workflow_run_id=int(run_id),
        run_url=run.get("html_url"),
        branch=run.get("head_branch"),
        sha=run.get("head_sha"),
        conclusion=conclusion,
        event=run.get("event"),
        actor=actor,
        delivery_id=delivery_id,
        received_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        run_attempt=int(run.get("run_attempt") or 1),
    )
