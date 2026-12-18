from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "configure_governance.py"
SPEC = importlib.util.spec_from_file_location("configure_governance", SCRIPT)
assert SPEC and SPEC.loader
governance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(governance)


class FakeClient:
    def __init__(self, rulesets: list[dict] | None = None) -> None:
        self.rulesets = rulesets or []
        self.created: list[dict] = []
        self.updated: list[tuple[int, dict]] = []
        self._branch = "main"

    def default_branch(self) -> str:
        return self._branch

    def list_rulesets(self) -> list[dict]:
        return self.rulesets

    def create_ruleset(self, payload: dict) -> dict:
        self.created.append(payload)
        return payload

    def update_ruleset(self, ruleset_id: int, payload: dict) -> dict:
        self.updated.append((ruleset_id, payload))
        return payload


def _rule_types(payload: dict) -> set[str]:
    return {rule["type"] for rule in payload["rules"]}


def test_payload_requires_pr_and_test_check() -> None:
    payload = governance.build_ruleset_payload("main", required_approvals=1)
    assert payload["target"] == "branch"
    assert payload["enforcement"] == "active"
    assert payload["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]
    expected = {"deletion", "non_fast_forward", "pull_request", "required_status_checks"}
    assert expected <= _rule_types(payload)
    checks = next(rule for rule in payload["rules"] if rule["type"] == "required_status_checks")
    assert checks["parameters"]["strict_required_status_checks_policy"] is True
    assert checks["parameters"]["required_status_checks"] == [{"context": "test"}]
    pull_request = next(rule for rule in payload["rules"] if rule["type"] == "pull_request")
    assert pull_request["parameters"]["required_approving_review_count"] == 1


def test_configure_creates_when_missing() -> None:
    client = FakeClient()
    payload, action = governance.configure_governance(client)
    assert action == "created"
    assert client.created == [payload]
    assert client.updated == []


def test_configure_updates_existing_by_name() -> None:
    client = FakeClient([{"id": 42, "name": governance.RULESET_NAME}])
    payload, action = governance.configure_governance(client)
    assert action == "updated"
    assert client.updated == [(42, payload)]
    assert client.created == []


def test_configure_dry_run_makes_no_writes() -> None:
    client = FakeClient([{"id": 42, "name": governance.RULESET_NAME}])
    payload, action = governance.configure_governance(client, dry_run=True)
    assert action == "dry-run"
    assert payload["name"] == governance.RULESET_NAME
    assert client.created == []
    assert client.updated == []


def test_cli_dry_run_without_token(monkeypatch, capsys) -> None:
    monkeypatch.delenv(governance.DEFAULT_TOKEN_ENV, raising=False)
    code = governance.main(["--repo", "o/r", "--dry-run", "--default-branch", "trunk"])
    assert code == 0
    output = capsys.readouterr().out
    assert '"strict_required_status_checks_policy": true' in output
    assert "dry-run: no API calls made" in output


def test_cli_requires_token_without_dry_run(monkeypatch, capsys) -> None:
    monkeypatch.delenv(governance.DEFAULT_TOKEN_ENV, raising=False)
    assert governance.main(["--repo", "o/r"]) == 2
    assert "GREENGATE_ADMIN_GITHUB_TOKEN" in capsys.readouterr().out
