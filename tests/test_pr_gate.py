from __future__ import annotations

from greengate.pr_gate import _effective_settings, verify_pr_and_check
from greengate.repo_config import RepoConfig


class FakeClient:
    repository = "acme/demo"

    def __init__(self, config_text: str | None = None, head_sha: str = "head"):
        self.config_text = config_text
        self.head_sha = head_sha
        self.checks: list[dict] = []

    def get_pull_request(self, number: int):
        return {
            "number": number,
            "html_url": "https://example.test/pr/1",
            "base": {"sha": "base", "ref": "main"},
            "head": {"sha": self.head_sha, "ref": "feature"},
        }

    def get_file_text(self, path: str, ref: str):
        return self.config_text

    def upsert_check_run(self, **kwargs):
        self.checks.append(kwargs)
        return {"id": 1, **kwargs}


def test_pr_config_tightens_settings():
    config = RepoConfig(
        test_command="repo test",
        verification_runs=5,
        verification_negative_runs=2,
        allow_test_changes=False,
    )
    test, runs, negative, allow = _effective_settings(
        config,
        test_command="global test",
        runs=1,
        negative_runs=1,
        allow_test_changes=True,
    )
    assert test == "repo test"
    assert runs == 5
    assert negative == 2
    assert allow is False


def test_missing_test_command_writes_action_required(monkeypatch):
    client = FakeClient(config_text=None)
    from greengate import pr_gate

    monkeypatch.setattr(pr_gate, "verify_pull_request", lambda *a, **k: {})
    result = verify_pr_and_check(7, client=client, test_command="")
    assert result["skipped"] == "test_command_missing"
    assert client.checks[0]["conclusion"] == "action_required"


def test_repo_config_test_command_is_used(monkeypatch):
    client = FakeClient(config_text='test_command: "repo test"\n')
    from greengate import pr_gate

    def fake_verify(number, test_command, **kwargs):
        assert test_command == "repo test"
        return {
            "pull_request": {"head_sha": "head"},
            "verification": {"verdict": "allow", "reasons": ["ok"]},
        }

    monkeypatch.setattr(pr_gate, "verify_pull_request", fake_verify)
    result = verify_pr_and_check(7, client=client, test_command="global test")
    assert result["verification"]["verdict"] == "allow"
    assert client.checks[0]["conclusion"] == "success"
