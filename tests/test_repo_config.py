from __future__ import annotations

from greengate.repo_config import parse_repo_config


def test_parse_full_config():
    config = parse_repo_config(
        """
        test_command: "uv run pytest -q"
        sandbox: preferred
        max_tokens: 50000
        paths:
          forbidden: ["infra/**"]
          review: ["deploy/**"]
        """
    )
    assert config.error is None
    assert config.test_command == "uv run pytest -q"
    assert config.sandbox_policy == "preferred"
    assert config.max_tokens == 50000
    assert config.forbidden_paths == ("infra/**",)
    assert config.review_paths == ("deploy/**",)


def test_invalid_config_is_reported():
    config = parse_repo_config("test_command: [bad]\n")
    assert config.error
    assert "test_command" in config.error


def test_invalid_sandbox_is_reported():
    config = parse_repo_config("sandbox: nope\n")
    assert config.error
    assert "sandbox" in config.error


def test_skip_config():
    config = parse_repo_config("skip: true\nskip_reason: docs only\n")
    assert config.skip is True
    assert config.skip_reason == "docs only"


def test_parse_verification_config():
    config = parse_repo_config(
        """
        verification:
          runs: 5
          negative_runs: 2
          allow_test_changes: false
        """
    )
    assert config.error is None
    assert config.verification_runs == 5
    assert config.verification_negative_runs == 2
    assert config.allow_test_changes is False


def test_invalid_verification_config():
    assert parse_repo_config("verification:\n  runs: 0\n").error
    assert parse_repo_config("verification:\n  allow_test_changes: yes\n").error is None
    assert parse_repo_config("verification:\n  allow_test_changes: maybe\n").error
