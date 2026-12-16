from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from greengate.app import Settings, create_app
from greengate.store import RunStore

SECRET = "api-test-secret"


def _client(tmp_path: Path) -> TestClient:
    settings = Settings(
        webhook_secret=SECRET,
        db_path=tmp_path / "runs.sqlite3",
    )
    return TestClient(create_app(settings, RunStore(settings.db_path)))


def _signed(payload: dict) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {
        "Content-Type": "application/json",
        "X-GitHub-Event": "workflow_run",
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
