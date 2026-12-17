from __future__ import annotations

import io
import subprocess
import sys
import tarfile
from pathlib import Path

from greengate.pr_verify import verify_pull_request


class FakePRClient:
    repository = "acme/demo"

    def __init__(self, archive: bytes, diff: str):
        self.archive = archive
        self.diff = diff

    def get_pull_request(self, number: int):
        return {
            "number": number,
            "html_url": "https://example.test/pr/1",
            "base": {"sha": "base-sha", "ref": "main"},
            "head": {"sha": "head-sha", "ref": "feature"},
        }

    def get_pull_request_diff(self, number: int):
        return self.diff

    def download_archive(self, ref: str):
        return self.archive, "base-sha"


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


def _diff(repo: Path) -> str:
    app = repo / "app.py"
    old = app.read_text(encoding="utf-8")
    app.write_text("def answer():\n    return 2\n", encoding="utf-8")
    diff = subprocess.run(
        ["git", "diff"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout
    app.write_text(old, encoding="utf-8")
    return diff


def _archive(repo: Path) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in ("app.py", "test_app.py"):
            tar.add(repo / path, arcname=f"acme-demo/{path}")
    return buffer.getvalue()


def test_verify_pull_request(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    client = FakePRClient(_archive(repo), _diff(repo))
    data = verify_pull_request(
        1,
        f"{sys.executable} -m pytest -q",
        client=client,
        runs=1,
        negative_runs=1,
    )
    assert data["verification"]["verdict"] == "allow"
    assert data["pull_request"]["head_sha"] == "head-sha"
    assert data["predicate"]["predicate"]["base_sha"] == "base-sha"
    assert len(data["predicate_digest"]) == 64
