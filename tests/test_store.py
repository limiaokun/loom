from __future__ import annotations

from pathlib import Path

from greengate.classify import classify_failure
from greengate.evidence import build_evidence
from greengate.models import EvidenceBundle, WorkflowFailure
from greengate.store import RunStore


def _failure(run_id: int = 1, attempt: int = 1) -> WorkflowFailure:
    return WorkflowFailure(
        repository="acme/demo",
        workflow_name="CI",
        workflow_run_id=run_id,
        run_url=None,
        branch="main",
        sha="abc",
        conclusion="failure",
        event="push",
        actor="alice",
        run_attempt=attempt,
    )


def test_evidence_digest_is_stored(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    record = store.create_run(_failure())
    assessment = classify_failure("FAILED tests/test_x.py - AssertionError")
    evidence = build_evidence(
        _failure(),
        assessment,
        log_text="FAILED tests/test_x.py",
        patch=b"diff --git a/x b/x\n",
        test_status="passed",
    )
    updated = store.update_assessment(
        record.id, assessment, evidence=evidence.to_dict(), status="pr_opened"
    )
    assert updated is not None
    assert updated.evidence_digest == EvidenceBundle(**evidence.to_dict()).digest()


def test_rerun_reset_clears_stale_patch_and_evidence(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    record = store.create_run(_failure())
    assessment = classify_failure("FAILED tests/test_x.py - AssertionError")
    evidence = build_evidence(_failure(), assessment, patch=b"diff --git a/x b/x\n")
    store.update_assessment(
        record.id, assessment, evidence=evidence.to_dict(), status="rerun_requested"
    )
    store.set_patch(record.id, "diff --git a/x b/x\n")
    store.set_approval(record.id, approval_status="pending")

    rerun = store.create_run(_failure(attempt=2))
    assert rerun.id == record.id
    assert rerun.status == "received"
    assert rerun.run_attempt == 2
    assert rerun.has_patch is False
    assert rerun.evidence is None
    assert rerun.evidence_digest is None
    assert rerun.approval_status == "not_required"


def test_claim_and_retry_are_atomic(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    record = store.create_run(_failure())
    assert store.claim_run(record.id) is True
    assert store.claim_run(record.id) is False
    assert store.reset_for_retry(record.id) is False
    store.set_status(record.id, "failed")
    assert store.reset_for_retry(record.id) is True
    assert store.get_run(record.id).status == "received"
