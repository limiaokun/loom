"""GitHub API-only checkout and publish transport.

Used when the environment can reach api.github.com but not github.com:443 for
git clone/push. It downloads a tarball, builds a local base commit, and
publishes changes through the Git Data API (blobs/tree/commit/ref).
"""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

from greengate.github import GitHubClient


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )


def _must_git(repo_dir: Path, *args: str) -> str:
    result = _git(repo_dir, *args)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def checkout_archive(client: GitHubClient, ref: str, repo_dir: Path) -> str:
    """Extract a GitHub tarball and create a local base commit.

    Returns the remote base commit SHA. The local base commit SHA is stored in
    ``.git/greengate-base.json`` for diffing during publish.
    """
    archive, remote_sha = client.download_archive(ref)
    repo_dir.mkdir(parents=True, exist_ok=True)
    root = repo_dir.resolve()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            parts = PurePosixPath(member.name).parts
            if len(parts) < 2:
                continue
            relative = Path(*parts[1:])
            target = (repo_dir / relative).resolve()
            if root not in target.parents:
                raise RuntimeError(f"unsafe tar path: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is not None:
                target.write_bytes(source.read())
                os.chmod(target, 0o755 if member.mode & 0o111 else 0o644)
    _must_git(repo_dir, "init")
    _must_git(repo_dir, "config", "user.name", "GreenGate")
    _must_git(repo_dir, "config", "user.email", "greengate@users.noreply.github.com")
    _must_git(repo_dir, "add", "-A")
    _must_git(repo_dir, "commit", "-m", "GreenGate base archive")
    local_sha = _must_git(repo_dir, "rev-parse", "HEAD")
    (repo_dir / ".git" / "greengate-base.json").write_text(
        json.dumps({"local_base": local_sha, "remote_base": remote_sha}),
        encoding="utf-8",
    )
    return remote_sha


def local_base_sha(repo_dir: Path) -> str:
    meta_path = repo_dir / ".git" / "greengate-base.json"
    if not meta_path.is_file():
        return _must_git(repo_dir, "rev-parse", "HEAD")
    return str(json.loads(meta_path.read_text(encoding="utf-8"))["local_base"])


def publish_directory(
    client: GitHubClient,
    repo_dir: Path,
    *,
    head_branch: str,
    message: str,
) -> str:
    """Publish the working tree through Git Data API and return the new SHA."""
    meta_path = repo_dir / ".git" / "greengate-base.json"
    if not meta_path.is_file():
        raise RuntimeError("archive checkout metadata is missing")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    local_base = str(meta["local_base"])
    remote_base = str(meta["remote_base"])
    _must_git(repo_dir, "add", "-A")
    diff = _must_git(repo_dir, "diff", "--cached", "--name-status", "--no-renames", local_base)
    if not diff.strip():
        raise RuntimeError("no changes to publish")

    base_commit = client._request(
        "GET", f"/repos/{client.repository}/git/commits/{remote_base}"
    ).json()
    base_tree = base_commit["tree"]["sha"]
    entries: list[dict[str, Any]] = []
    for line in diff.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status, path = parts[0], parts[1]
        full_path = repo_dir / path
        if status == "D":
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            continue
        if full_path.is_symlink():
            raise RuntimeError(f"refusing to publish symlink: {path}")
        content = base64.b64encode(full_path.read_bytes()).decode("ascii")
        blob = client._request(
            "POST",
            f"/repos/{client.repository}/git/blobs",
            json={"content": content, "encoding": "base64"},
        ).json()
        mode = "100755" if os.access(full_path, os.X_OK) else "100644"
        entries.append({"path": path, "mode": mode, "type": "blob", "sha": blob["sha"]})
    if not entries:
        raise RuntimeError("no publishable entries")
    tree = client._request(
        "POST",
        f"/repos/{client.repository}/git/trees",
        json={"base_tree": base_tree, "tree": entries},
    ).json()
    commit = client._request(
        "POST",
        f"/repos/{client.repository}/git/commits",
        json={"message": message, "tree": tree["sha"], "parents": [remote_base]},
    ).json()
    ref_path = f"/repos/{client.repository}/git/ref/heads/{head_branch}"
    try:
        client._request("GET", ref_path).json()
    except RuntimeError as exc:
        if "-> 404" not in str(exc):
            raise
        client._request(
            "POST",
            f"/repos/{client.repository}/git/refs",
            json={"ref": f"refs/heads/{head_branch}", "sha": commit["sha"]},
        )
    else:
        client._request(
            "PATCH",
            f"/repos/{client.repository}/git/refs/heads/{head_branch}",
            json={"sha": commit["sha"], "force": True},
        )
    return str(commit["sha"])
