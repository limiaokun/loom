"""Path policy for AI-generated patches.

Forbidden paths are never allowed through a formal delivery. Review paths are
allowed into a Draft PR but carry an action-required check so a human must
approve before merge.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

Verdict = Literal["allow", "review", "deny"]

_FORBIDDEN_PREFIXES = (
    ".git/",
    ".github/workflows/",
    "secrets/",
)
_FORBIDDEN_NAMES = {".env"}
_REVIEW_BASENAMES = {
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "uv.lock",
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "go.mod",
    "go.sum",
    "Cargo.lock",
}
_REVIEW_SEGMENTS = {"/auth/", "/security/", "/secrets/", "/.github/"}
_REVIEW_PREFIXES = ("auth/", "security/")


@dataclass(frozen=True)
class PolicyResult:
    verdict: Verdict
    reasons: list[str]
    matched_paths: list[str]

    @property
    def allowed(self) -> bool:
        return self.verdict != "deny"


def _matches(path: str, pattern: str) -> bool:
    normalized = pattern.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/").rstrip("/")
    if not normalized:
        return False
    return fnmatchcase(path, normalized) or path.startswith(normalized + "/")


def evaluate_paths(
    paths: list[str],
    *,
    forbidden_paths: tuple[str, ...] = (),
    review_paths: tuple[str, ...] = (),
) -> PolicyResult:
    matched: list[str] = []
    reasons: list[str] = []
    verdict: Verdict = "allow"
    for raw in paths:
        path = raw.replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        path = path.lstrip("/")
        name = path.rsplit("/", 1)[-1]
        forbidden = (
            name in _FORBIDDEN_NAMES
            or name.startswith(".env.")
            or "/secrets/" in f"/{path}/"
            or any(path.startswith(prefix) for prefix in _FORBIDDEN_PREFIXES)
            or any(_matches(path, pattern) for pattern in forbidden_paths)
        )
        if forbidden:
            matched.append(path)
            reasons.append(f"forbidden path: {path}")
            verdict = "deny"
            continue
        review = (
            name in _REVIEW_BASENAMES
            or any(f"/{segment.strip('/')}/" in f"/{path}" for segment in _REVIEW_SEGMENTS)
            or any(path.startswith(prefix) for prefix in _REVIEW_PREFIXES)
            or any(_matches(path, pattern) for pattern in review_paths)
        )
        if review:
            matched.append(path)
            reasons.append(f"high-risk path: {path}")
            if verdict == "allow":
                verdict = "review"
    return PolicyResult(verdict=verdict, reasons=reasons, matched_paths=matched)
