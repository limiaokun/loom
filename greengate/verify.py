"""Offline verification for exported GreenGate evidence bundles."""

from __future__ import annotations

import hashlib
from dataclasses import fields
from typing import Any

from greengate.models import EvidenceBundle

_EVIDENCE_FIELDS = frozenset(item.name for item in fields(EvidenceBundle))


def _bundle_kwargs(evidence: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in evidence.items() if key in _EVIDENCE_FIELDS}


def verify_evidence(evidence: dict[str, Any], patch_text: str | None = None) -> dict[str, Any]:
    """Recompute an evidence digest and optionally verify a patch hash."""
    raw_stored_digest = evidence.get("evidence_digest")
    stored_digest = raw_stored_digest if isinstance(raw_stored_digest, str) else None

    errors: list[str] = []
    try:
        bundle = EvidenceBundle(**_bundle_kwargs(evidence))
    except TypeError as exc:
        return {
            "ok": False,
            "digest": "",
            "stored_digest": stored_digest,
            "patch_sha256_matches": False,
            "errors": [f"invalid evidence bundle: {exc}"],
        }

    digest = bundle.digest()
    digest_valid = stored_digest == digest
    if stored_digest is None:
        errors.append("evidence_digest is missing or invalid")
    elif not digest_valid:
        errors.append("evidence_digest does not match recomputed digest")

    patch_sha256_matches = True
    if patch_text is not None and bundle.patch_sha256:
        patch_sha256_matches = (
            hashlib.sha256(patch_text.encode("utf-8")).hexdigest() == bundle.patch_sha256
        )
        if not patch_sha256_matches:
            errors.append("patch sha256 does not match")

    return {
        "ok": digest_valid and patch_sha256_matches,
        "digest": digest,
        "stored_digest": stored_digest,
        "patch_sha256_matches": patch_sha256_matches,
        "errors": errors,
    }
