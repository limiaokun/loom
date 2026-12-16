from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

from greengate.agent import AgentConfig, run_agent

_FAKE = """\
import sys
from pathlib import Path
if "--version" in sys.argv:
    print("1.0.0 fake")
    raise SystemExit(0)
sys.stdin.read()
Path("hello.txt").write_text("hello from green gate\\n", encoding="utf-8")
print("created hello.txt")
"""


def _repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)


def _fake_cli(tmp_path: Path) -> Path:
    bin_dir = tmp_path.parent / (tmp_path.name + "-bin")
    bin_dir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        py = bin_dir / "fake.py"
        py.write_text(_FAKE, encoding="utf-8")
        cmd = bin_dir / "fake.cmd"
        cmd.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0fake.py" %*\r\n', encoding="utf-8")
        return cmd
    cmd = bin_dir / "fake"
    cmd.write_text(f"#!{sys.executable}\n{_FAKE}", encoding="utf-8")
    cmd.chmod(cmd.stat().st_mode | stat.S_IXUSR)
    return cmd


def test_run_agent_collects_patch(tmp_path: Path) -> None:
    _repo(tmp_path)
    config = AgentConfig(
        backend="claude-code",
        command=str(_fake_cli(tmp_path)),
        timeout_seconds=60,
        clear_proxy=True,
    )
    outcome = run_agent(config, repo_dir=tmp_path, prompt="create hello")
    assert outcome.error is None
    assert outcome.changed_files == ["hello.txt"]
    assert "hello from green gate" in outcome.patch
    assert outcome.exit_code == 0


def test_parse_tokens_used_codex_output():
    from greengate.agent import parse_tokens_used

    assert parse_tokens_used("done\n\ntokens used\n6,880\n") == 6880
    assert parse_tokens_used('{"total_tokens": 1234}') == 1234
    assert parse_tokens_used("no usage here") == 0
