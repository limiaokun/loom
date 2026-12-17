#!/usr/bin/env python3
"""Fail when GitHub workflow actions are not pinned to a full commit SHA."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml

_FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")
_WORKFLOW_SUFFIXES = {".yml", ".yaml"}
_DEFAULT_DIRS = (Path(".github/workflows"), Path("deploy/workflows"))


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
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


def _iter_uses_values(node: Any):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "uses" and isinstance(value, str):
                yield value
            yield from _iter_uses_values(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_uses_values(item)


def _is_remote_action(value: str) -> bool:
    ref = value.strip()
    return bool(ref) and not ref.startswith("./") and not ref.startswith("docker://")


def is_pinned(value: str) -> bool:
    ref = value.strip()
    if not _is_remote_action(ref):
        return True
    if "@" not in ref:
        return False
    action, _, revision = ref.rpartition("@")
    return bool(action) and bool(_FULL_SHA.fullmatch(revision))


def find_unpinned_actions(
    files: list[Path],
) -> tuple[list[tuple[Path, str]], list[tuple[Path, str]]]:
    unpinned: list[tuple[Path, str]] = []
    errors: list[tuple[Path, str]] = []
    for path in files:
        try:
            document = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            errors.append((path, f"could not parse workflow: {exc}"))
            continue
        for value in _iter_uses_values(document):
            if not is_pinned(value):
                unpinned.append((path, value.strip()))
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
    for path, action in unpinned:
        print(
            f"ERROR: {_display_path(path)}: action {action} is not pinned to a "
            "40-character commit SHA",
            file=sys.stderr,
        )
    if errors or unpinned:
        return 1
    print(f"OK: {len(files)} workflow file(s) checked; all action references are pinned.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
