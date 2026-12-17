from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from greengate.app import Settings, create_app
from greengate.store import RunStore

SECRET = "api-test-secret"


def _client(tmp_path: Path, **overrides) -> TestClient:
    settings = Settings(
        webhook_secret=SECRET,
        db_path=tmp_path / "runs.sqlite3",
        **overrides,
    )
    return TestClient(create_app(settings, RunStore(settings.db_path)))


def _signed(payload: dict, event: str = "workflow_run") -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {
        "Content-Type": "application/json",
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": "delivery-1",
        "X-Hub-Signature-256": signature,
    }


def _payload() -> dict:
    return {
        "action": "completed",
        "repository": {"full_name": "acme/demo"},
        "workflow_run": {
            "id": 1001,
            "name": "CI",
            "conclusion": "failure",
            "html_url": "https://github.com/acme/demo/actions/runs/1001",
            "head_branch": "main",
            "head_sha": "abcdef123456",
            "event": "push",
            "actor": {"login": "alice"},
        },
    }


def _pull_request_payload(action: str = "opened", head_repo: str = "acme/demo") -> dict:
    return {
        "action": action,
        "repository": {"full_name": "acme/demo"},
        "pull_request": {
            "number": 7,
            "head": {"sha": "abc123", "ref": "feature", "repo": {"full_name": head_repo}},
            "base": {"sha": "def456", "ref": "main"},
        },
    }


def test_health_and_index(tmp_path: Path) -> None:
    client = _client(tmp_path)
    assert client.get("/health").json()["ok"] is True
    assert "GreenGate" in client.get("/").text


def test_webhook_requires_valid_signature(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body = json.dumps(_payload()).encode()
    response = client.post(
        "/webhook/github",
        content=body,
        headers={
            "X-GitHub-Event": "workflow_run",
            "X-Hub-Signature-256": "sha256=bad",
        },
    )
    assert response.status_code == 401


def test_webhook_creates_run_and_classifies(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    run = response.json()["run"]
    assert run["failure_class"] == "unknown"
    assert run["status"] == "received"

    listed = client.get("/api/runs").json()["runs"]
    assert len(listed) == 1

    classified = client.post(
        f"/api/runs/{run['id']}/classify",
        json={"logs": "FAILED tests/test_api.py - AssertionError", "job_name": "test"},
    )
    assert classified.status_code == 200
    data = classified.json()
    assert data["assessment"]["failure_class"] == "test"
    assert data["run"]["evidence"]["failure_class"] == "test"
    assert data["evidence_digest"]

    detail = client.get(f"/api/runs/{run['id']}").json()["run"]
    assert detail["status"] == "classified"
    assert detail["auto_fixable"] is True


def test_approval_endpoints(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    # A fresh run has no pending approval.
    response = client.post(f"/api/runs/{run['id']}/approve", json={"actor": "alice"})
    assert response.status_code == 409


def test_patch_endpoint_404_when_missing(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    response = client.get(f"/api/runs/{run['id']}/patch")
    assert response.status_code == 404


def test_status_events_and_verify_evidence(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]

    status = client.get("/api/status").json()
    assert status["ok"] is True
    assert status["runs"] == 1
    assert "docker_available" in status

    events = client.get(f"/api/runs/{run['id']}/events").json()["events"]
    assert any(e["kind"] == "received" for e in events)

    classified = client.post(
        f"/api/runs/{run['id']}/classify",
        json={"logs": "FAILED tests/test_api.py - AssertionError"},
    )
    assert classified.status_code == 200
    verify = client.post(f"/api/runs/{run['id']}/verify-evidence").json()
    assert verify["ok"] is True

    filtered = client.get("/api/runs?status=classified&failure_class=test").json()["runs"]
    assert len(filtered) == 1
    filtered_none = client.get("/api/runs?status=pr_opened").json()["runs"]
    assert filtered_none == []


def test_bot_branch_webhook_is_ignored(tmp_path: Path) -> None:
    client = _client(tmp_path)
    payload = _payload()
    payload["workflow_run"]["head_branch"] = "greengate/ci-1001"
    body, headers = _signed(payload)
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    assert response.json()["ignored"] is True
    assert response.json()["reason"] == "bot_branch"


def _success_payload(run_id: int = 1001) -> dict:
    return {
        "action": "completed",
        "repository": {"full_name": "acme/demo"},
        "workflow_run": {
            "id": run_id,
            "name": "CI",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": "abc123",
            "event": "push",
            "run_attempt": 2,
        },
    }


def test_success_webhook_resolves_rerun(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    client.app.state.store.set_status(run["id"], "rerun_requested")

    body, headers = _signed(_success_payload())
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    assert response.json()["run"]["status"] == "resolved"
    events = client.get(f"/api/runs/{run['id']}/events").json()["events"]
    assert any(e["kind"] == "resolved" for e in events)


def test_approval_token_required(tmp_path: Path) -> None:
    client = _client(tmp_path, approval_token="s3cret")
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    client.app.state.store.set_approval(run["id"], approval_status="pending")

    denied = client.post(f"/api/runs/{run['id']}/approve", json={"actor": "a"})
    assert denied.status_code == 401
    denied = client.post(
        f"/api/runs/{run['id']}/approve",
        json={"actor": "a"},
        headers={"X-GreenGate-Approval-Token": "wrong"},
    )
    assert denied.status_code == 401
    allowed = client.post(
        f"/api/runs/{run['id']}/approve",
        json={"actor": "a"},
        headers={"X-GreenGate-Approval-Token": "s3cret"},
    )
    assert allowed.status_code == 200


def test_evidence_export(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    response = client.post(
        f"/api/runs/{run['id']}/classify",
        json={"logs": "FAILED tests/test_api.py - AssertionError"},
    )
    assert response.status_code == 200
    export = client.get(f"/api/runs/{run['id']}/evidence?download=1")
    assert export.status_code == 200
    assert "attachment" in export.headers["content-disposition"]
    assert export.json()["evidence_digest"]


def test_api_token_protects_mutations(tmp_path: Path) -> None:
    client = _client(tmp_path, api_token="api-secret")
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    denied = client.post(f"/api/runs/{run['id']}/classify", json={"logs": "FAILED test_x"})
    assert denied.status_code == 401
    allowed = client.post(
        f"/api/runs/{run['id']}/classify",
        json={"logs": "FAILED test_x"},
        headers={"X-GreenGate-Token": "api-secret"},
    )
    assert allowed.status_code == 200
    assert client.get(f"/api/runs/{run['id']}/evidence").status_code == 401
    assert (
        client.get(
            f"/api/runs/{run['id']}/evidence",
            headers={"X-GreenGate-Token": "api-secret"},
        ).status_code
        == 200
    )


def test_health_and_metrics(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    client.post("/webhook/github", content=body, headers=headers)
    health = client.get("/health").json()
    assert health["ok"] is True and health["db"] is True
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "greengate_runs_total 1" in metrics.text
    assert 'greengate_runs{status="received"} 1' in metrics.text
    assert "greengate_approvals_pending 0" in metrics.text


def test_repository_allowlist(tmp_path: Path) -> None:
    client = _client(tmp_path, allowed_repositories=("other/repo",))
    body, headers = _signed(_payload())
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    assert response.json()["reason"] == "repository_not_allowed"
    assert client.get("/api/runs").json()["runs"] == []


def test_runs_api_pagination_and_sorting(tmp_path: Path) -> None:
    client = _client(tmp_path)
    for workflow_run_id in (1001, 1002, 1003):
        payload = _payload()
        payload["workflow_run"]["id"] = workflow_run_id
        body, headers = _signed(payload)
        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 202

    default = client.get("/api/runs").json()
    assert default["total"] == 3
    assert len(default["runs"]) == 3

    page = client.get("/api/runs?limit=1&offset=1").json()
    assert page["total"] == 3
    assert page["limit"] == 1
    assert page["offset"] == 1
    assert len(page["runs"]) == 1
    assert page["runs"][0]["id"] != default["runs"][0]["id"]

    sorted_response = client.get("/api/runs?sort=updated_at&order=asc")
    assert sorted_response.status_code == 200
    assert sorted_response.json()["total"] == 3


def test_verify_evidence_detects_tampering(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    client.post(
        f"/api/runs/{run['id']}/classify",
        json={"logs": "FAILED tests/test_api.py - AssertionError"},
    )
    store = client.app.state.store
    import sqlite3

    with sqlite3.connect(store.path) as conn:
        conn.execute(
            "UPDATE runs SET evidence_json=json_set(evidence_json, '$.agent_model', 'tampered') "
            "WHERE id=?",
            (run["id"],),
        )
        conn.commit()
    verified = client.post(f"/api/runs/{run['id']}/verify-evidence").json()
    assert verified["ok"] is False
    assert verified["digest_matches"] is False


def test_classify_and_retry_reject_finalized_runs(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    store = client.app.state.store
    store.set_status(run["id"], "resolved")
    assert (
        client.post(
            f"/api/runs/{run['id']}/classify",
            json={"logs": "FAILED tests/test_api.py - AssertionError"},
        ).status_code
        == 409
    )
    assert client.post(f"/api/runs/{run['id']}/retry").status_code == 409

    store.set_status(run["id"], "pr_opened")
    assert (
        client.post(
            f"/api/runs/{run['id']}/classify",
            json={"logs": "FAILED tests/test_api.py - AssertionError"},
        ).status_code
        == 409
    )


def test_predicate_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    run = client.post("/webhook/github", content=body, headers=headers).json()["run"]
    store = client.app.state.store
    store.update_assessment(
        run["id"],
        __import__("greengate.models", fromlist=["FailureAssessment"]).FailureAssessment(
            failure_class=__import__(
                "greengate.models", fromlist=["FailureClass"]
            ).FailureClass.TEST,
            confidence=1.0,
            reasons=["seed"],
            auto_fixable=True,
            rerun_first=False,
            summary="seed",
        ),
        evidence={
            "schema_version": 1,
            "run_id": run["id"],
            "repository": "acme/demo",
            "workflow_name": "CI",
            "workflow_run_id": 1001,
            "failure_class": "test",
            "failure_signature": "",
            "agent_backend": "codex",
            "agent_model": "",
            "prompt_sha256": "",
            "attempt_id": "",
            "sandbox_mode": "local",
            "patch_sha256": "",
            "changed_files": [],
            "test_command": "true",
            "test_status": "passed",
            "test_output_sha256": "",
            "policy_verdict": "allow",
            "approval": "not_required",
            "cost_usd": 0.0,
            "duration_ms": 0,
            "draft_pr_url": None,
            "created_at": "2026-12-17T00:00:00Z",
            "metadata": {
                "verification": {
                    "verdict": "allow",
                    "predicate": {
                        "_type": "https://in-toto.io/Statement/v1",
                        "predicateType": "https://greengate.dev/attestation/verification/v1",
                    },
                }
            },
        },
        status="pr_opened",
    )
    response = client.get(f"/api/runs/{run['id']}/predicate")
    assert response.status_code == 200
    assert response.json()["predicateType"].endswith("/verification/v1")


def test_eval_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_payload())
    client.post("/webhook/github", content=body, headers=headers)
    summary = client.get("/api/eval?days=30").json()
    assert summary["days"] == 30
    assert summary["totals"]["runs"] == 1
    assert "acceptance_rate" in summary["totals"]


def test_pr_verification_disabled_by_default(tmp_path: Path) -> None:
    client = _client(tmp_path)
    body, headers = _signed(_pull_request_payload(), "pull_request")
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    assert response.json()["reason"] == "pr_verification_disabled"


def test_pr_verification_queues_same_repo_pr(tmp_path: Path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr("greengate.app.client_for_repository", lambda repo: object())
    monkeypatch.setattr(
        "greengate.app.verify_pr_and_check",
        lambda number, **kwargs: calls.append((number, kwargs)),
    )
    client = _client(tmp_path, auto_verify_pr=True, test_command="true")
    body, headers = _signed(_pull_request_payload(), "pull_request")
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.status_code == 202
    assert response.json()["queued"] is True
    assert calls and calls[0][0] == 7


def test_pr_verification_skips_forks(tmp_path: Path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr("greengate.app.client_for_repository", lambda repo: object())
    monkeypatch.setattr(
        "greengate.app.verify_pr_and_check",
        lambda number, **kwargs: calls.append(number),
    )
    client = _client(tmp_path, auto_verify_pr=True, test_command="true")
    body, headers = _signed(_pull_request_payload(head_repo="attacker/fork"), "pull_request")
    response = client.post("/webhook/github", content=body, headers=headers)
    assert response.json()["reason"] == "fork_pr"
    assert calls == []
