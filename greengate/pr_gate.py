"""Verify a pull request and publish the result as a Check Run."""

from __future__ import annotations

from typing import Any

from greengate.github import GitHubClient
from greengate.pr_verify import verify_pull_request


def _conclusion(verdict: str) -> str:
    return {
        "allow": "success",
        "block": "failure",
    }.get(verdict, "action_required")


def verify_pr_and_check(
    number: int,
    *,
    client: GitHubClient,
    test_command: str,
    runs: int = 3,
    negative_runs: int = 1,
    allow_test_changes: bool = False,
    public_url: str = "",
) -> dict[str, Any]:
    data = verify_pull_request(
        number,
        test_command,
        repository=client.repository,
        client=client,
        runs=runs,
        negative_runs=negative_runs,
        allow_test_changes=allow_test_changes,
    )
    # A synchronize event may have raced a newer commit; never publish a stale
    # check on an old head SHA.
    current = client.get_pull_request(number)
    if str(current.get("head", {}).get("sha")) != data["pull_request"]["head_sha"]:
        return {"skipped": "head_changed", "pull_request": data["pull_request"]}
    verdict = data["verification"]["verdict"]
    details_url = f"{public_url.rstrip('/')}/#pr/{number}" if public_url.strip() else None
    check = client.upsert_check_run(
        head_sha=data["pull_request"]["head_sha"],
        name="GreenGate / verification",
        conclusion=_conclusion(verdict),
        title="Counterfactual PR verification",
        summary="; ".join(data["verification"]["reasons"])[:1000],
        details_url=details_url,
    )
    return {**data, "check": check}
