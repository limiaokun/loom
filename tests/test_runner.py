from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from greengate.agent import AgentOutcome
from greengate.runner import Runner, RunSettings
from greengate.store import RunStore
from greengate.webhook import parse_workflow_run


@dataclass
class FakeGitHub:
    clone_url_path: Path
    pr_calls: list = None
    check_calls: list = None

    def __post_init__(self):
        self.pr_calls = []
        self.check_calls = []

    @property
    def clone_url(self) -> str:
        return str(self.clone_url_path)

    def get_workflow_jobs(self, run_id):
        return [{"id": 1, "name": "tests", "conclusion": "failure", "logs_url": ""}]

    def download_job_logs(self, job):
        return "FAILED tests/test_x.py::test_x - AssertionError: expected 1 got 2"

    def get_repo(self):
        return {"default_branch": "main"}

    def create_draft_pull_request(self, **kwargs):
        self.pr_calls.append(kwargs)
        return {"html_url": "https://example.test/pr/1"}

    def create_check_run(self, **kwargs):
        self.check_calls.append(kwargs)
        return {"id": 1}


def _git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _remote(tmp_path: Path) -> Path:
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(["init"], seed)
    _git(["config", "user.name", "t"], seed)
    _git(["config", "user.email", "t@example.com"], seed)
    (seed / "README.md").write_text("demo\n", encoding="utf-8")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "init"], seed)
    bare = tmp_path / "remote.git"
    _git(["init", "--bare", str(bare)], tmp_path)
    _git(["remote", "add", "origin", str(bare)], seed)
    _git(["push", "origin", "HEAD:main"], seed)
    return bare


def _agent(config, *, repo_dir: Path, prompt: str) -> AgentOutcome:
    (repo_dir / "hello.txt").write_text("hello\n", encoding="utf-8")
    return AgentOutcome(
        backend="codex",
        model="test-model",
        command_display=["codex"],
        exit_code=0,
        timed_out=False,
        output="done",
        patch=(
            "diff --git a/hello.txt b/hello.txt\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/hello.txt\n"
            "@@ -0,0 +1 @@\n"
            "+hello\n"
        ),
        changed_files=["hello.txt"],
        duration_ms=100,
    )


def test_runner_opens_draft_pr_and_check(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    failure = parse_workflow_run(
        {
            "action": "completed",
            "repository": {"full_name": "acme/demo"},
            "workflow_run": {
                "id": 7,
                "name": "CI",
                "conclusion": "failure",
                "head_branch": "main",
                "head_sha": "abc123",
                "event": "push",
            },
        }
    )
    assert failure is not None
    record = store.create_run(failure)
    fake = FakeGitHub(clone_url_path=remote)
    test_cmd = (
        f"{sys.executable} -c \"from pathlib import Path; assert Path('hello.txt').exists()\""
    )
    runner = Runner(
        store,
        RunSettings(
            agent_backend="codex",
            test_command=test_cmd,
            dry_run=False,
            sandbox_policy="local",
            verification_enabled=False,
        ),
        github_factory=lambda repository: fake,
        agent_runner=_agent,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened", updated
    assert updated.evidence["draft_pr_url"] == "https://example.test/pr/1"
    assert fake.pr_calls[0]["head"].startswith("greengate/ci-")
    assert fake.check_calls[0]["conclusion"] == "neutral"
    assert len(fake.check_calls[0]["head_sha"]) == 40
    assert fake.check_calls[0]["head_sha"] != "abc123"
