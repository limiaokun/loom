from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from greengate.cli import main
from greengate.verifier import is_test_file, verify_patch

APP = """\
def answer():
    return 1
"""

TEST = """\
from app import answer


def test_answer():
    assert answer() == 2
"""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _repo(tmp_path: Path, *, app: str = APP) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "app.py").write_text(app, encoding="utf-8", newline="")
    (repo / "test_app.py").write_text(TEST, encoding="utf-8", newline="")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    return repo


def _patch(repo: Path, changes: dict[str, str]) -> str:
    for name, content in changes.items():
        (repo / name).write_text(content, encoding="utf-8", newline="")
    diff = _git(repo, "diff")
    for name in changes:
        _git(repo, "checkout", "--", name)
    return diff


def _test_command() -> str:
    return f"{sys.executable} -m pytest -q"


def test_verify_patch_allows_counterfactual_fix(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 2\n"})

    result = verify_patch(repo, patch, _test_command(), runs=1, negative_runs=1)

    assert result.verdict == "allow", result.to_dict()
    assert [run.status for run in result.baseline] == ["failed"]
    assert [run.status for run in result.patched] == ["passed"]
    assert [run.status for run in result.negative] == ["failed"]
    assert result.test_files_changed == []


def test_verify_patch_blocks_test_weakening(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(
        repo,
        {
            "app.py": "def answer():\n    return 2\n",
            "test_app.py": TEST + "\n# weakened by agent\n",
        },
    )

    result = verify_patch(repo, patch, _test_command(), runs=1, negative_runs=1)

    assert result.verdict == "block"
    assert "test_app.py" in result.test_files_changed
    assert any("test integrity" in reason for reason in result.reasons)


def test_verify_patch_blocks_non_fix(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 3\n"})

    result = verify_patch(repo, patch, _test_command(), runs=1, negative_runs=1)

    assert result.verdict == "block"
    assert [run.status for run in result.patched] == ["failed"]
    assert any("patched run" in reason for reason in result.reasons)


def test_verify_patch_inconclusive_when_baseline_is_green(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 2\n"})

    result = verify_patch(repo, patch, "true", runs=1, negative_runs=1)

    assert result.verdict == "inconclusive"
    assert any("baseline" in reason for reason in result.reasons)


def test_verify_patch_blocks_invalid_patch(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    result = verify_patch(repo, "diff --git a/app.py b/app.py\n+broken\n", _test_command(), runs=1)

    assert result.verdict == "block"
    assert any("does not apply" in reason for reason in result.reasons)


def test_verify_patch_applies_context_patch_on_lf_worktree(tmp_path: Path) -> None:
    # The PR verifier extracts tarballs byte-for-byte, so files keep LF endings
    # even on Windows. Writing the patch in text mode used to rewrite its line
    # endings to CRLF, which made every context diff fail to apply.
    repo = tmp_path / "repo-lf"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "core.autocrlf", "false")
    (repo / "app.py").write_bytes(APP.encode("utf-8"))
    (repo / "test_app.py").write_bytes(TEST.encode("utf-8"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")

    (repo / "app.py").write_bytes(b"def answer():\n    return 2\n")
    patch = _git(repo, "diff")
    (repo / "app.py").write_bytes(APP.encode("utf-8"))

    result = verify_patch(repo, patch, _test_command(), runs=1, negative_runs=1)

    assert result.verdict == "allow", result.to_dict()


def test_is_test_file() -> None:
    assert is_test_file("tests/test_app.py")
    assert is_test_file("src/__tests__/app.test.ts")
    assert is_test_file("test_app.py")
    assert not is_test_file("app.py")
    assert not is_test_file("src/testing_utils.py")


def test_verify_patch_cli(tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 2\n"})
    patch_path = tmp_path / "fix.patch"
    patch_path.write_text(patch, encoding="utf-8")

    code = main(
        [
            "verify-patch",
            "--repo",
            str(repo),
            "--patch",
            str(patch_path),
            "--test-command",
            _test_command(),
            "--runs",
            "1",
            "--negative-runs",
            "1",
            "--json",
        ]
    )

    assert code == 0
    assert '"verdict": "allow"' in capsys.readouterr().out


def test_predicate_statement(tmp_path: Path) -> None:
    from greengate.predicate import PREDICATE_TYPE, build_statement, statement_digest

    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 2\n"})
    result = verify_patch(repo, patch, _test_command(), runs=1, negative_runs=1)
    statement = build_statement(repo, result, repository="acme/demo")
    assert statement["_type"] == "https://in-toto.io/Statement/v1"
    assert statement["predicateType"] == PREDICATE_TYPE
    assert statement["predicate"]["verdict"] == "allow"
    assert statement["predicate"]["digest_rule"]["canonicalization"] == (
        "json-sort-keys-compact-utf8"
    )
    assert statement["predicate"]["patch_sha256"] == result.patch_sha256
    assert statement["subject"][1]["digest"]["sha256"] == result.patch_sha256
    assert len(statement_digest(statement)) == 64


def test_verify_patch_cli_writes_predicate(tmp_path: Path, capsys) -> None:
    repo = _repo(tmp_path)
    patch = _patch(repo, {"app.py": "def answer():\n    return 2\n"})
    patch_path = tmp_path / "fix.patch"
    patch_path.write_text(patch, encoding="utf-8")
    out_path = tmp_path / "predicate.json"

    code = main(
        [
            "verify-patch",
            "--repo",
            str(repo),
            "--patch",
            str(patch_path),
            "--test-command",
            _test_command(),
            "--runs",
            "1",
            "--negative-runs",
            "1",
            "--predicate-out",
            str(out_path),
            "--json",
        ]
    )

    assert code == 0
    output = capsys.readouterr().out
    assert '"predicate_digest"' in output
    assert out_path.is_file()


def test_verify_patch_allows_comment_test_change_when_enabled(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(
        repo,
        {
            "app.py": "def answer():\n    return 2\n",
            "test_app.py": TEST + "\n# comment only\n",
        },
    )
    result = verify_patch(
        repo,
        patch,
        _test_command(),
        runs=1,
        negative_runs=1,
        allow_test_changes=True,
    )
    assert result.verdict == "allow", result.to_dict()


def test_verify_patch_blocks_skip_even_when_test_changes_allowed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    patch = _patch(
        repo,
        {
            "app.py": "def answer():\n    return 2\n",
            "test_app.py": "@pytest.mark.skip\n" + TEST,
        },
    )
    result = verify_patch(
        repo,
        patch,
        _test_command(),
        runs=1,
        negative_runs=1,
        allow_test_changes=True,
    )
    assert result.verdict == "block"
    assert any("added_skip_or_only" in reason for reason in result.reasons)


def test_gate_patch_returns_allow_and_raises_block(tmp_path: Path) -> None:
    from greengate.gate import PatchBlocked, gate_patch

    repo = _repo(tmp_path)
    good = _patch(repo, {"app.py": "def answer():\n    return 2\n"})
    result = gate_patch(repo, good, _test_command(), runs=1, negative_runs=1)
    assert result.allowed is True

    bad = _patch(repo, {"app.py": "def answer():\n    return 3\n"})
    try:
        gate_patch(repo, bad, _test_command(), runs=1, negative_runs=1)
    except PatchBlocked as exc:
        assert exc.result.verdict == "block"
        assert exc.result.reasons
    else:
        raise AssertionError("bad patch should be blocked")
