from __future__ import annotations

from dataclasses import replace

from greengate.classify import classify_failure
from greengate.evidence import build_evidence, redact
from greengate.models import WorkflowFailure


def _failure() -> WorkflowFailure:
    return WorkflowFailure(
        repository="acme/demo",
        workflow_name="CI",
        workflow_run_id=1,
        run_url="https://example/run/1",
        branch="main",
        sha="abc123",
        conclusion="failure",
        event="push",
        actor="alice",
        received_at="2026-12-16T00:00:00Z",
    )


def test_redact_removes_common_tokens():
    text = "token sk-abcdefghijklmnopqrstuvwxyz and ghp_abcdefghijklmnopqrstuvwxyz1234"
    cleaned = redact(text)
    assert "sk-abc" not in cleaned
    assert "ghp_" not in cleaned
    assert "<redacted>" in cleaned


def test_evidence_hashes_without_exposing_secrets():
    assessment = classify_failure("FAILED tests/test_a.py - AssertionError")
    evidence = build_evidence(
        _failure(),
        assessment,
        log_text="FAILED tests/test_a.py - AssertionError token sk-abcdefghijklmnopqrstuvwxyz",
        agent_backend="codex",
        agent_model="gpt-test",
        prompt="fix it with sk-abcdefghijklmnopqrstuvwxyz",
        sandbox_mode="docker",
        patch=b"diff --git a/x b/x\n",
        changed_files=["x"],
        test_command="pytest",
        test_status="passed",
        test_output="1 passed token ghp_abcdefghijklmnopqrstuvwxyz1234",
        cost_usd=0.12,
        duration_ms=1234,
    )
    assert evidence.prompt_sha256
    assert "sk-" not in evidence.prompt_sha256
    assert evidence.patch_sha256
    assert evidence.test_status == "passed"
    assert evidence.digest()


def test_evidence_digest_is_stable_for_same_content():
    assessment = classify_failure("FAILED tests/test_a.py - AssertionError")
    evidence = build_evidence(_failure(), assessment, log_text="FAILED")
    fixed = replace(evidence, created_at="2026-12-16T00:00:00Z")
    assert fixed.digest() == replace(fixed).digest()


def test_redact_common_cloud_secrets():
    from greengate.evidence import redact

    text = (
        "AKIAABCDEFGHIJKLMNOP "
        "aws_secret_access_key=abcdefghijklmnopqrstuvwxyz0123456789ABCD "
        "x-api-key: topsecret"
    )
    cleaned = redact(text)
    assert "AKIAABCDEFGHIJKLMNOP" not in cleaned
    assert "abcdefghijklmnopqrstuvwxyz0123456789ABCD" not in cleaned
    assert "topsecret" not in cleaned
