from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from greengate.app import Settings, create_app
from greengate.models import FailureAssessment, FailureClass, WorkflowFailure
from greengate.store import RunStore
from greengate.usage import build_usage


def _seed_run(
    store: RunStore,
    *,
    workflow_run_id: int,
    repository: str,
    failure_class: FailureClass,
    status: str,
    tokens_used: int,
    cost_usd: float,
) -> None:
    failure = WorkflowFailure(
        repository=repository,
        workflow_name="CI",
        workflow_run_id=workflow_run_id,
        run_url=None,
        branch="main",
        sha="abcdef123456",
        conclusion="failure",
        event="push",
        actor="alice",
    )
    assessment = FailureAssessment(
        failure_class=failure_class,
        confidence=0.9,
        reasons=["seed"],
        auto_fixable=True,
        rerun_first=False,
        summary="seed",
    )
    record = store.create_run(failure)
    store.update_assessment(
        record.id,
        assessment,
        evidence={
            "metadata": {"tokens_used": tokens_used},
            "cost_usd": cost_usd,
        },
        status=status,
    )


def test_build_usage_aggregates_totals_and_breakdowns(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    _seed_run(
        store,
        workflow_run_id=1,
        repository="acme/api",
        failure_class=FailureClass.TEST,
        status="pr_opened",
        tokens_used=1000,
        cost_usd=0.12,
    )
    _seed_run(
        store,
        workflow_run_id=2,
        repository="acme/api",
        failure_class=FailureClass.TEST,
        status="approval_required",
        tokens_used=500,
        cost_usd=0.05,
    )
    _seed_run(
        store,
        workflow_run_id=3,
        repository="acme/web",
        failure_class=FailureClass.BUILD,
        status="tests_failed",
        tokens_used=2000,
        cost_usd=0.20,
    )
    _seed_run(
        store,
        workflow_run_id=4,
        repository="acme/web",
        failure_class=FailureClass.BUILD,
        status="failed",
        tokens_used=250,
        cost_usd=0.01,
    )
    _seed_run(
        store,
        workflow_run_id=5,
        repository="acme/ops",
        failure_class=FailureClass.INFRA,
        status="policy_denied",
        tokens_used=300,
        cost_usd=0.02,
    )

    usage = build_usage(store, days=7)

    assert usage["days"] == 7
    assert usage["totals"] == {
        "runs": 5,
        "pr_opened": 1,
        "approval_required": 1,
        "failed": 3,
        "tokens": 4050,
        "cost_usd": pytest.approx(0.40),
    }
    assert [row["repository"] for row in usage["by_repository"]] == [
        "acme/api",
        "acme/web",
        "acme/ops",
    ]
    assert usage["by_repository"][0] == {
        "repository": "acme/api",
        "runs": 2,
        "pr_opened": 1,
        "tokens": 1500,
        "cost_usd": pytest.approx(0.17),
    }
    assert usage["by_repository"][1]["runs"] == 2
    assert usage["by_repository"][1]["tokens"] == 2250
    assert [row["failure_class"] for row in usage["by_failure_class"]] == [
        "build",
        "test",
        "infra",
    ]
    assert usage["by_failure_class"] == [
        {"failure_class": "build", "runs": 2},
        {"failure_class": "test", "runs": 2},
        {"failure_class": "infra", "runs": 1},
    ]

    daily = usage["daily"]
    assert len(daily) == 7
    assert [row["date"] for row in daily] == sorted(row["date"] for row in daily)
    assert daily[-1]["date"] == datetime.now(UTC).date().isoformat()
    assert daily[-1] == {
        "date": daily[-1]["date"],
        "runs": 5,
        "pr_opened": 1,
        "tokens": 4050,
        "cost_usd": pytest.approx(0.40),
    }
    assert all(row["runs"] == 0 and row["tokens"] == 0 for row in daily[:-1])


def test_build_usage_clamps_days_and_zero_fills(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")

    assert build_usage(store, days=0)["days"] == 1
    assert len(build_usage(store, days=0)["daily"]) == 1
    assert build_usage(store, days=999)["days"] == 365
    assert len(build_usage(store, days=999)["daily"]) == 365


def test_usage_endpoint(tmp_path: Path) -> None:
    settings = Settings(webhook_secret="test-secret", db_path=tmp_path / "runs.sqlite3")
    store = RunStore(settings.db_path)
    _seed_run(
        store,
        workflow_run_id=10,
        repository="acme/api",
        failure_class=FailureClass.TEST,
        status="pr_opened",
        tokens_used=1234,
        cost_usd=0.56,
    )
    client = TestClient(create_app(settings, store))

    response = client.get("/api/usage?days=5")

    assert response.status_code == 200
    body = response.json()
    assert body["days"] == 5
    assert body["totals"]["runs"] == 1
    assert body["totals"]["tokens"] == 1234
    assert body["totals"]["cost_usd"] == pytest.approx(0.56)
    assert len(body["daily"]) == 5
