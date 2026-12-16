from __future__ import annotations

import hashlib
import hmac

from greengate.webhook import parse_workflow_run, verify_signature

SECRET = "test-secret"


def _payload(conclusion: str = "failure", action: str = "completed"):
    return {
        "action": action,
        "repository": {"full_name": "acme/demo"},
        "workflow_run": {
            "id": 42,
            "name": "CI",
            "conclusion": conclusion,
            "html_url": "https://github.com/acme/demo/actions/runs/42",
            "head_branch": "main",
            "head_sha": "abc123",
            "event": "push",
            "actor": {"login": "alice"},
        },
    }


def test_signature_roundtrip():
    body = b'{"hello":"world"}'
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert verify_signature(SECRET, body, signature) is True
    assert verify_signature(SECRET, body, "sha256=deadbeef") is False
    assert verify_signature(SECRET, body, None) is False


def test_parse_failed_workflow():
    failure = parse_workflow_run(_payload(), delivery_id="d1")
    assert failure is not None
    assert failure.repository == "acme/demo"
    assert failure.workflow_run_id == 42
    assert failure.branch == "main"
    assert failure.delivery_id == "d1"


def test_parse_ignores_success_and_unfinished():
    assert parse_workflow_run(_payload(conclusion="success")) is None
    assert parse_workflow_run(_payload(action="requested")) is None


def test_parse_requires_repository():
    payload = _payload()
    payload.pop("repository")
    try:
        parse_workflow_run(payload)
    except ValueError as exc:
        assert "repository" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")
