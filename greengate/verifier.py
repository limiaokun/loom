"""Adversarial counterfactual verification for an Agent patch.

The verifier is intentionally independent of the Agent: it receives a clean
repository at a base commit, a patch, and the test command. It then checks:

1. baseline: the test command fails repeatedly on the base commit
2. patch: the patch applies cleanly
3. patched: the test command passes repeatedly with the patch
4. negative control: reverting the patch makes the command fail again
5. test integrity: the patch does not modify test files (configurable)

A patch is only allowed when all five checks hold.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from greengate.test_integrity import TestIntegrityReport, analyze_patch

_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
_TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs"}
_TEST_SUFFIXES = (".test.py", ".spec.py", ".test.ts", ".spec.ts", ".test.js", ".spec.js")
_IGNORED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".git",
}
_IGNORED_SUFFIXES = (".pyc", ".pyo", ".class", ".log")
_MAX_OUTPUT = 4000


@dataclass(frozen=True)
class CommandRun:
    status: str  # passed | failed | timeout | error
    exit_code: int
    output: str
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "output": self.output[-_MAX_OUTPUT:],
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class VerificationResult:
    verdict: str  # allow | block | inconclusive
    reasons: list[str]
    baseline: list[CommandRun] = field(default_factory=list)
    patched: list[CommandRun] = field(default_factory=list)
    negative: list[CommandRun] = field(default_factory=list)
    test_files_changed: list[str] = field(default_factory=list)
    test_integrity: dict[str, Any] = field(default_factory=dict)
    patch_sha256: str = ""
    test_command: str = ""
    runs: int = 3
    negative_runs: int = 1
    duration_ms: int = 0

    @property
    def allowed(self) -> bool:
        return self.verdict == "allow"

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "allowed": self.allowed,
            "reasons": self.reasons,
            "baseline": [run.to_dict() for run in self.baseline],
            "patched": [run.to_dict() for run in self.patched],
            "negative": [run.to_dict() for run in self.negative],
            "test_files_changed": self.test_files_changed,
            "test_integrity": self.test_integrity,
            "patch_sha256": self.patch_sha256,
            "test_command": self.test_command,
            "runs": self.runs,
            "negative_runs": self.negative_runs,
            "duration_ms": self.duration_ms,
        }


def is_test_file(path: str) -> bool:
    normalized = path.replace("\\", "/").lstrip("./")
    parts = normalized.split("/")
    name = parts[-1]
    if any(part in _IGNORED_DIRS for part in parts) or name.endswith(_IGNORED_SUFFIXES):
        return False
    return (
        any(part in _TEST_DIRS for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(_TEST_SUFFIXES)
        or name.endswith("_test.py")
    )


def _sanitized_env(env: dict[str, str] | None = None) -> dict[str, str]:
    source = dict(os.environ if env is None else env)
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if upper.startswith("GREENGATE_"):
            continue
        if any(marker in upper for marker in _SECRET_MARKERS):
            continue
        cleaned[key] = value
    return cleaned


def run_command(
    command: str,
    cwd: Path,
    *,
    timeout: int = 1800,
    env: dict[str, str] | None = None,
) -> CommandRun:
    argv: list[str] | str = ["sh", "-c", command]
    use_shell = False
    if os.name == "nt":
        argv = command
        use_shell = True
    started = time.monotonic()
    try:
        completed = subprocess.run(
            argv,
            cwd=cwd,
            env=_sanitized_env(env),
            shell=use_shell,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
        status = "passed" if completed.returncode == 0 else "failed"
        return CommandRun(
            status=status,
            exit_code=int(completed.returncode),
            output=(completed.stdout or "")[-_MAX_OUTPUT:],
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or ""
        output = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        return CommandRun(
            status="timeout",
            exit_code=-1,
            output=output[-_MAX_OUTPUT:],
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except OSError as exc:
        return CommandRun(
            status="error",
            exit_code=-1,
            output=f"{type(exc).__name__}: {exc}",
            duration_ms=int((time.monotonic() - started) * 1000),
        )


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


def _changed_files(repo_dir: Path) -> list[str]:
    tracked = _git(repo_dir, "diff", "--name-only", "HEAD")
    untracked = _git(repo_dir, "ls-files", "--others", "--exclude-standard")
    paths: list[str] = []
    for output in (tracked.stdout, untracked.stdout):
        paths.extend(line.strip() for line in output.splitlines() if line.strip())
    return sorted(set(paths))


def _cleanup(repo_dir: Path) -> None:
    _git(repo_dir, "reset", "--hard", "HEAD")
    _git(repo_dir, "clean", "-fd")


def verify_patch(
    repo_dir: Path,
    patch_text: str,
    test_command: str,
    *,
    runs: int = 3,
    negative_runs: int = 1,
    timeout: int = 1800,
    allow_test_changes: bool = False,
    env: dict[str, str] | None = None,
    command_runner: Callable[[str, Path], CommandRun] | None = None,
    baseline_runs: list[CommandRun] | None = None,
) -> VerificationResult:
    """Run the full counterfactual verification and return a verdict."""
    started = time.monotonic()
    runs = max(1, min(int(runs), 10))
    negative_runs = max(1, min(int(negative_runs), 10))
    patch_sha = hashlib.sha256(patch_text.encode("utf-8", errors="replace")).hexdigest()
    reasons: list[str] = []
    baseline: list[CommandRun] = []
    patched: list[CommandRun] = []
    negative: list[CommandRun] = []
    test_files_changed: list[str] = []
    integrity: TestIntegrityReport | None = None

    def run_tests() -> CommandRun:
        if command_runner is not None:
            return command_runner(test_command, repo_dir)
        return run_command(test_command, repo_dir, timeout=timeout, env=env)

    def result(verdict: str) -> VerificationResult:
        return VerificationResult(
            verdict=verdict,
            reasons=reasons,
            baseline=baseline,
            patched=patched,
            negative=negative,
            test_files_changed=test_files_changed,
            test_integrity=(integrity.to_dict() if integrity is not None else {}),
            patch_sha256=patch_sha,
            test_command=test_command,
            runs=runs,
            negative_runs=negative_runs,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    if not patch_text.strip():
        reasons.append("patch is empty")
        return result("block")
    if not test_command.strip():
        reasons.append("test command is empty")
        return result("block")

    dirty = _git(repo_dir, "status", "--porcelain").stdout.strip()
    if dirty:
        reasons.append("repository is not clean at base commit")
        return result("inconclusive")
    started_clean = True

    integrity = analyze_patch(patch_text, allow_test_changes=allow_test_changes)
    test_files_changed = integrity.test_files_changed
    if integrity.blocked:
        reasons.extend(
            f"test integrity: {finding['rule']} ({finding['path']})"
            for finding in integrity.findings
            if finding.get("severity") == "block"
        )
        return result("block")

    if baseline_runs is not None:
        baseline.extend(baseline_runs)
        if not baseline:
            reasons.append("baseline was not provided")
            return result("inconclusive")
        if any(run.status != "failed" for run in baseline):
            reasons.append("precomputed baseline contains a non-failing run")
            return result("inconclusive")
        runs = len(baseline)
    else:
        for index in range(runs):
            baseline.append(run_tests())
            if baseline[-1].status != "failed":
                reasons.append(
                    f"baseline run {index + 1}/{runs} was {baseline[-1].status}; "
                    "failure is not deterministic"
                )
                return result("inconclusive")

    fd, patch_name = tempfile.mkstemp(prefix="greengate-", suffix=".patch")
    os.close(fd)
    patch_file = Path(patch_name)
    applied_patch = False
    try:
        patch_file.write_text(patch_text, encoding="utf-8")
        applied = _git(repo_dir, "apply", "--whitespace=nowarn", str(patch_file))
        if applied.returncode != 0:
            reasons.append(
                "patch does not apply: " + (applied.stderr.strip() or applied.stdout.strip())[:300]
            )
            return result("block")
        applied_patch = True

        test_files_changed = [path for path in _changed_files(repo_dir) if is_test_file(path)]
        if test_files_changed and not allow_test_changes:
            reasons.append("patch changes test files: " + ", ".join(test_files_changed))
            return result("block")

        for index in range(runs):
            patched.append(run_tests())
            if patched[-1].status != "passed":
                reasons.append(
                    f"patched run {index + 1}/{runs} was {patched[-1].status}; "
                    "patch does not make the test green"
                )
                return result("block")

        reverted = _git(repo_dir, "apply", "-R", "--whitespace=nowarn", str(patch_file))
        if reverted.returncode != 0:
            reasons.append("negative control could not revert the patch")
            return result("block")

        for index in range(negative_runs):
            negative.append(run_tests())
            if negative[-1].status != "failed":
                reasons.append(
                    f"negative control run {index + 1}/{negative_runs} was "
                    f"{negative[-1].status}; the test does not depend on the patch"
                )
                return result("block")

        reasons.append("baseline failed, patch passed, negative control failed")
        return result("allow")
    finally:
        patch_file.unlink(missing_ok=True)
        if applied_patch or started_clean:
            _cleanup(repo_dir)
