from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from greengate.app import Settings, create_app
from greengate.store import RunStore


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "test"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "app.py").write_text("def answer():\n    return 1\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "from app import answer\n\ndef test_answer():\n    assert answer() == 2\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    return repo


def _patch(repo: Path) -> str:
    app = repo / "app.py"
    old = app.read_text(encoding="utf-8")
    app.write_text("def answer():\n    return 2\n", encoding="utf-8")
    diff = subprocess.run(
        ["git", "diff"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout
    app.write_text(old, encoding="utf-8")
    return diff


def _client(tmp_path: Path, **overrides) -> TestClient:
    settings = Settings(
        webhook_secret="test",
        db_path=tmp_path / "runs.sqlite3",
        **overrides,
    )
    return TestClient(create_app(settings, RunStore(settings.db_path)))


def test_verify_api_disabled_by_default(tmp_path: Path) -> None:
    client = _client(tmp_path)
    response = client.post(
        "/api/verify",
        json={"repo_path": str(tmp_path), "patch": "x", "test_command": "true"},
    )
    assert response.status_code == 503


def test_verify_api_requires_token_and_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    client = _client(
        tmp_path,
        verify_api_token="verify-secret",
        verify_roots=(str(tmp_path),),
    )
    denied = client.post(
        "/api/verify",
        json={"repo_path": str(repo), "patch": "x", "test_command": "true"},
    )
    assert denied.status_code == 401
    outside = client.post(
        "/api/verify",
        json={"repo_path": "/tmp", "patch": "x", "test_command": "true"},
        headers={"X-GreenGate-Verify-Token": "verify-secret"},
    )
    assert outside.status_code == 403


def test_verify_api_allows_counterfactual_fix(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo)
    client = _client(
        tmp_path,
        verify_api_token="verify-secret",
        verify_roots=(str(tmp_path),),
    )
    response = client.post(
        "/api/verify",
        json={
            "repo_path": str(repo),
            "patch": patch,
            "test_command": f"{sys.executable} -m pytest -q",
            "runs": 1,
            "negative_runs": 1,
        },
        headers={"X-GreenGate-Verify-Token": "verify-secret"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verification"]["verdict"] == "allow"
    assert len(body["predicate_digest"]) == 64
    assert body["predicate"]["predicate"]["verdict"] == "allow"
