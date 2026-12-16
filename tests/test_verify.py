from __future__ import annotations

import json
from pathlib import Path

from greengate.classify import classify_failure
from greengate.cli import main
from greengate.evidence import build_evidence
from greengate.models import WorkflowFailure
from greengate.verify import verify_evidence


def _failure() -> WorkflowFailure:
    return WorkflowFailure(
        repository="acme/demo",
        workflow_name="CI",
        workflow_run_id=42,
        run_url="https://example.test/run/42",
        branch="main",
        sha="abc123",
        conclusion="failure",
        event="push",
        actor="alice",
        received_at="2026-12-16T00:00:00Z",
    )


def _evidence(patch_text: str = "diff --git a/x b/x\n+fixed\n") -> dict:
    assessment = classify_failure("FAILED tests/test_x.py - AssertionError")
    bundle = build_evidence(
        _failure(),
        assessment,
        log_text="FAILED tests/test_x.py - AssertionError",
        agent_backend="codex",
        agent_model="test-model",
        sandbox_mode="local",
        patch=patch_text.encode("utf-8"),
        changed_files=["x"],
        test_command="pytest -q",
        test_status="passed",
        policy_verdict="allow",
        approval="not_required",
    )
    exported = bundle.to_dict()
    exported["evidence_digest"] = bundle.digest()
    return exported


def test_verify_valid_evidence_bundle() -> None:
    evidence = _evidence()
    result = verify_evidence(evidence)
    assert result["ok"] is True
    assert result["digest"] == evidence["evidence_digest"]
    assert result["stored_digest"] == evidence["evidence_digest"]
    assert result["patch_sha256_matches"] is True
    assert result["errors"] == []


def test_verify_ignores_unknown_export_fields() -> None:
    evidence = _evidence()
    evidence["extra_export_field"] = {"not": "part of the bundle"}
    result = verify_evidence(evidence)
    assert result["ok"] is True


def test_verify_tampered_evidence_fails() -> None:
    evidence = _evidence()
    evidence["agent_model"] = "tampered-model"
    result = verify_evidence(evidence)
    assert result["ok"] is False
    assert result["digest"] != result["stored_digest"]
    assert result["patch_sha256_matches"] is True
    assert result["errors"]


def test_verify_patch_match_and_mismatch() -> None:
    patch_text = "diff --git a/x b/x\n+fixed\n"
    evidence = _evidence(patch_text)

    matched = verify_evidence(evidence, patch_text=patch_text)
    assert matched["ok"] is True
    assert matched["patch_sha256_matches"] is True

    mismatched = verify_evidence(evidence, patch_text="different patch\n")
    assert mismatched["ok"] is False
    assert mismatched["patch_sha256_matches"] is False
    assert mismatched["errors"]


def test_verify_empty_patch_hash_is_accepted() -> None:
    evidence = _evidence("")
    result = verify_evidence(evidence, patch_text="anything")
    assert result["ok"] is True
    assert result["patch_sha256_matches"] is True


def test_verify_cli_valid_json_output(tmp_path: Path, capsys) -> None:
    evidence = _evidence()
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    code = main(["verify", "--evidence", str(evidence_path), "--json"])

    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["ok"] is True
    assert output["digest"] == evidence["evidence_digest"]


def test_verify_cli_human_output(tmp_path: Path, capsys) -> None:
    evidence = _evidence()
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    code = main(["verify", "--evidence", str(evidence_path)])

    assert code == 0
    output = capsys.readouterr().out
    assert "evidence: valid" in output
    assert evidence["evidence_digest"] in output


def test_verify_cli_exit_codes(tmp_path: Path, capsys) -> None:
    evidence = _evidence()
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    patch_path = tmp_path / "change.patch"
    patch_path.write_text("different patch\n", encoding="utf-8")

    invalid_code = main(
        ["verify", "--evidence", str(evidence_path), "--patch", str(patch_path), "--json"]
    )
    assert invalid_code == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    missing_code = main(["verify", "--evidence", str(tmp_path / "missing.json")])
    assert missing_code == 1
    capsys.readouterr()

    bad_json_path = tmp_path / "bad.json"
    bad_json_path.write_text("{not-json", encoding="utf-8")
    bad_json_code = main(["verify", "--evidence", str(bad_json_path)])
    assert bad_json_code == 1
    capsys.readouterr()
