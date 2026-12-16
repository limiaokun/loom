"""Run a local coding CLI in a repository and collect the patch."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from greengate.evidence import redact
from greengate.sandbox import build_docker_command

_EXECUTABLES = {
    "claude-code": "claude",
    "codex": "codex",
    "cursor-agent": "cursor-agent",
    "deepseek-harness": "dsh",
}
_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


@dataclass(frozen=True)
class AgentConfig:
    backend: str
    model: str = ""
    command: str = ""
    timeout_seconds: int = 300
    env_allowlist: tuple[str, ...] = ()
    clear_proxy: bool = True
    sandbox_mode: str = "local"
    sandbox_image: str = ""
    sandbox_network: str = "none"


@dataclass(frozen=True)
class AgentOutcome:
    backend: str
    model: str
    command_display: list[str]
    exit_code: int
    timed_out: bool
    output: str
    patch: str
    changed_files: list[str]
    duration_ms: int
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _sanitized_env(config: AgentConfig, *, mode: str = "fix") -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not any(marker in key.upper() for marker in _SECRET_MARKERS)
    }
    for key in config.env_allowlist:
        value = os.environ.get(key)
        if value:
            env[key] = value
    if config.clear_proxy:
        for key in list(env):
            if key.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
                env.pop(key, None)
        existing = env.get("NO_PROXY") or env.get("no_proxy") or ""
        local = ["localhost", "127.0.0.1", "::1"]
        env["NO_PROXY"] = ",".join([item for item in [existing, *local] if item])
        env["no_proxy"] = env["NO_PROXY"]
    if config.backend == "deepseek-harness":
        env["DSH_PERMISSION_MODE"] = "workspace-write" if mode == "fix" else "read-only"
    return env


def _executable(config: AgentConfig) -> list[str]:
    raw = (config.command or "").strip()
    if raw:
        candidate = Path(raw.strip('"').strip("'"))
        if candidate.is_file():
            return [str(candidate)]
        return shlex.split(raw, posix=os.name != "nt")
    name = _EXECUTABLES.get(config.backend)
    if not name:
        raise ValueError(f"unsupported agent backend: {config.backend}")
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"agent backend {config.backend!r} is not installed on this host")
    return [found]


def _pick_codex_model(executable: str, env: dict[str, str]) -> str:
    completed = subprocess.run(
        [executable, "debug", "models"],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError("codex debug models failed")
    try:
        rows = json.loads(completed.stdout).get("models", [])
    except json.JSONDecodeError as exc:
        raise RuntimeError("codex debug models returned invalid JSON") from exc
    candidates = [
        row
        for row in rows
        if isinstance(row, dict)
        and row.get("visibility") == "list"
        and row.get("supported_in_api", True)
    ]
    if not candidates:
        raise RuntimeError("Codex model catalog returned no usable model")
    candidates.sort(key=lambda row: int(row.get("priority") or 1000))
    return str(candidates[0]["slug"])


def _build_invocation(
    config: AgentConfig,
    *,
    prompt: str,
) -> tuple[list[str], str, dict[str, str]]:
    executable = _executable(config)
    env = _sanitized_env(config)
    model = (config.model or "").strip()
    if model.lower() == "auto":
        if config.backend != "codex":
            raise RuntimeError("agent model 'auto' is only supported for Codex")
        model = _pick_codex_model(executable[0], env)
    if config.backend == "claude-code":
        args = ["--print", "--output-format", "text", "--permission-mode", "acceptEdits"]
    elif config.backend == "codex":
        args = ["exec", "--sandbox", "workspace-write"]
    elif config.backend == "cursor-agent":
        args = ["-p"]
    elif config.backend == "deepseek-harness":
        args = ["--profile", "headless"]
    else:
        raise ValueError(f"unsupported agent backend: {config.backend}")
    if model and config.backend in {"claude-code", "codex", "cursor-agent"}:
        args = ["--model", model, *args]
    return [*executable, *args], prompt, env


_TOKEN_PATTERNS = (
    re.compile(r"tokens?\s+used\s*[:\n]?\s*([\d,]+)", re.IGNORECASE),
    re.compile(r"total[_-]?tokens\"?\s*[:=]\s*\"?([\d,]+)", re.IGNORECASE),
    re.compile(r"tokens?\s*[:=]\s*([\d,]+)", re.IGNORECASE),
)


def parse_tokens_used(output: str) -> int:
    for pattern in _TOKEN_PATTERNS:
        match = pattern.search(output or "")
        if match:
            try:
                return int(match.group(1).replace(",", ""))
            except ValueError:
                continue
    return 0


def _collect_patch(repo_dir: Path, env: dict[str, str]) -> tuple[str, list[str]]:
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, env=env, check=True, capture_output=True)
    names = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z"],
        cwd=repo_dir,
        env=env,
        check=True,
        capture_output=True,
    ).stdout
    changed = [item for item in names.decode("utf-8", errors="replace").split("\0") if item]
    patch = subprocess.run(
        ["git", "diff", "--cached", "--binary", "--full-index", "--no-color"],
        cwd=repo_dir,
        env=env,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8", errors="replace")
    return patch, changed


def run_agent(
    config: AgentConfig,
    *,
    repo_dir: Path,
    prompt: str,
    mode: str = "fix",
    model_override: str | None = None,
) -> AgentOutcome:
    if model_override:
        config = AgentConfig(
            backend=config.backend,
            model=model_override,
            command=config.command,
            timeout_seconds=config.timeout_seconds,
            env_allowlist=config.env_allowlist,
            clear_proxy=config.clear_proxy,
        )
    try:
        argv, stdin_text, env = _build_invocation(config, prompt=prompt)
        if config.sandbox_mode == "docker":
            if not config.sandbox_image:
                raise RuntimeError("sandbox_image is required for docker sandbox")
            argv = build_docker_command(
                argv,
                repo_dir=repo_dir,
                image=config.sandbox_image,
                network=config.sandbox_network,
                env_allowlist=config.env_allowlist,
                extra_env=env,
            )
    except Exception as exc:  # noqa: BLE001
        return AgentOutcome(
            backend=config.backend,
            model=config.model,
            command_display=[],
            exit_code=-1,
            timed_out=False,
            output="",
            patch="",
            changed_files=[],
            duration_ms=0,
            error=f"{type(exc).__name__}: {exc}",
        )
    started = time.monotonic()
    timed_out = False
    try:
        completed = subprocess.run(
            argv,
            cwd=repo_dir,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            input=stdin_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=config.timeout_seconds,
            check=False,
        )
        exit_code = int(completed.returncode)
        output = redact(completed.stdout or "")
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        raw = exc.stdout or ""
        output = redact(
            raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        )
    duration_ms = int((time.monotonic() - started) * 1000)
    error = None
    if timed_out:
        error = f"agent timed out after {config.timeout_seconds}s"
    elif exit_code != 0:
        error = f"agent exited with code {exit_code}"
    try:
        patch, changed_files = _collect_patch(repo_dir, env)
    except Exception as exc:  # noqa: BLE001
        patch, changed_files = "", []
        error = error or f"patch collection failed: {type(exc).__name__}: {exc}"
    display = ["<prompt>" if prompt in item else item for item in argv]
    return AgentOutcome(
        backend=config.backend,
        model=config.model,
        command_display=display,
        exit_code=exit_code,
        timed_out=timed_out,
        output=output[-120_000:],
        patch=patch,
        changed_files=changed_files,
        duration_ms=duration_ms,
        error=error,
        metadata={"stdin": bool(stdin_text), "tokens_used": parse_tokens_used(output)},
    )
