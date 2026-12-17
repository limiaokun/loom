"""Build an in-toto statement for a GreenGate verification verdict.

GreenGate does not define a new attestation envelope. It emits the standard
in-toto Statement v1 shape with a GreenGate-specific predicate type. Signing is
left to the trusted verify job (cosign keyless or another signer).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from greengate import __version__
from greengate.verifier import VerificationResult

STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://greengate.dev/attestation/verification/v1"
DIGEST_RULE = {
    "algorithm": "sha256",
    "input": "in-toto statement",
    "canonicalization": "json-sort-keys-compact-utf8",
}


def _git(repo_dir: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _sanitize_remote(remote: str) -> str:
    if "x-access-token:" in remote and "@" in remote:
        return remote.split("@", 1)[1]
    return remote


def build_statement(
    repo_dir: Path,
    result: VerificationResult,
    *,
    repository: str | None = None,
    base_sha: str | None = None,
) -> dict[str, Any]:
    sha = base_sha or _git(repo_dir, "rev-parse", "HEAD")
    subject_name = repository or _sanitize_remote(_git(repo_dir, "remote", "get-url", "origin"))
    if not subject_name:
        subject_name = "local-repository"
    predicate = {
        "verifier": {"name": "greengate", "version": __version__},
        "digest_rule": DIGEST_RULE,
        "verdict": result.verdict,
        "reasons": result.reasons,
        "base_sha": sha,
        "patch_sha256": result.patch_sha256,
        "test_command": result.test_command,
        "runs": {
            "baseline": [run.status for run in result.baseline],
            "patched": [run.status for run in result.patched],
            "negative": [run.status for run in result.negative],
        },
        "test_integrity": {"test_files_changed": result.test_files_changed},
        "duration_ms": result.duration_ms,
    }
    return {
        "_type": STATEMENT_TYPE,
        "subject": [
            {"name": subject_name, "digest": {"gitCommit": sha} if sha else {}},
            {"name": "patch", "digest": {"sha256": result.patch_sha256}},
        ],
        "predicateType": PREDICATE_TYPE,
        "predicate": predicate,
    }


def statement_digest(statement: dict[str, Any]) -> str:
    canonical = json.dumps(statement, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
