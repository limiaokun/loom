"""Outcome metrics and opt-in repair corpus export.

This is the beginning of the per-customer oracle/outcome asset: verification
verdicts, test-integrity findings, tokens, cost and repository context are
aggregated without storing raw logs or patch text.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from greengate.store import RunRecord, RunStore

_FAILED_STATUSES = {
    "failed",
    "tests_failed",
    "policy_denied",
    "sandbox_unavailable",
    "budget_exceeded",
    "config_invalid",
    "publish_failed",
    "rerun_failed",
    "verification_blocked",
    "verification_inconclusive",
}


def _date(value: str) -> str:
    return (value or "")[:10]


def _verification(record: RunRecord) -> dict[str, Any]:
    metadata = (record.evidence or {}).get("metadata") or {}
    verification = metadata.get("verification")
    return verification if isinstance(verification, dict) else {}


def _tokens(record: RunRecord) -> int:
    metadata = (record.evidence or {}).get("metadata") or {}
    try:
        return int(metadata.get("tokens_used") or 0)
    except (TypeError, ValueError):
        return 0


def _cost(record: RunRecord) -> float:
    try:
        return float((record.evidence or {}).get("cost_usd") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _in_window(record: RunRecord, start: str) -> bool:
    return _date(record.created_at) >= start


def build_eval(store: RunStore, days: int = 30) -> dict[str, Any]:
    days = max(1, min(int(days), 365))
    start = (datetime.now(UTC).date() - timedelta(days=days - 1)).isoformat()
    runs = [record for record in store.list_runs(limit=200) if _in_window(record, start)]

    totals: dict[str, Any] = {
        "runs": len(runs),
        "verified_allow": 0,
        "verified_block": 0,
        "verification_inconclusive": 0,
        "without_verification": 0,
        "failed": 0,
        "tokens": 0,
        "cost_usd": 0.0,
        "test_integrity_violations": 0,
    }
    repositories: dict[str, dict[str, Any]] = {}
    classes: dict[str, int] = {}

    for record in runs:
        verification = _verification(record)
        verdict = verification.get("verdict")
        if verdict == "allow":
            totals["verified_allow"] += 1
        elif verdict == "block":
            totals["verified_block"] += 1
        elif verdict == "inconclusive":
            totals["verification_inconclusive"] += 1
        else:
            totals["without_verification"] += 1
        if record.status in _FAILED_STATUSES:
            totals["failed"] += 1
        totals["tokens"] += _tokens(record)
        totals["cost_usd"] += _cost(record)
        integrity = verification.get("test_integrity") or {}
        findings = integrity.get("findings") if isinstance(integrity, dict) else None
        if isinstance(findings, list) and any(
            item.get("severity") == "block" for item in findings if isinstance(item, dict)
        ):
            totals["test_integrity_violations"] += 1
        bucket = repositories.setdefault(
            record.repository,
            {
                "repository": record.repository,
                "runs": 0,
                "verified_allow": 0,
                "verified_block": 0,
                "tokens": 0,
                "cost_usd": 0.0,
            },
        )
        bucket["runs"] += 1
        bucket["tokens"] += _tokens(record)
        bucket["cost_usd"] += _cost(record)
        if verdict == "allow":
            bucket["verified_allow"] += 1
        elif verdict == "block":
            bucket["verified_block"] += 1
        classes[record.failure_class] = classes.get(record.failure_class, 0) + 1

    verified = totals["verified_allow"] + totals["verified_block"]
    totals["acceptance_rate"] = round(totals["verified_allow"] / verified, 4) if verified else 0.0
    totals["cost_usd"] = round(totals["cost_usd"], 6)
    for bucket in repositories.values():
        bucket["cost_usd"] = round(bucket["cost_usd"], 6)
    return {
        "days": days,
        "totals": totals,
        "by_repository": sorted(
            repositories.values(), key=lambda item: (-item["runs"], item["repository"])
        ),
        "by_failure_class": [
            {"failure_class": name, "runs": count}
            for name, count in sorted(classes.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


def export_corpus(store: RunStore, path: Path, days: int = 30) -> int:
    days = max(1, min(int(days), 365))
    start = (datetime.now(UTC).date() - timedelta(days=days - 1)).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for record in store.list_runs(limit=200):
            if not _in_window(record, start):
                continue
            verification = _verification(record)
            integrity = verification.get("test_integrity") or {}
            findings = integrity.get("findings") if isinstance(integrity, dict) else []
            row = {
                "schema_version": 1,
                "run_id": record.id,
                "repository": record.repository,
                "workflow_name": record.workflow_name,
                "failure_class": record.failure_class,
                "status": record.status,
                "verdict": verification.get("verdict"),
                "patch_sha256": (record.evidence or {}).get("patch_sha256"),
                "tokens": _tokens(record),
                "cost_usd": _cost(record),
                "duration_ms": (record.evidence or {}).get("duration_ms", 0),
                "test_files_changed": verification.get("test_files_changed", []),
                "test_integrity_rules": [
                    item.get("rule")
                    for item in findings
                    if isinstance(item, dict) and item.get("severity") == "block"
                ],
                "predicate_digest": verification.get("predicate_digest"),
                "created_at": record.created_at,
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            count += 1
    return count
