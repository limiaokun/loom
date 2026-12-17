"""Pre-PR gate SDK for agent harnesses.

Use this when a customer has not adopted a required Check yet: call
``gate_patch`` before the agent commits or opens a PR. A blocked or
inconclusive verdict raises ``PatchBlocked`` carrying the counterexample.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from greengate.verifier import VerificationResult, verify_patch


class PatchBlocked(RuntimeError):
    def __init__(self, result: VerificationResult) -> None:
        self.result = result
        message = "; ".join(result.reasons) or f"verification {result.verdict}"
        super().__init__(message)


def gate_patch(
    repo_dir: Path,
    patch_text: str,
    test_command: str,
    **kwargs: Any,
) -> VerificationResult:
    result = verify_patch(repo_dir, patch_text, test_command, **kwargs)
    if not result.allowed:
        raise PatchBlocked(result)
    return result
