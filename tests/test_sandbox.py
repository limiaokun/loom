from __future__ import annotations

from pathlib import Path

from greengate.sandbox import build_docker_command, resolve_sandbox


def test_required_fails_closed_without_docker():
    decision = resolve_sandbox("required", docker_check=lambda: False)
    assert decision.ok is False
    assert decision.mode == ""
    assert "docker" in (decision.reason or "").lower()


def test_required_uses_docker_when_available():
    decision = resolve_sandbox("required", docker_check=lambda: True)
    assert decision.ok is True
    assert decision.mode == "docker"
    assert decision.isolated is True


def test_preferred_falls_back_to_local():
    decision = resolve_sandbox("preferred", docker_check=lambda: False)
    assert decision.ok is True
    assert decision.mode == "local"


def test_local_never_checks_docker():
    called = []
    decision = resolve_sandbox("local", docker_check=lambda: called.append(True) or False)
    assert decision.ok is True
    assert decision.mode == "local"
    assert called == []


def test_unknown_policy_fails_closed():
    decision = resolve_sandbox("whatever")
    assert decision.ok is False


def test_docker_command_is_hardened():
    cmd = build_docker_command(
        ["codex", "exec"],
        repo_dir=Path("/repo"),
        image="greengate-sandbox:latest",
        network="none",
        env_allowlist=("DEEPSEEK_API_KEY",),
        extra_env={"DEEPSEEK_API_KEY": "secret"},
    )
    assert cmd[:2] == ["docker", "run"]
    assert "--cap-drop" in cmd and "ALL" in cmd
    assert "--security-opt" in cmd and "no-new-privileges" in cmd
    assert "--read-only" in cmd
    assert "--network" in cmd and "none" in cmd
    assert "-v" in cmd and "/repo:/workspace" in cmd
    assert "-e" in cmd and "DEEPSEEK_API_KEY=secret" in cmd
    assert cmd[-3:] == ["greengate-sandbox:latest", "codex", "exec"]


def test_repo_config_cannot_weaken_sandbox():
    from greengate.sandbox import stricter_policy

    assert stricter_policy("required", "local") == "required"
    assert stricter_policy("required", "preferred") == "required"
    assert stricter_policy("preferred", "required") == "required"
    assert stricter_policy("local", "required") == "required"
    assert stricter_policy("local", None) == "local"
