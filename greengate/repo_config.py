"""Read per-repository GreenGate configuration from ``.greengate.yml``."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_FILE = ".greengate.yml"
_VALID_SANDBOX = {"required", "preferred", "local"}


@dataclass(frozen=True)
class RepoConfig:
    test_command: str | None = None
    sandbox_policy: str | None = None
    max_tokens: int | None = None
    forbidden_paths: tuple[str, ...] = ()
    review_paths: tuple[str, ...] = ()
    skip: bool = False
    skip_reason: str = ""
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return bool(self.metadata)


def _string_list(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name} must be a list of strings")
    return tuple(item.strip() for item in value if item.strip())


def parse_repo_config(text: str) -> RepoConfig:
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return RepoConfig(error=f"invalid YAML: {exc}")
    if not isinstance(data, dict):
        return RepoConfig(error="configuration must be a mapping")
    try:
        test_command = data.get("test_command")
        if test_command is not None and not isinstance(test_command, str):
            raise ValueError("test_command must be a string")
        sandbox = data.get("sandbox_policy", data.get("sandbox"))
        if sandbox is not None:
            sandbox = str(sandbox).strip().lower()
            if sandbox not in _VALID_SANDBOX:
                raise ValueError(f"sandbox must be one of {sorted(_VALID_SANDBOX)}")
        max_tokens = data.get("max_tokens")
        if max_tokens is not None and (
            isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 0
        ):
            raise ValueError("max_tokens must be a non-negative integer")
        skip = data.get("skip", False)
        if not isinstance(skip, bool):
            raise ValueError("skip must be a boolean")
        paths = data.get("paths") or {}
        if not isinstance(paths, dict):
            raise ValueError("paths must be a mapping")
        return RepoConfig(
            test_command=test_command.strip() if isinstance(test_command, str) else None,
            sandbox_policy=sandbox,
            max_tokens=max_tokens,
            forbidden_paths=_string_list(paths.get("forbidden"), "paths.forbidden"),
            review_paths=_string_list(paths.get("review"), "paths.review"),
            skip=skip,
            skip_reason=str(data.get("skip_reason") or ""),
            metadata={"source": CONFIG_FILE},
        )
    except ValueError as exc:
        return RepoConfig(error=str(exc), metadata={"source": CONFIG_FILE})


def load_repo_config(repo_dir: Path) -> RepoConfig:
    path = repo_dir / CONFIG_FILE
    if not path.is_file():
        return RepoConfig()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return RepoConfig(error=f"cannot read {CONFIG_FILE}: {exc}")
    return parse_repo_config(text)
