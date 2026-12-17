"""Verify a pull request and publish the result as a Check Run."""

from __future__ import annotations

from typing import Any

from greengate.github import GitHubClient
from greengate.pr_verify import verify_pull_request
from greengate.repo_config import RepoConfig, parse_repo_config


def _conclusion(verdict: str) -> str:
    return {
        "allow": "success",
        "block": "failure",
    }.get(verdict, "action_required")


def _pr_config(client: GitHubClient, base_sha: str) -> RepoConfig:
    text = client.get_file_text(".greengate.yml", base_sha)
    return parse_repo_config(text) if text else RepoConfig()


def _effective_settings(
    config: RepoConfig,
    *,
    test_command: str,
    runs: int,
    negative_runs: int,
    allow_test_changes: bool,
) -> tuple[str, int, int, bool]:
    effective_test = config.test_command or test_command
    effective_runs = runs
    if config.verification_runs is not None:
        effective_runs = max(effective_runs, config.verification_runs)
    effective_negative = negative_runs
    if config.verification_negative_runs is not None:
        effective_negative = max(effective_negative, config.verification_negative_runs)
    effective_allow = allow_test_changes
    if not allow_test_changes:
        effective_allow = False
    elif config.allow_test_changes is not None:
        effective_allow = config.allow_test_changes
    return effective_test, effective_runs, effective_negative, effective_allow


def verify_pr_and_check(
    number: int,
    *,
    client: GitHubClient,
    test_command: str = "",
    runs: int = 3,
    negative_runs: int = 1,
    allow_test_changes: bool = False,
    public_url: str = "",
) -> dict[str, Any]:
    pr = client.get_pull_request(number)
    base_sha = str(pr["base"]["sha"])
    config = _pr_config(client, base_sha)
    if config.error:
        check = client.upsert_check_run(
            head_sha=str(pr["head"]["sha"]),
            name="GreenGate / verification",
            conclusion="action_required",
            title="GreenGate configuration is invalid",
            summary=config.error[:1000],
            details_url=None,
        )
        return {"skipped": "config_invalid", "check": check}
    test_command, runs, negative_runs, allow_test_changes = _effective_settings(
        config,
        test_command=test_command,
        runs=runs,
        negative_runs=negative_runs,
        allow_test_changes=allow_test_changes,
    )
    if not test_command.strip():
        check = client.upsert_check_run(
            head_sha=str(pr["head"]["sha"]),
            name="GreenGate / verification",
            conclusion="action_required",
            title="Test command is not configured",
            summary="Set test_command in .greengate.yml or GREENGATE_TEST_COMMAND.",
            details_url=None,
        )
        return {"skipped": "test_command_missing", "check": check}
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
