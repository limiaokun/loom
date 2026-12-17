"""Signing boundary for GreenGate verification predicates.

The predicate is built and verified by the trusted verify job. Signing must
happen there too (cosign keyless via GitHub OIDC, or a customer key). The
untrusted agent job must never receive ``id-token: write`` and must never sign.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path


class SigningError(RuntimeError):
    pass


def sign_statement_file(
    statement_path: Path,
    bundle_path: Path,
    *,
    cosign: str = "cosign",
    key: str | None = None,
) -> dict[str, str]:
    """Sign an in-toto statement with ``cosign sign-blob``.

    Keyless mode is used when ``key`` is None; the caller must run this in a
    trusted job with ``id-token: write`` (GitHub OIDC). A key path can be used
    for self-hosted/offline setups.
    """
    executable = shutil.which(cosign)
    if not executable:
        raise SigningError(f"cosign not found: {cosign!r}; run this in the trusted verify job")
    if not statement_path.is_file():
        raise SigningError(f"statement not found: {statement_path}")
    bundle_path.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        executable,
        "sign-blob",
        "--bundle",
        str(bundle_path),
        "--yes",
    ]
    if key:
        argv.extend(["--key", key])
    argv.append(str(statement_path))
    try:
        completed = subprocess.run(
            argv,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        raise SigningError(f"cosign failed to start: {exc}") from exc
    if completed.returncode != 0:
        raise SigningError(
            "cosign sign-blob failed: "
            + (completed.stderr.strip() or completed.stdout.strip())[:500]
        )
    if not bundle_path.is_file():
        raise SigningError("cosign did not produce a bundle")
    return {
        "statement": str(statement_path),
        "bundle": str(bundle_path),
        "bundle_sha256": hashlib.sha256(bundle_path.read_bytes()).hexdigest(),
    }


def verify_statement_file(
    statement_path: Path,
    bundle_path: Path,
    *,
    cosign: str = "cosign",
    certificate_identity: str | None = None,
    certificate_oidc_issuer: str | None = None,
) -> bool:
    executable = shutil.which(cosign)
    if not executable:
        raise SigningError(f"cosign not found: {cosign!r}")
    argv = [
        executable,
        "verify-blob",
        str(statement_path),
        "--bundle",
        str(bundle_path),
    ]
    if certificate_identity:
        argv.extend(["--certificate-identity", certificate_identity])
    if certificate_oidc_issuer:
        argv.extend(["--certificate-oidc-issuer", certificate_oidc_issuer])
    completed = subprocess.run(
        argv,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    return completed.returncode == 0
