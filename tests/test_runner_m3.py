from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from greengate.agent import AgentOutcome
from greengate.runner import Runner, RunSettings
from greengate.store import RunStore
from greengate.webhook import parse_workflow_run


@dataclass
class FakeGitHub:
    clone_url_path: Path
    logs: str = "FAILED tests/test_x.py::test_x - AssertionError"
    reruns: int = 0
    pr_calls: list = field(default_factory=list)
    check_calls: list = field(default_factory=list)
    existing_pr: dict | None = None

    @property
    def clone_url(self) -> str:
        return str(self.clone_url_path)

    def get_workflow_jobs(self, run_id):
        return [{"id": 1, "name": "tests", "conclusion": "failure", "logs_url": ""}]

    def download_job_logs(self, job):
        return self.logs

    def rerun_failed_jobs(self, workflow_run_id):
        self.reruns += 1

    def get_repo(self):
        return {"default_branch": "main"}

    def find_open_pull_request(self, **kwargs):
        return self.existing_pr

    def create_draft_pull_request(self, **kwargs):
        self.pr_calls.append(kwargs)
        return {"html_url": "https://example.test/pr/1"}

    def create_check_run(self, **kwargs):
        self.check_calls.append(kwargs)
        return {"id": 1}


def _git(args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _remote_with_files(tmp_path: Path, files: dict[str, str]) -> Path:
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(["init"], seed)
    _git(["config", "user.name", "t"], seed)
    _git(["config", "user.email", "t@example.com"], seed)
    (seed / "README.md").write_text("demo\n", encoding="utf-8")
    for name, content in files.items():
        target = seed / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "init"], seed)
    bare = tmp_path / "remote.git"
    _git(["init", "--bare", str(bare)], tmp_path)
    _git(["remote", "add", "origin", str(bare)], seed)
    _git(["push", "origin", "HEAD:main"], seed)
    _git(["push", "origin", "HEAD:feature"], seed)
    return bare


def _remote(tmp_path: Path) -> Path:
    return _remote_with_files(tmp_path, {})


def _record(store: RunStore, workflow_run_id: int = 7, branch: str = "main"):
    failure = parse_workflow_run(
        {
            "action": "completed",
            "repository": {"full_name": "acme/demo"},
            "workflow_run": {
                "id": workflow_run_id,
                "name": "CI",
                "conclusion": "failure",
                "head_branch": branch,
                "head_sha": "abc123",
                "event": "push",
            },
        }
    )
    assert failure is not None
    return store.create_run(failure)


def _agent_creating(path: str, content: str = "hello\n"):
    def _run(config, *, repo_dir: Path, prompt: str) -> AgentOutcome:
        target = repo_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        patch = (
            f"diff --git a/{path} b/{path}\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            f"+++ b/{path}\n"
            "@@ -0,0 +1 @@\n"
            f"+{content.strip()}\n"
        )
        return AgentOutcome(
            backend="codex",
            model="test-model",
            command_display=["codex"],
            exit_code=0,
            timed_out=False,
            output="done",
            patch=patch,
            changed_files=[path],
            duration_ms=50,
        )

    return _run


def _runner(store, fake, agent, **overrides):
    # Tests must not depend on whether the host happens to run a docker daemon:
    # the fail-closed cases below assert behaviour for "docker unavailable".
    docker_check = overrides.pop("docker_check", lambda: False)
    settings = RunSettings(
        agent_backend="codex",
        test_command=overrides.pop("test_command", "true"),
        sandbox_policy=overrides.pop("sandbox_policy", "local"),
        verification_enabled=overrides.pop("verification_enabled", False),
        **overrides,
    )
    return Runner(
        store,
        settings,
        github_factory=lambda repository: fake,
        agent_runner=agent,
        docker_check=docker_check,
    )


def test_sandbox_required_fails_closed(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent_creating("hello.txt"),
        sandbox_policy="required",
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "sandbox_unavailable"
    assert fake.pr_calls == []


def test_flaky_failure_requests_rerun_without_agent(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(
        clone_url_path=tmp_path,
        logs="connection reset by peer while downloading dependency",
    )
    called = []

    def _agent(config, *, repo_dir, prompt):
        called.append(True)
        raise AssertionError("agent should not run for flaky failure")

    runner = _runner(store, fake, _agent)
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "rerun_requested"
    assert fake.reruns == 1
    assert called == []
    assert updated.evidence["metadata"]["rerun_requested"] is True


def test_review_path_requires_approval_then_publishes(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("Dockerfile", "FROM scratch\n"))

    pending = runner.process(record.id)
    assert pending is not None
    assert pending.status == "approval_required"
    assert pending.approval_status == "pending"
    assert fake.pr_calls == []
    assert pending.has_patch is True
    assert fake.check_calls and fake.check_calls[0]["conclusion"] == "action_required"

    approved = runner.approve(record.id, actor="alice", note="looks safe")
    assert approved is not None
    assert approved.status == "pr_opened"
    assert approved.approval_status == "approved"
    assert approved.evidence["approval"] == "approved"
    assert approved.evidence["test_status"] == "passed"
    assert fake.pr_calls and fake.pr_calls[0]["head"].startswith("greengate/ci-")

    second = runner.approve(record.id, actor="bob")
    assert second is not None
    assert len(fake.pr_calls) == 1


def test_forbidden_path_is_denied(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent_creating(".github/workflows/ci.yml", "on: push\n"),
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "policy_denied"
    assert updated.evidence["policy_verdict"] == "deny"
    assert fake.pr_calls == []


def test_token_budget_blocks_publish(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)

    def _agent(config, *, repo_dir, prompt):
        outcome = _agent_creating("hello.txt")(config, repo_dir=repo_dir, prompt=prompt)
        return AgentOutcome(
            backend=outcome.backend,
            model=outcome.model,
            command_display=outcome.command_display,
            exit_code=0,
            timed_out=False,
            output=outcome.output,
            patch=outcome.patch,
            changed_files=outcome.changed_files,
            duration_ms=outcome.duration_ms,
            metadata={"tokens_used": 9000},
        )

    runner = _runner(store, fake, _agent, max_tokens=1000)
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "budget_exceeded"
    assert updated.evidence["metadata"]["tokens_used"] == 9000
    assert fake.pr_calls == []


def test_terminal_run_is_not_processed_twice(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    calls = []

    def _agent(config, *, repo_dir, prompt):
        calls.append(1)
        return _agent_creating("hello.txt")(config, repo_dir=repo_dir, prompt=prompt)

    runner = _runner(store, fake, _agent)
    first = runner.process(record.id)
    assert first is not None and first.status == "pr_opened"
    second = runner.process(record.id)
    assert second is not None and second.status == "pr_opened"
    assert len(calls) == 1
    assert len(fake.pr_calls) == 1


def test_repo_config_overrides_test_command(tmp_path: Path) -> None:
    remote = _remote_with_files(tmp_path, {".greengate.yml": 'test_command: "test -f hello.txt"\n'})
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("hello.txt"), test_command="false")
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened", updated.evidence
    assert updated.evidence["test_command"] == "test -f hello.txt"


def test_repo_config_forbidden_path(tmp_path: Path) -> None:
    remote = _remote_with_files(
        tmp_path, {".greengate.yml": 'paths:\n  forbidden: ["generated/**"]\n'}
    )
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("generated/out.txt"))
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "policy_denied"
    assert fake.pr_calls == []


def test_repo_config_skip(tmp_path: Path) -> None:
    remote = _remote_with_files(
        tmp_path, {".greengate.yml": "skip: true\nskip_reason: docs only\n"}
    )
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("hello.txt"))
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "skipped_by_config"
    assert updated.evidence["metadata"]["error"] == "docs only"


def test_repo_config_invalid(tmp_path: Path) -> None:
    remote = _remote_with_files(tmp_path, {".greengate.yml": "test_command: [bad]\n"})
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("hello.txt"))
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "config_invalid"


def test_repo_config_cannot_downgrade_sandbox(tmp_path: Path) -> None:
    remote = _remote_with_files(tmp_path, {".greengate.yml": "sandbox: local\n"})
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("hello.txt"), sandbox_policy="required")
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "sandbox_unavailable"


def test_evidence_records_cost(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)

    def _agent(config, *, repo_dir, prompt):
        outcome = _agent_creating("hello.txt")(config, repo_dir=repo_dir, prompt=prompt)
        return AgentOutcome(
            backend=outcome.backend,
            model=outcome.model,
            command_display=outcome.command_display,
            exit_code=0,
            timed_out=False,
            output=outcome.output,
            patch=outcome.patch,
            changed_files=outcome.changed_files,
            duration_ms=outcome.duration_ms,
            metadata={"tokens_used": 9000},
        )

    runner = _runner(store, fake, _agent, cost_per_1k_tokens=1.0, max_cost_usd=20.0)
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened"
    assert updated.evidence["cost_usd"] == 9.0


def test_cost_budget_blocks_publish(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)

    def _agent(config, *, repo_dir, prompt):
        outcome = _agent_creating("hello.txt")(config, repo_dir=repo_dir, prompt=prompt)
        return AgentOutcome(
            backend=outcome.backend,
            model=outcome.model,
            command_display=outcome.command_display,
            exit_code=0,
            timed_out=False,
            output=outcome.output,
            patch=outcome.patch,
            changed_files=outcome.changed_files,
            duration_ms=outcome.duration_ms,
            metadata={"tokens_used": 9000},
        )

    runner = _runner(store, fake, _agent, cost_per_1k_tokens=1.0, max_cost_usd=1.0)
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "budget_exceeded"
    assert "cost budget" in updated.evidence["metadata"]["error"]
    assert fake.pr_calls == []


def test_existing_open_pr_is_reused(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(
        clone_url_path=remote,
        existing_pr={"html_url": "https://example.test/pr/existing"},
    )
    runner = _runner(store, fake, _agent_creating("hello.txt"))
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened"
    assert updated.evidence["draft_pr_url"] == "https://example.test/pr/existing"
    assert fake.pr_calls == []


def test_test_env_strips_secrets_and_greengate_tokens():
    from greengate.runner import _sanitized_test_env

    env = {
        "PATH": "/usr/bin",
        "GITHUB_TOKEN": "secret",
        "AWS_SECRET_ACCESS_KEY": "secret",
        "GREENGATE_API_TOKEN": "secret",
        "DEEPSEEK_API_KEY": "allowed",
        "NORMAL": "ok",
    }
    cleaned = _sanitized_test_env(env, ("DEEPSEEK_API_KEY",))
    assert cleaned["PATH"] == "/usr/bin"
    assert cleaned["NORMAL"] == "ok"
    assert cleaned["DEEPSEEK_API_KEY"] == "allowed"
    assert "GITHUB_TOKEN" not in cleaned
    assert "AWS_SECRET_ACCESS_KEY" not in cleaned
    assert "GREENGATE_API_TOKEN" not in cleaned


def test_repo_config_is_ignored_on_feature_branches(tmp_path: Path) -> None:
    remote = _remote_with_files(tmp_path, {".greengate.yml": 'test_command: "false"\n'})
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store, branch="feature")
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(store, fake, _agent_creating("hello.txt"), test_command="true")
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened", updated.evidence
    events = store.list_events(record.id)
    assert any(e["kind"] == "repo_config_ignored" for e in events)


def test_claim_run_is_atomic(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    assert store.claim_run(record.id) is True
    assert store.claim_run(record.id) is False
    assert store.get_run(record.id).status == "processing"


def test_runner_requires_counterfactual_verification(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent_creating("hello.txt"),
        test_command="test -f hello.txt",
        verification_enabled=True,
        verification_runs=1,
        verification_negative_runs=1,
        public_url="https://gg.example",
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened", updated.evidence
    verification = updated.evidence["metadata"]["verification"]
    assert verification["verdict"] == "allow"
    assert verification["baseline"][0]["status"] == "failed"
    assert verification["patched"][0]["status"] == "passed"
    assert verification["negative"][0]["status"] == "failed"
    assert fake.check_calls[0]["name"] == "GreenGate / verification"
    assert fake.check_calls[0]["conclusion"] == "success"
    assert fake.check_calls[0]["details_url"] == f"https://gg.example/#run/{record.id}"
    assert len(verification["predicate_digest"]) == 64
    assert verification["predicate"]["predicateType"].endswith("/verification/v1")


def test_runner_blocks_and_reports_verification_failure(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent_creating("hello.txt"),
        test_command="false",
        verification_enabled=True,
        verification_runs=1,
        verification_negative_runs=1,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "verification_blocked"
    assert updated.evidence["metadata"]["verification"]["verdict"] == "block"
    assert fake.pr_calls == []
    assert fake.check_calls[0]["conclusion"] == "failure"


def test_repo_config_can_tighten_verification_runs(tmp_path: Path) -> None:
    remote = _remote_with_files(
        tmp_path,
        {".greengate.yml": ("verification:\n  runs: 2\n  negative_runs: 1\n")},
    )
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent_creating("hello.txt"),
        test_command="test -f hello.txt",
        verification_enabled=True,
        verification_runs=1,
        verification_negative_runs=1,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened"
    verification = updated.evidence["metadata"]["verification"]
    assert verification["runs"] == 2
    assert len(verification["baseline"]) == 2
    assert len(verification["patched"]) == 2


def test_repo_config_cannot_enable_test_changes_when_global_denies(tmp_path: Path) -> None:
    remote = _remote_with_files(
        tmp_path,
        {
            "test_hello.py": "def test_ok():\n    assert True\n",
            ".greengate.yml": "verification:\n  allow_test_changes: true\n",
        },
    )

    def _agent(config, *, repo_dir, prompt):
        (repo_dir / "hello.txt").write_text("hello\n", encoding="utf-8")
        test_file = repo_dir / "test_hello.py"
        test_file.write_text(
            test_file.read_text(encoding="utf-8") + "# agent comment\n",
            encoding="utf-8",
        )
        patch = (
            "diff --git a/hello.txt b/hello.txt\n"
            "new file mode 100644\n--- /dev/null\n+++ b/hello.txt\n"
            "@@ -0,0 +1 @@\n+hello\n"
            "diff --git a/test_hello.py b/test_hello.py\n"
            "--- a/test_hello.py\n+++ b/test_hello.py\n"
            "@@ -1,2 +1,3 @@\n def test_ok():\n     assert True\n"
            "+# agent comment\n"
        )
        return AgentOutcome(
            backend="codex",
            model="test-model",
            command_display=["codex"],
            exit_code=0,
            timed_out=False,
            output="done",
            patch=patch,
            changed_files=["hello.txt", "test_hello.py"],
            duration_ms=50,
        )

    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    runner = _runner(
        store,
        fake,
        _agent,
        test_command="test -f hello.txt",
        verification_enabled=True,
        verification_runs=1,
        verification_negative_runs=1,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "verification_blocked"
    assert "test_files_changed" in {
        finding["rule"]
        for finding in updated.evidence["metadata"]["verification"]["test_integrity"]["findings"]
    }


def test_runner_skips_agent_when_failure_does_not_reproduce(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    called = []

    def _agent(config, *, repo_dir, prompt):
        called.append(True)
        raise AssertionError("agent must not run when baseline is green")

    runner = _runner(
        store,
        fake,
        _agent,
        test_command="true",
        verification_enabled=True,
        verification_runs=1,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "verification_inconclusive"
    assert called == []
    assert fake.pr_calls == []
    assert fake.check_calls[0]["conclusion"] == "action_required"
    assert updated.evidence["metadata"]["verification"]["verdict"] == "inconclusive"


def test_flaky_baseline_requests_rerun_without_agent(tmp_path: Path) -> None:
    remote = _remote_with_files(
        tmp_path,
        {
            "toggle.py": (
                "from pathlib import Path\n"
                "p = Path('toggle.txt')\n"
                "n = int(p.read_text()) if p.exists() else 0\n"
                "p.write_text(str(n + 1))\n"
                "raise SystemExit(0 if n >= 1 else 1)\n"
            )
        },
    )
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    fake = FakeGitHub(clone_url_path=remote)
    called = []

    def _agent(config, *, repo_dir, prompt):
        called.append(True)
        raise AssertionError("agent must not run for a flaky baseline")

    runner = _runner(
        store,
        fake,
        _agent,
        test_command=f"{sys.executable} toggle.py",
        verification_enabled=True,
        verification_runs=2,
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "rerun_requested"
    assert fake.reruns == 1
    assert called == []
    assert updated.evidence["metadata"]["verification"]["flaky"] is True


def test_check_publisher_can_use_separate_identity(tmp_path: Path) -> None:
    remote = _remote(tmp_path)
    store = RunStore(tmp_path / "runs.sqlite3")
    record = _record(store)
    main = FakeGitHub(clone_url_path=remote)
    checker = FakeGitHub(clone_url_path=remote)
    runner = Runner(
        store,
        RunSettings(
            agent_backend="codex",
            test_command="test -f hello.txt",
            sandbox_policy="local",
            verification_enabled=True,
            verification_runs=1,
            verification_negative_runs=1,
        ),
        github_factory=lambda repository: main,
        check_client_factory=lambda repository: checker,
        agent_runner=_agent_creating("hello.txt"),
    )
    updated = runner.process(record.id)
    assert updated is not None
    assert updated.status == "pr_opened"
    assert main.pr_calls
    assert main.check_calls == []
    assert checker.check_calls
    assert checker.check_calls[0]["conclusion"] == "success"
