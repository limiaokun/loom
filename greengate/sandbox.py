"""Sandbox resolution and Docker command wrapping.

Policy values:
- ``required``: fail closed when Docker is unavailable (default for production).
- ``preferred``: use Docker when available, otherwise local (explicit opt-in).
- ``local``: always run on the host (development/testing only).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

SandboxPolicy = str  # "required" | "preferred" | "local"
_STRICTNESS = {"local": 0, "preferred": 1, "required": 2}


def stricter_policy(global_policy: str, repo_policy: str | None) -> str:
    """Repository config may tighten the sandbox, never weaken it."""
    base = (global_policy or "required").strip().lower()
    if not repo_policy:
        return base
    candidate = repo_policy.strip().lower()
    if candidate not in _STRICTNESS:
        return base
    return candidate if _STRICTNESS[candidate] >= _STRICTNESS.get(base, 2) else base


@dataclass(frozen=True)
class SandboxDecision:
    mode: str  # "docker" | "local" | ""
    ok: bool
    policy: str
    reason: str | None = None

    @property
    def isolated(self) -> bool:
        return self.mode == "docker"


def docker_available(executable: str = "docker") -> bool:
    path = shutil.which(executable)
    if not path:
        return False
    try:
        import subprocess

        completed = subprocess.run(
            [path, "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return False
    return completed.returncode == 0


def resolve_sandbox(
    policy: SandboxPolicy,
    *,
    docker_check=docker_available,
) -> SandboxDecision:
    normalized = (policy or "required").strip().lower()
    if normalized == "local":
        return SandboxDecision(mode="local", ok=True, policy=normalized)
    if normalized not in {"required", "preferred"}:
        return SandboxDecision(
            mode="",
            ok=False,
            policy=normalized,
            reason=f"unknown sandbox policy: {policy!r}",
        )
    available = bool(docker_check())
    if available:
        return SandboxDecision(mode="docker", ok=True, policy=normalized)
    if normalized == "required":
        return SandboxDecision(
            mode="",
            ok=False,
            policy=normalized,
            reason="docker_unavailable: sandbox policy is 'required'",
        )
    return SandboxDecision(mode="local", ok=True, policy=normalized)


def build_docker_command(
    argv: list[str],
    *,
    repo_dir: Path,
    image: str,
    network: str = "none",
    memory_mb: int = 2048,
    cpus: float = 2.0,
    pids_limit: int = 256,
    read_only_root: bool = True,
    env_allowlist: tuple[str, ...] = (),
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """Wrap an agent command in a hardened ``docker run`` invocation."""
    args: list[str] = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        network or "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        str(pids_limit),
        "--memory",
        f"{memory_mb}m",
        "--cpus",
        str(cpus),
        "-v",
        f"{repo_dir}:/workspace",
        "-w",
        "/workspace",
    ]
    if read_only_root:
        args.extend(["--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m"])
    for key in env_allowlist:
        value = (extra_env or {}).get(key) or os.environ.get(key)
        if value:
            args.extend(["-e", f"{key}={value}"])
    for key, value in (extra_env or {}).items():
        if key not in env_allowlist and value:
            args.extend(["-e", f"{key}={value}"])
    args.extend([image, *argv])
    return args
