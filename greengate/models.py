"""Core data contracts for GreenGate."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class FailureClass(StrEnum):
    TEST = "test"
    BUILD = "build"
    LINT = "lint"
    DEPENDENCY = "dependency"
    INFRA = "infra"
    AUTH = "auth"
    FLAKY = "flaky"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FailureAssessment:
    failure_class: FailureClass
    confidence: float
    reasons: list[str]
    auto_fixable: bool
    rerun_first: bool
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "failure_class": self.failure_class.value,
            "confidence": self.confidence,
            "reasons": self.reasons,
            "auto_fixable": self.auto_fixable,
            "rerun_first": self.rerun_first,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class WorkflowFailure:
    repository: str
    workflow_name: str
    workflow_run_id: int
    run_url: str | None
    branch: str | None
    sha: str | None
    conclusion: str
    event: str | None
    actor: str | None
    delivery_id: str | None = None
    received_at: str = ""
    run_attempt: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EvidenceBundle:
    schema_version: int
    run_id: str
    repository: str
    workflow_name: str
    workflow_run_id: int
    failure_class: str
    failure_signature: str
    agent_backend: str
    agent_model: str
    prompt_sha256: str
    attempt_id: str
    sandbox_mode: str
    patch_sha256: str
    changed_files: list[str]
    test_command: str | None
    test_status: str
    test_output_sha256: str
    policy_verdict: str
    approval: str
    cost_usd: float
    duration_ms: int
    draft_pr_url: str | None
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(
            self.to_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
