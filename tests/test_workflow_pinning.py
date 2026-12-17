from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_workflows_pinned.py"
SHA = "0123456789abcdef0123456789abcdef01234567"


def _write_workflow(root: Path, name: str, content: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")
    return path


def _run(*paths: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, paths)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_pinned_actions_and_non_git_uses_pass(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        ".github/workflows/ci.yml",
        f"""\
        name: CI
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              # - uses: actions/checkout@v4
              - uses: actions/checkout@{SHA} # pinned
              - uses: ./local-action
              - uses: docker://alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
              - run: |
                  echo "uses: actions/checkout@v4"
          reusable:
            uses: org/repo/.github/workflows/verify.yml@{SHA}
        """,
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "1 workflow file(s) checked" in result.stdout
    assert workflow.exists()


@pytest.mark.parametrize(
    "ref",
    ["v4", "main", "abc1234", "a" * 39, "a" * 41, "g" * 40],
)
def test_unpinned_action_refs_fail_and_name_file_and_action(tmp_path: Path, ref: str) -> None:
    workflow = _write_workflow(
        tmp_path,
        "deploy/workflows/verify.yml",
        f"""\
        name: Verify
        on: [push]
        jobs:
          verify:
            runs-on: ubuntu-latest
            steps:
              - uses: actions/checkout@{ref}
        """,
    )

    result = _run(workflow)

    assert result.returncode != 0
    assert str(workflow.name) in result.stderr
    assert f"actions/checkout@{ref}" in result.stderr


def test_comment_only_uses_is_not_reported(tmp_path: Path) -> None:
    _write_workflow(
        tmp_path,
        "workflow.yml",
        """\
        name: Comment only
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              # - uses: actions/checkout@v4
              - run: echo ok
        """,
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr


def test_real_unpinned_uses_after_comment_is_reported(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        "workflow.yml",
        """\
        name: Mixed
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              # - uses: actions/checkout@v4
              - uses: actions/setup-python@main
        """,
    )

    result = _run(workflow)

    assert result.returncode != 0
    assert "workflow.yml" in result.stderr
    assert "actions/setup-python@main" in result.stderr
    assert "actions/checkout@v4" not in result.stderr


def test_multiple_unpinned_actions_are_all_reported(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        "workflow.yml",
        """\
        name: Multiple
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: actions/checkout@v4
              - uses: actions/upload-artifact@abc1234
        """,
    )

    result = _run(workflow)

    assert result.returncode != 0
    assert "actions/checkout@v4" in result.stderr
    assert "actions/upload-artifact@abc1234" in result.stderr


def test_malformed_yaml_fails_closed(tmp_path: Path) -> None:
    workflow = _write_workflow(tmp_path, "broken.yml", "name: [\n")

    result = _run(workflow)

    assert result.returncode != 0
    assert "broken.yml" in result.stderr
    assert "could not parse workflow" in result.stderr


def test_duplicate_uses_keys_fail_closed(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        "duplicate.yml",
        f"""\
        name: Duplicate
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: actions/checkout@v4
                uses: actions/checkout@{SHA}
        """,
    )

    result = _run(workflow)

    assert result.returncode != 0
    assert "duplicate.yml" in result.stderr
    assert "duplicate key" in result.stderr


def test_outputs_and_with_uses_are_not_actions(tmp_path: Path) -> None:
    _write_workflow(
        tmp_path,
        "workflow.yml",
        """\
        name: Data keys
        on: [push]
        jobs:
          build:
            runs-on: ubuntu-latest
            outputs:
              uses: ${{ steps.x.outputs.y }}
            steps:
              - run: echo ok
                with:
                  uses: not-an-action
        """,
    )
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", ["", "null", "123"])
def test_empty_or_non_string_uses_fails_closed(tmp_path: Path, value: str) -> None:
    content = f"""\
    name: Bad
    on: [push]
    jobs:
      test:
        runs-on: ubuntu-latest
        steps:
          - uses: {value}
    """
    workflow = _write_workflow(tmp_path, "workflow.yml", content)
    result = _run(workflow)
    assert result.returncode != 0
    assert "workflow.yml" in result.stderr


def test_unpinned_reusable_workflow_fails(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        "workflow.yml",
        """\
        name: Reusable
        on: [push]
        jobs:
          verify:
            uses: org/repo/.github/workflows/verify.yml@main
        """,
    )
    result = _run(workflow)
    assert result.returncode != 0
    assert "org/repo/.github/workflows/verify.yml@main" in result.stderr


def test_docker_digest_is_allowed_but_tag_is_not(tmp_path: Path) -> None:
    allowed = _write_workflow(
        tmp_path,
        "digest.yml",
        """\
        name: Digest
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: docker://alpine@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
        """,
    )
    assert _run(allowed).returncode == 0
    tag = _write_workflow(
        tmp_path,
        "tag.yml",
        """\
        name: Tag
        on: [push]
        jobs:
          test:
            runs-on: ubuntu-latest
            steps:
              - uses: docker://alpine:3.19
        """,
    )
    assert _run(tag).returncode != 0


def test_yaml_merge_keys_are_supported(tmp_path: Path) -> None:
    workflow = _write_workflow(
        tmp_path,
        "merge.yml",
        f"""\
        name: Merge
        on: [push]
        x-base: &base
          runs-on: ubuntu-latest
          steps:
            - uses: actions/checkout@{SHA}
        jobs:
          test:
            <<: *base
        """,
    )
    result = _run(workflow)
    assert result.returncode == 0, result.stderr


def test_default_scan_of_repository_is_pinned() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=SCRIPT.parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
