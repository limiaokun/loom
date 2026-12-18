"""Static invariants for the sandbox image and its CI job.

These run without a docker daemon, so they hold on every developer machine and
in CI. The behavioural check (a real build plus an in-container smoke run) lives
in ``scripts/sandbox_smoke.py``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "deploy" / "sandbox.Dockerfile"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _load_smoke_module():
    spec = importlib.util.spec_from_file_location(
        "sandbox_smoke", ROOT / "scripts" / "sandbox_smoke.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _instructions(text: str) -> list[tuple[str, str]]:
    """(KEYWORD, operand) pairs, ignoring comments and blank lines."""
    parsed: list[tuple[str, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        keyword, _, operand = stripped.partition(" ")
        parsed.append((keyword.upper(), operand.strip()))
    return parsed


def test_image_ends_up_as_an_unprivileged_user() -> None:
    instructions = _instructions(DOCKERFILE.read_text("utf-8"))
    users = [operand for keyword, operand in instructions if keyword == "USER"]
    assert users, "sandbox image declares no USER and therefore runs as root"
    assert users[-1].split(":")[0] not in {"root", "0"}


def test_image_has_the_tooling_the_smoke_test_requires() -> None:
    text = DOCKERFILE.read_text("utf-8")
    instructions = _instructions(text)
    joined = " ".join(line for line in text.splitlines() if not line.startswith("#"))
    assert ("WORKDIR", "/workspace") in instructions
    assert "python3" in joined
    assert "git" in joined
    assert "@openai/codex@" in joined, "the agent CLI must stay version-pinned"


def test_smoke_args_are_hardened_and_carry_no_credentials() -> None:
    smoke = _load_smoke_module()
    args = smoke.docker_run_args("greengate-sandbox:test", Path("/tmp/ws"))

    assert args[:2] == ["docker", "run"]
    assert "--network" in args and "none" in args
    assert "--cap-drop" in args and "ALL" in args
    assert "--read-only" in args
    assert "--security-opt" in args and "no-new-privileges" in args
    assert "-w" in args and "/workspace" in args
    # No env is forwarded at all: the CI job must never need a real token.
    assert "-e" not in args and "--env" not in args


def test_container_script_fails_closed_on_root() -> None:
    script = _load_smoke_module().CONTAINER_SCRIPT
    assert "id -u" in script
    assert "workspace_writable=yes" in script
    assert "python3" in script and "git --version" in script


def test_validate_rejects_a_root_container() -> None:
    smoke = _load_smoke_module()
    checks = {
        "user": "root",
        "uid": "0",
        "cwd": "/workspace",
        "python": "3.11",
        "pip": "pip 23.0.1",
        "git": "git version 2.39.5",
        "codex": "codex-cli 0.177.4",
        "workspace_writable": "yes",
    }
    problems = smoke.validate(checks)
    assert any("uid 0" in problem for problem in problems)
    assert any("root" in problem for problem in problems)


def test_validate_accepts_a_healthy_container() -> None:
    smoke = _load_smoke_module()
    checks = {
        "user": "node",
        "uid": "1000",
        "cwd": "/workspace",
        "python": "3.11",
        "pip": "pip 23.0.1",
        "git": "git version 2.39.5",
        "codex": "codex-cli 0.177.4",
        "workspace_writable": "yes",
    }
    assert smoke.validate(checks) == []


@pytest.mark.parametrize(
    "key,value", [("workspace_writable", "no"), ("git", ""), ("python", "2.7")]
)
def test_validate_reports_a_degraded_container(key: str, value: str) -> None:
    smoke = _load_smoke_module()
    checks = {
        "user": "node",
        "uid": "1000",
        "cwd": "/workspace",
        "python": "3.11",
        "pip": "pip 23.0.1",
        "git": "git version 2.39.5",
        "codex": "codex-cli 0.177.4",
        "workspace_writable": "yes",
    }
    checks[key] = value
    assert smoke.validate(checks)


def test_ci_runs_the_sandbox_job_without_gating_the_test_job() -> None:
    workflow = yaml.safe_load(CI.read_text("utf-8"))
    jobs = workflow["jobs"]

    assert "sandbox" in jobs, "CI must build and smoke-test the sandbox image"
    assert "test" in jobs
    test_needs = jobs["test"].get("needs") or []
    if isinstance(test_needs, str):
        test_needs = [test_needs]
    assert "sandbox" not in test_needs, "the test job must not be blocked by the sandbox job"

    runs = [
        step.get("run", "")
        for step in jobs["sandbox"]["steps"]
        if isinstance(step, dict) and "run" in step
    ]
    assert any("sandbox_smoke.py" in command for command in runs)
    assert not any("secrets." in command for command in runs)


def test_ci_actions_stay_pinned_to_full_shas() -> None:
    workflow = yaml.safe_load(CI.read_text("utf-8"))
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if not uses:
                continue
            ref = uses.rsplit("@", 1)[-1]
            assert len(ref) == 40 and all(char in "0123456789abcdef" for char in ref), uses
