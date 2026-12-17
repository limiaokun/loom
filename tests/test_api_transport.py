from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

from greengate.api_transport import checkout_archive, local_base_sha, publish_directory


class _Response:
    def __init__(self, data: dict):
        self._data = data

    def json(self):
        return self._data


class FakeArchiveClient:
    repository = "acme/demo"

    def __init__(self, archive: bytes):
        self.archive = archive
        self.calls: list[tuple[str, str, dict | None]] = []

    def download_archive(self, ref: str):
        return self.archive, "base-sha"

    def _request(self, method: str, path: str, **kwargs):
        self.calls.append((method, path, kwargs.get("json")))
        if path.endswith("/git/commits/base-sha"):
            return _Response({"tree": {"sha": "base-tree"}})
        if path.endswith("/git/blobs"):
            return _Response({"sha": "blob-sha"})
        if path.endswith("/git/trees"):
            return _Response({"sha": "new-tree"})
        if path.endswith("/git/commits"):
            return _Response({"sha": "commit-sha"})
        if path.endswith("/git/ref/heads/greengate/ci-1"):
            raise RuntimeError("github GET ref -> 404: not found")
        if path.endswith("/git/refs"):
            return _Response({"ref": "refs/heads/greengate/ci-1"})
        raise AssertionError(f"unexpected call: {method} {path}")


def _archive(tmp_path: Path) -> bytes:
    source = tmp_path / "source"
    source.mkdir()
    (source / "app.py").write_text("def answer():\n    return 1\n", encoding="utf-8")
    (source / "README.md").write_text("demo\n", encoding="utf-8")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.add(source, arcname="acme-demo-abc123")
    return buffer.getvalue()


def test_archive_checkout_and_publish(tmp_path: Path) -> None:
    client = FakeArchiveClient(_archive(tmp_path))
    repo_dir = tmp_path / "repo"
    remote_sha = checkout_archive(client, "main", repo_dir)
    assert remote_sha == "base-sha"
    assert (repo_dir / "app.py").is_file()
    assert (
        local_base_sha(repo_dir)
        == subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_dir,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )

    (repo_dir / "app.py").write_text("def answer():\n    return 2\n", encoding="utf-8")
    (repo_dir / "new.txt").write_text("new\n", encoding="utf-8")
    head_sha = publish_directory(
        client,
        repo_dir,
        head_branch="greengate/ci-1",
        message="fix",
    )
    assert head_sha == "commit-sha"
    tree_call = [call for call in client.calls if call[1].endswith("/git/trees")][0]
    paths = {entry["path"] for entry in tree_call[2]["tree"]}
    assert paths == {"app.py", "new.txt"}
    assert any(call[1].endswith("/git/refs") for call in client.calls)


def test_publish_refuses_symlink(tmp_path: Path) -> None:
    client = FakeArchiveClient(_archive(tmp_path))
    repo_dir = tmp_path / "repo"
    checkout_archive(client, "main", repo_dir)
    (repo_dir / "link").symlink_to("/etc/hosts")
    try:
        publish_directory(client, repo_dir, head_branch="greengate/ci-1", message="x")
    except RuntimeError as exc:
        assert "symlink" in str(exc)
    else:
        raise AssertionError("symlink should not be published")
