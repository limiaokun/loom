#!/usr/bin/env python3
"""Send a signed test workflow_run webhook to a running GreenGate server."""

from __future__ import annotations

import hashlib
import hmac
import json
import os

import httpx

URL = os.getenv("GREENGATE_URL", "http://127.0.0.1:8790")
SECRET = os.getenv("GREENGATE_WEBHOOK_SECRET", "change-me")
PAYLOAD = {
    "action": "completed",
    "repository": {"full_name": "acme/demo"},
    "workflow_run": {
        "id": 1001,
        "name": "CI",
        "conclusion": "failure",
        "html_url": "https://github.com/acme/demo/actions/runs/1001",
        "head_branch": "main",
        "head_sha": "0123456789abcdef0123456789abcdef01234567",
        "event": "push",
        "actor": {"login": "alice"},
    },
}
LOGS = """\
FAILED tests/test_checkout.py::test_payment - AssertionError: expected 200, got 500
tests/test_checkout.py:42: AssertionError
=========================== short test summary info ============================
FAILED tests/test_checkout.py::test_payment - AssertionError
"""


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def main() -> int:
    body = json.dumps(PAYLOAD).encode()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": "workflow_run",
        "X-GitHub-Delivery": "test-delivery-1",
        "X-Hub-Signature-256": sign(body),
    }
    with httpx.Client(timeout=20) as client:
        response = client.post(f"{URL}/webhook/github", content=body, headers=headers)
        print(response.status_code, response.text)
        if response.status_code != 202:
            return 1
        run = response.json()["run"]
        classified = client.post(
            f"{URL}/api/runs/{run['id']}/classify",
            json={"logs": LOGS, "job_name": "test"},
        )
        print(classified.status_code, classified.text[:1200])
        return 0 if classified.status_code == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
