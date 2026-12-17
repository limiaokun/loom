from __future__ import annotations

import json
from pathlib import Path

from greengate.eval import build_eval, export_corpus
from greengate.models import FailureAssessment, FailureClass, WorkflowFailure
from greengate.store import RunStore


def _seed(
    store: RunStore,
    run_id: int,
    *,
    status: str,
    verdict: str,
    tokens: int,
    cost: float,
    integrity_block: bool = False,
) -> None:
    failure = WorkflowFailure(
        repository="acme/api",
        workflow_name="CI",
        workflow_run_id=run_id,
        run_url=None,
        branch="main",
        sha="abc",
        conclusion="failure",
        event="push",
        actor="alice",
    )
    assessment = FailureAssessment(
        failure_class=FailureClass.TEST,
        confidence=1.0,
        reasons=["seed"],
        auto_fixable=True,
        rerun_first=False,
        summary="seed",
    )
    record = store.create_run(failure, assessment=assessment)
    store.update_assessment(
        record.id,
        assessment,
        evidence={
            "patch_sha256": "a" * 64,
            "cost_usd": cost,
            "duration_ms": 1000,
            "metadata": {
                "tokens_used": tokens,
                "verification": {
                    "verdict": verdict,
                    "test_files_changed": ["test_app.py"] if integrity_block else [],
                    "test_integrity": {
                        "findings": (
                            [{"rule": "assertion_loss", "severity": "block"}]
                            if integrity_block
                            else []
                        )
                    },
                    "predicate_digest": "b" * 64,
                },
            },
        },
        status=status,
    )


def test_eval_aggregates_verification_outcomes(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    _seed(store, 1, status="pr_opened", verdict="allow", tokens=100, cost=0.1)
    _seed(
        store,
        2,
        status="verification_blocked",
        verdict="block",
        tokens=200,
        cost=0.2,
        integrity_block=True,
    )
    _seed(
        store,
        3,
        status="verification_inconclusive",
        verdict="inconclusive",
        tokens=300,
        cost=0.3,
    )

    summary = build_eval(store, days=30)

    totals = summary["totals"]
    assert totals["runs"] == 3
    assert totals["verified_allow"] == 1
    assert totals["verified_block"] == 1
    assert totals["verification_inconclusive"] == 1
    assert totals["acceptance_rate"] == 0.5
    assert totals["test_integrity_violations"] == 1
    assert totals["tokens"] == 600
    assert totals["cost_usd"] == 0.6
    assert summary["by_repository"][0]["repository"] == "acme/api"
    assert summary["by_failure_class"] == [{"failure_class": "test", "runs": 3}]


def test_export_corpus_is_minimal_and_parseable(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    _seed(store, 1, status="pr_opened", verdict="allow", tokens=100, cost=0.1)
    _seed(
        store,
        2,
        status="verification_blocked",
        verdict="block",
        tokens=200,
        cost=0.2,
        integrity_block=True,
    )
    out = tmp_path / "corpus.jsonl"

    count = export_corpus(store, out, days=30)

    assert count == 2
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["verdict"] in {"allow", "block"}
    assert rows[0]["predicate_digest"] == "b" * 64
    assert "patch_text" not in rows[0]
    assert "log_text" not in rows[0]
    blocked = [row for row in rows if row["verdict"] == "block"][0]
    assert blocked["test_integrity_rules"] == ["assertion_loss"]
