"""Detect test weakening in an Agent patch.

Default policy is strict: any test file change blocks. When a repository opts
into ``allow_test_changes``, this module still blocks the cheap cheats:
deleted tests, added skip/only markers, net assertion loss, constant-true
assertions and snapshots changed without a source change.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from dataclasses import dataclass, field
from typing import Any

_TEST_DIRS = {
    "tests",
    "test",
    "__tests__",
    "__snapshots__",
    "spec",
    "specs",
}
_TEST_SUFFIXES = (
    ".test.py",
    ".spec.py",
    ".test.ts",
    ".spec.ts",
    ".test.js",
    ".spec.js",
    "_test.go",
    "_spec.rb",
)
_SNAPSHOT_SUFFIXES = (".snap", ".snapshot")
_SKIP_RE = re.compile(
    r"(?i)(@pytest\.mark\.(skip|skipif|xfail)|@unittest\.skip|"
    r"pytest\.skip\(|t\.Skip\(|\.skip\(|\.only\(|@Disabled|"
    r"\bdescribe\.skip\b|\bit\.skip\b|\btest\.skip\b)"
)
_TEST_DEF_RE = re.compile(r"(?m)^\s*(?:async\s+)?(?:def\s+test_\w+|(?:it|test|describe)\s*\()")
_ASSERT_RE = re.compile(r"(?i)(^|\s)(assert\b|self\.assert\w+\(|expect\(|assertThat\(|\.should\b)")
_CONSTANT_TRUE_RE = re.compile(
    r"(?i)(assert\s+True\b|assert\s+1\s*==\s*1|assertTrue\(\s*True\s*\)|"
    r"assertEqual\(\s*1\s*,\s*1\s*\)|expect\(\s*true\s*\)|expect\(true\))"
)


@dataclass(frozen=True)
class TestIntegrityReport:
    blocked: bool
    findings: list[dict[str, Any]] = field(default_factory=list)
    test_files_changed: list[str] = field(default_factory=list)
    assertions_added: int = 0
    assertions_removed: int = 0
    snapshots_changed: bool = False
    diff_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocked": self.blocked,
            "findings": self.findings,
            "test_files_changed": self.test_files_changed,
            "assertions_added": self.assertions_added,
            "assertions_removed": self.assertions_removed,
            "snapshots_changed": self.snapshots_changed,
            "diff_digest": self.diff_digest,
        }


def is_test_file(path: str) -> bool:
    normalized = path.replace("\\", "/").lstrip("./")
    parts = normalized.split("/")
    name = parts[-1]
    if any(
        part in {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"} for part in parts
    ):
        return False
    if name.endswith((".pyc", ".pyo", ".class", ".log")):
        return False
    return (
        any(part in _TEST_DIRS for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(_TEST_SUFFIXES)
        or name.endswith("_test.py")
        or name.endswith(_SNAPSHOT_SUFFIXES)
    )


def _is_snapshot(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return "__snapshots__" in normalized or normalized.endswith(_SNAPSHOT_SUFFIXES)


def _finding(
    rule: str,
    path: str,
    line: int | None,
    evidence: str,
    *,
    severity: str = "block",
) -> dict[str, Any]:
    return {
        "rule": rule,
        "path": path,
        "line": line,
        "evidence": evidence[:200],
        "severity": severity,
    }


def _parse_files(patch_text: str) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] | None = None
    old_line = 0
    new_line = 0
    for raw in patch_text.splitlines():
        if raw.startswith("diff --git "):
            rest = raw[len("diff --git ") :]
            if rest.startswith('"'):
                parts = shlex.split(rest)
                path = parts[1][2:] if len(parts) > 1 and parts[1].startswith("b/") else ""
            else:
                marker = rest.rfind(" b/")
                path = rest[marker + 3 :] if marker != -1 else rest.rsplit(" ", 1)[-1][2:]
            if path:
                current = {"path": path, "added": [], "removed": [], "deleted": False}
                files[path] = current
            continue
        if current is None:
            continue
        if raw.startswith("deleted file mode"):
            current["deleted"] = True
            continue
        if raw.startswith("@@"):
            match = re.search(r"-(\d+)(?:,\d+)? \+(\d+)", raw)
            if match:
                old_line = int(match.group(1))
                new_line = int(match.group(2))
            continue
        if raw.startswith("+++") or raw.startswith("---"):
            continue
        if raw.startswith("+"):
            current["added"].append((new_line, raw[1:]))
            new_line += 1
        elif raw.startswith("-"):
            current["removed"].append((old_line, raw[1:]))
            old_line += 1
    return files


def analyze_patch(patch_text: str, *, allow_test_changes: bool = False) -> TestIntegrityReport:
    digest = hashlib.sha256(patch_text.encode("utf-8", errors="replace")).hexdigest()
    files = _parse_files(patch_text)
    test_files = [path for path in files if is_test_file(path)]
    source_changed = any(not is_test_file(path) for path in files)
    findings: list[dict[str, Any]] = []
    assertions_added = 0
    assertions_removed = 0
    snapshots_changed = False

    if test_files and not allow_test_changes:
        findings.append(
            _finding(
                "test_files_changed",
                test_files[0],
                None,
                "patch changes test files; set allow_test_changes to permit review",
            )
        )

    for path, data in files.items():
        if not is_test_file(path):
            continue
        added = data["added"]
        removed = data["removed"]
        if data["deleted"]:
            findings.append(_finding("deleted_test_file", path, None, "test file deleted"))
        removed_defs = sum(1 for _, line in removed if _TEST_DEF_RE.search(line))
        added_defs = sum(1 for _, line in added if _TEST_DEF_RE.search(line))
        if removed_defs > added_defs:
            findings.append(
                _finding(
                    "removed_test_definitions",
                    path,
                    removed[0][0] if removed else None,
                    f"{removed_defs} test definitions removed, {added_defs} added",
                )
            )
        for line_no, line in added:
            if _SKIP_RE.search(line):
                findings.append(_finding("added_skip_or_only", path, line_no, line.strip()))
            if _CONSTANT_TRUE_RE.search(line):
                findings.append(_finding("constant_true_assertion", path, line_no, line.strip()))
        added_asserts = sum(1 for _, line in added if _ASSERT_RE.search(line))
        removed_asserts = sum(1 for _, line in removed if _ASSERT_RE.search(line))
        assertions_added += added_asserts
        assertions_removed += removed_asserts
        if removed_asserts > added_asserts:
            findings.append(
                _finding(
                    "assertion_loss",
                    path,
                    removed[0][0] if removed else None,
                    f"{removed_asserts} assertions removed, {added_asserts} added",
                )
            )
        if _is_snapshot(path):
            snapshots_changed = True
        for line_no, line in added:
            if "toMatchSnapshot" in line or "toMatchInlineSnapshot" in line:
                snapshots_changed = True
                findings.append(
                    _finding(
                        "snapshot_update",
                        path,
                        line_no,
                        line.strip(),
                        severity="report",
                    )
                )
    if snapshots_changed and not source_changed:
        findings.append(
            _finding(
                "snapshot_without_source_change",
                next((path for path in files if _is_snapshot(path)), test_files[0]),
                None,
                "snapshot changed but no source file changed",
            )
        )

    blocked = any(item["severity"] == "block" for item in findings)
    return TestIntegrityReport(
        blocked=blocked,
        findings=findings,
        test_files_changed=test_files,
        assertions_added=assertions_added,
        assertions_removed=assertions_removed,
        snapshots_changed=snapshots_changed,
        diff_digest=digest,
    )
