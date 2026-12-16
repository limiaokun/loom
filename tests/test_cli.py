from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from greengate.cli import _serve


def test_serve_refuses_public_bind_without_api_token(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("GREENGATE_API_TOKEN", raising=False)
    monkeypatch.setenv("GREENGATE_WEBHOOK_SECRET", "x")
    args = SimpleNamespace(
        host="0.0.0.0",
        port=8790,
        db=str(tmp_path / "runs.sqlite3"),
        webhook_secret="x",
    )
    assert _serve(args) == 2
    assert "refusing" in capsys.readouterr().err
