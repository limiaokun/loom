"""Verify an existing GitHub pull request with the counterfactual verifier."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from greengate.api_transport import checkout_archive
from greengate.github import GitHubClient, client_for_repository
from greengate.predicate import build_statement, statement_digest
from greengate.verifier import verify_patch


def verify_pull_request(
    number: int,
    test_command: str,
    *,
    repository: str | None = None,
    client: GitHubClient | None = None,
    runs: int = 3,
    negative_runs: int = 1,
    allow_test_changes: bool = False,
) -> dict[str, Any]:
    if client is None:
        if not repository:
            raise RuntimeError("repository is required when no client is provided")
        client = client_for_repository(repository)
    pr = client.get_pull_request(number)
    base_sha = str(pr["base"]["sha"])
    head_sha = str(pr["head"]["sha"])
    diff = client.get_pull_request_diff(number)
    workdir = Path(tempfile.mkdtemp(prefix="greengate-pr-"))
    try:
        repo_dir = workdir / "repo"
        checkout_archive(client, base_sha, repo_dir)
        result = verify_patch(
            repo_dir,
            diff,
            test_command,
            runs=runs,
            negative_runs=negative_runs,
            allow_test_changes=allow_test_changes,
        )
        statement = build_statement(
            repo_dir, result, repository=client.repository, base_sha=base_sha
        )
        return {
            "pull_request": {
                "number": number,
                "repository": client.repository,
                "base_sha": base_sha,
                "head_sha": head_sha,
                "base_ref": pr["base"].get("ref"),
                "head_ref": pr["head"].get("ref"),
                "html_url": pr.get("html_url"),
            },
            "verification": result.to_dict(),
            "predicate": statement,
            "predicate_digest": statement_digest(statement),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
