#!/usr/bin/env python3
"""Fail when GitHub workflow actions are not pinned to immutable references."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

_FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")
_DOCKER_DIGEST = re.compile(r"docker://[^@]+@sha256:[0-9a-fA-F]{64}")
_WORKFLOW_SUFFIXES = {".yml", ".yaml"}
_DEFAULT_DIRS = (Path(".github/workflows"), Path("deploy/workflows"))
_LINE_KEY = "__greengate_line__"


class _WorkflowLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: _WorkflowLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    explicit_keys: list[Any] = []
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            continue
        explicit_keys.append(loader.construct_object(key_node, deep=deep))
    if len(set(map(str, explicit_keys))) != len(explicit_keys):
        raise yaml.constructor.ConstructorError(
            "while constructing a mapping",
            node.start_mark,
            "found duplicate key",
            node.start_mark,
        )
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    mapping[_LINE_KEY] = node.start_mark.line + 1
    return mapping


_WorkflowLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def _iter_workflow_files(paths: list[Path]) -> list[Path]:
    files: set[Path] = set()
    for path in paths:
        if path.is_file():
            if path.suffix.lower() in _WORKFLOW_SUFFIXES:
                files.add(path)
            continue
        if path.is_dir():
            files.update(
                candidate
                for candidate in path.rglob("*")
                if candidate.is_file() and candidate.suffix.lower() in _WORKFLOW_SUFFIXES
            )
            continue
        raise FileNotFoundError(f"path does not exist: {path}")
    return sorted(files, key=lambda item: str(item))


def _iter_uses_values(document: Any):
    """Yield (line, uses value) only from valid workflow action positions."""
    if not isinstance(document, dict):
        return
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        return
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        if "uses" in job:
            yield int(job.get(_LINE_KEY) or 0), job["uses"]
        steps = job.get("steps")
        if not isinstance(steps, list):
            continue
        for step in steps:
            if isinstance(step, dict) and "uses" in step:
                yield int(step.get(_LINE_KEY) or 0), step["uses"]


def _validation_error(value: Any) -> str | None:
    if not isinstance(value, str):
        return "uses value must be a string"
    ref = value.strip()
    if not ref:
        return "uses value is empty"
    if ref.startswith("./"):
        return None
    if ref.startswith("docker://"):
        if _DOCKER_DIGEST.fullmatch(ref):
            return None
        return "docker action must use @sha256:<64-hex digest>"
    if "@" not in ref:
        return "uses value has no ref"
    action, _, revision = ref.rpartition("@")
    if not action:
        return "uses value has no action"
    if not _FULL_SHA.fullmatch(revision):
        return "action is not pinned to a 40-character commit SHA"
    return None


def find_unpinned_actions(
    files: list[Path],
) -> tuple[list[tuple[Path, int, str, str]], list[tuple[Path, str]]]:
    unpinned: list[tuple[Path, int, str, str]] = []
    errors: list[tuple[Path, str]] = []
    for path in files:
        try:
            document = yaml.load(path.read_text(encoding="utf-8"), Loader=_WorkflowLoader)
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            errors.append((path, f"could not parse workflow: {exc}"))
            continue
        for line, value in _iter_uses_values(document):
            reason = _validation_error(value)
            if reason:
                unpinned.append((path, line, str(value).strip(), reason))
    return unpinned, errors


def _display_path(path: Path) -> Path:
    try:
        return path.relative_to(Path.cwd())
    except ValueError:
        return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, help="workflow files or directories")
    args = parser.parse_args(argv)
    if args.paths:
        targets = args.paths
    else:
        repo_root = Path(__file__).resolve().parents[1]
        targets = [repo_root / path for path in _DEFAULT_DIRS]
    try:
        files = _iter_workflow_files(targets)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    unpinned, errors = find_unpinned_actions(files)
    for path, message in errors:
        print(f"ERROR: {_display_path(path)}: {message}", file=sys.stderr)
    for path, line, action, reason in unpinned:
        location = f"{_display_path(path)}:{line}" if line else str(_display_path(path))
        print(f"ERROR: {location}: action {action!r}: {reason}", file=sys.stderr)
    if errors or unpinned:
        return 1
    print(f"OK: {len(files)} workflow file(s) checked; all action references are pinned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
