"""Heuristic CI failure classification.

The first version intentionally favors explainable rules over a model call:
misclassifying an infra failure as a code bug wastes an Agent run and can
produce a dangerous patch.
"""

from __future__ import annotations

import hashlib
import re

from greengate.models import FailureAssessment, FailureClass

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_TIMESTAMP_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
_HEX_RE = re.compile(r"\b[0-9a-f]{7,40}\b", re.IGNORECASE)

_PATTERNS: dict[FailureClass, tuple[str, ...]] = {
    FailureClass.AUTH: (
        "authentication failed",
        "not logged in",
        "invalid api key",
        "401 unauthorized",
        "403 forbidden",
        "permission denied",
        "resource not accessible by integration",
        "token expired",
        "bad credentials",
        "invalid credentials",
        "could not read username",
        "could not read password",
    ),
    FailureClass.INFRA: (
        "no space left on device",
        "out of memory",
        "oomkilled",
        "cannot connect to the docker daemon",
        "docker daemon",
        "network is unreachable",
        "temporary failure in name resolution",
        "connection refused",
        "service unavailable",
        "503 service unavailable",
        "lost communication with the server",
        "the runner has received a shutdown signal",
        "killed",
    ),
    FailureClass.FLAKY: (
        "flaky",
        "intermittent",
        "timed out",
        "timeout",
        "connection reset",
        "econnreset",
        "socket hang up",
        "temporarily unavailable",
        "try again",
    ),
    FailureClass.DEPENDENCY: (
        "could not resolve",
        "no matching distribution",
        "npm err! 404",
        "lockfile",
        "dependency resolution",
        "package not found",
        "go: module",
        "cargo",
        "pip install",
        "unable to resolve dependency",
    ),
    FailureClass.LINT: (
        "ruff",
        "mypy",
        "eslint",
        "tsc",
        "type error",
        "lint",
        "prettier",
    ),
    FailureClass.TEST: (
        "failed tests",
        "test failed",
        "tests failed",
        "assertionerror",
        "assertion failed",
        "failed tests/",
        "pytest",
        "snapshot",
        "traceback (most recent call last)",
        "filenotfounderror",
        "assert ",
    ),
    FailureClass.BUILD: (
        "compilation failed",
        "build failed",
        "syntaxerror",
        "compile error",
        "error ts",
        "error cs",
        "linker command failed",
        "undefined reference",
        "cannot find module",
    ),
}

_AUTO_FIXABLE = {
    FailureClass.TEST,
    FailureClass.BUILD,
    FailureClass.LINT,
    FailureClass.DEPENDENCY,
}
_RERUN_FIRST = {FailureClass.FLAKY, FailureClass.INFRA}


def normalize_log(text: str) -> str:
    cleaned = _ANSI_RE.sub("", text or "")
    cleaned = _TIMESTAMP_RE.sub("<ts>", cleaned)
    cleaned = _HEX_RE.sub("<hex>", cleaned)
    return cleaned


def failure_signature(log_text: str) -> str:
    normalized = normalize_log(log_text)
    # Keep enough context to be stable without hashing an entire giant log.
    payload = "\n".join(normalized.splitlines()[-400:])
    return hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()


def classify_failure(
    log_text: str,
    *,
    conclusion: str = "failure",
    job_name: str | None = None,
) -> FailureAssessment:
    haystack = normalize_log(log_text).lower()
    job = (job_name or "").lower()
    if job:
        haystack = f"{job}\n{haystack}"

    if conclusion == "timed_out":
        return FailureAssessment(
            failure_class=FailureClass.FLAKY,
            confidence=0.6,
            reasons=["workflow conclusion is timed_out"],
            auto_fixable=False,
            rerun_first=True,
            summary="Workflow timed out; rerun before spending an Agent run.",
        )

    for failure_class in (
        FailureClass.AUTH,
        FailureClass.INFRA,
        FailureClass.FLAKY,
        FailureClass.DEPENDENCY,
        FailureClass.LINT,
        FailureClass.TEST,
        FailureClass.BUILD,
    ):
        matches = [pattern for pattern in _PATTERNS[failure_class] if pattern in haystack]
        if not matches:
            continue
        return FailureAssessment(
            failure_class=failure_class,
            confidence=min(0.95, 0.55 + 0.1 * len(matches)),
            reasons=[f"matched: {match}" for match in matches[:4]],
            auto_fixable=failure_class in _AUTO_FIXABLE,
            rerun_first=failure_class in _RERUN_FIRST,
            summary=_summary(failure_class),
        )

    return FailureAssessment(
        failure_class=FailureClass.UNKNOWN,
        confidence=0.2,
        reasons=["no known failure pattern"],
        auto_fixable=False,
        rerun_first=False,
        summary="Could not classify this failure; inspect the log before running an Agent.",
    )


def _summary(failure_class: FailureClass) -> str:
    return {
        FailureClass.AUTH: "Credential/permission failure; fix access before retrying.",
        FailureClass.INFRA: "Runner or infrastructure failure; retry or fix the environment.",
        FailureClass.FLAKY: "Likely flaky or transient; rerun before changing code.",
        FailureClass.DEPENDENCY: (
            "Dependency resolution failure; a focused dependency patch may help."
        ),
        FailureClass.LINT: "Lint/type failure; usually safe to repair.",
        FailureClass.TEST: "Test failure; reproduce and patch the code or test.",
        FailureClass.BUILD: "Build/compile failure; reproduce and patch the code.",
        FailureClass.UNKNOWN: "Unknown failure; inspect before running an Agent.",
    }[failure_class]
