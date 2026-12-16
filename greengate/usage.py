"""Usage aggregation for the dashboard."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from greengate.store import RunStore

_FAILED_STATUSES = frozenset(
    {
        "failed",
        "tests_failed",
        "policy_denied",
        "sandbox_unavailable",
        "budget_exceeded",
        "config_invalid",
        "publish_failed",
        "rerun_failed",
    }
)


def _utc_run_date(created_at: str) -> date | None:
    text = (created_at or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).date()


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def build_usage(store: RunStore, days: int = 30) -> dict[str, Any]:
    days = max(1, min(int(days), 365))
    today = datetime.now(UTC).date()
    dates = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    start_date = dates[0]
    daily: dict[str, dict[str, Any]] = {
        day.isoformat(): {
            "date": day.isoformat(),
            "runs": 0,
            "pr_opened": 0,
            "tokens": 0,
            "cost_usd": 0.0,
        }
        for day in dates
    }
    totals: dict[str, Any] = {
        "runs": 0,
        "pr_opened": 0,
        "approval_required": 0,
        "failed": 0,
        "tokens": 0,
        "cost_usd": 0.0,
    }
    repositories: dict[str, dict[str, Any]] = {}
    failure_classes: dict[str, dict[str, Any]] = {}

    # RunStore.list_runs caps results at 200, so usage covers only the newest
    # 200 runs rather than the complete history.
    for record in store.list_runs(limit=200):
        run_date = _utc_run_date(record.created_at)
        if run_date is None or run_date < start_date or run_date > today:
            continue
        evidence = record.evidence or {}
        metadata = evidence.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        tokens = _as_int(metadata.get("tokens_used", 0))
        cost = _as_float(evidence.get("cost_usd", 0.0))

        totals["runs"] += 1
        totals["tokens"] += tokens
        totals["cost_usd"] += cost
        if record.status == "pr_opened":
            totals["pr_opened"] += 1
        if record.status == "approval_required":
            totals["approval_required"] += 1
        if record.status in _FAILED_STATUSES:
            totals["failed"] += 1

        repository = repositories.setdefault(
            record.repository,
            {
                "repository": record.repository,
                "runs": 0,
                "pr_opened": 0,
                "tokens": 0,
                "cost_usd": 0.0,
            },
        )
        repository["runs"] += 1
        repository["tokens"] += tokens
        repository["cost_usd"] += cost
        if record.status == "pr_opened":
            repository["pr_opened"] += 1

        failure_class = failure_classes.setdefault(
            record.failure_class,
            {"failure_class": record.failure_class, "runs": 0},
        )
        failure_class["runs"] += 1

        bucket = daily[run_date.isoformat()]
        bucket["runs"] += 1
        bucket["tokens"] += tokens
        bucket["cost_usd"] += cost
        if record.status == "pr_opened":
            bucket["pr_opened"] += 1

    totals["cost_usd"] = round(totals["cost_usd"], 6)
    for repository in repositories.values():
        repository["cost_usd"] = round(repository["cost_usd"], 6)
    for bucket in daily.values():
        bucket["cost_usd"] = round(bucket["cost_usd"], 6)

    return {
        "days": days,
        "totals": totals,
        "by_repository": sorted(
            repositories.values(),
            key=lambda item: (-item["runs"], item["repository"]),
        ),
        "by_failure_class": sorted(
            failure_classes.values(),
            key=lambda item: (-item["runs"], item["failure_class"]),
        ),
        "daily": list(daily.values()),
    }
