"""Evidence Bundle construction and redaction."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from greengate.classify import failure_signature
from greengate.models import EvidenceBundle, FailureAssessment, WorkflowFailure

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?i)(authorization:\s*bearer\s+)[^\s]+"),
    re.compile(r"https://x-access-token:[^@]+@"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)(aws_secret_access_key\s*[=:]\s*)[A-Za-z0-9/+=]{40}"),
    re.compile(r"(?i)(x-api-key\s*[:=]\s*)\S+"),
    re.compile(r"(?i)((?:api[_-]?key|secret|token)\s*[=:]\s*)[A-Za-z0-9_\-]{16,}"),
)


def redact(text: str) -> str:
    cleaned = text or ""
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            cleaned = pattern.sub(r"\1<redacted>", cleaned)
        else:
            cleaned = pattern.sub("<redacted>", cleaned)
    return cleaned


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_evidence(
    failure: WorkflowFailure,
    assessment: FailureAssessment,
    *,
    log_text: str = "",
    agent_backend: str = "",
    agent_model: str = "",
    prompt: str = "",
    attempt_id: str = "",
    sandbox_mode: str = "unknown",
    patch: bytes = b"",
    changed_files: list[str] | None = None,
    test_command: str | None = None,
    test_status: str = "not_run",
    test_output: str = "",
    policy_verdict: str = "pending",
    approval: str = "pending",
    cost_usd: float = 0.0,
    duration_ms: int = 0,
    draft_pr_url: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> EvidenceBundle:
    return EvidenceBundle(
        schema_version=1,
        run_id="",
        repository=failure.repository,
        workflow_name=failure.workflow_name,
        workflow_run_id=failure.workflow_run_id,
        failure_class=assessment.failure_class.value,
        failure_signature=failure_signature(log_text),
        agent_backend=agent_backend,
        agent_model=agent_model,
        prompt_sha256=sha256_text(prompt) if prompt else "",
        attempt_id=attempt_id,
        sandbox_mode=sandbox_mode,
        patch_sha256=sha256_bytes(patch) if patch else "",
        changed_files=list(changed_files or []),
        test_command=test_command,
        test_status=test_status,
        test_output_sha256=sha256_text(redact(test_output)) if test_output else "",
        policy_verdict=policy_verdict,
        approval=approval,
        cost_usd=round(float(cost_usd), 6),
        duration_ms=int(duration_ms),
        draft_pr_url=draft_pr_url,
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        metadata=metadata or {},
    )
