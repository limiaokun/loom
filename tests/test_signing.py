from __future__ import annotations

from pathlib import Path

import pytest

from greengate.signing import SigningError, sign_statement_file


def test_sign_statement_file(monkeypatch, tmp_path: Path) -> None:
    statement = tmp_path / "statement.json"
    statement.write_text("{}", encoding="utf-8")
    bundle = tmp_path / "bundle.json"
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        bundle.write_text('{"signature":"fake"}', encoding="utf-8")
        return type("Completed", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr("greengate.signing.shutil.which", lambda _: "/usr/bin/cosign")
    monkeypatch.setattr("greengate.signing.subprocess.run", fake_run)
    result = sign_statement_file(statement, bundle)
    assert result["bundle"] == str(bundle)
    assert len(result["bundle_sha256"]) == 64
    assert "sign-blob" in calls[0]
    assert "--bundle" in calls[0]


def test_sign_statement_requires_cosign(monkeypatch, tmp_path: Path) -> None:
    statement = tmp_path / "statement.json"
    statement.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("greengate.signing.shutil.which", lambda _: None)
    with pytest.raises(SigningError):
        sign_statement_file(statement, tmp_path / "bundle.json")


def test_verify_predicate_cli(monkeypatch, tmp_path: Path) -> None:
    from greengate.cli import main

    statement = tmp_path / "statement.json"
    statement.write_text("{}", encoding="utf-8")
    bundle = tmp_path / "bundle.json"
    bundle.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("greengate.signing.shutil.which", lambda _: "/usr/bin/cosign")
    monkeypatch.setattr(
        "greengate.signing.subprocess.run",
        lambda *args, **kwargs: type(
            "Completed", (), {"returncode": 0, "stdout": "", "stderr": ""}
        )(),
    )
    assert (
        main(
            [
                "verify-predicate",
                "--statement",
                str(statement),
                "--bundle",
                str(bundle),
            ]
        )
        == 0
    )
