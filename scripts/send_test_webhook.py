#!/usr/bin/env python3
"""Send a signed test workflow_run webhook to a running GreenGate server."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import time

import httpx

LOGS = """\
FAILED tests/test_checkout.py::test_payment - AssertionError: expected 200, got 500
tests/test_checkout.py:42: AssertionError
=========================== short test summary info ============================
FAILED tests/test_checkout.py::test_payment - AssertionError
"""


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def build_payload(run_id: int, mode: str) -> dict:
    return {
        "action": "completed",
        "repository": {"full_name": "acme/demo"},
        "workflow_run": {
            "id": run_id,
            "name": "CI",
            "conclusion": "success" if mode == "success" else "failure",
            "html_url": f"https://github.com/acme/demo/actions/runs/{run_id}",
            "head_branch": "main",
            "head_sha": "0123456789abcdef0123456789abcdef01234567",
            "event": "push",
            "actor": {"login": "alice"},
            "run_attempt": 1 if mode == "failure" else 2,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.getenv("GREENGATE_URL", "http://127.0.0.1:8790"))
    parser.add_argument("--secret", default=os.getenv("GREENGATE_WEBHOOK_SECRET", "change-me"))
    parser.add_argument("--run-id", type=int, default=None)
    parser.add_argument("--mode", choices=["failure", "success"], default="failure")
    parser.add_argument("--process", action="store_true", help="also call /process")
    parser.add_argument("--classify", action="store_true", help="also call /classify")
    args = parser.parse_args()

    run_id = args.run_id or int(time.time())
    body = json.dumps(build_payload(run_id, args.mode)).encode()
    headers = {
        "Content-Type": "application/json",
        "X-GitHub-Event": "workflow_run",
        "X-GitHub-Delivery": f"test-{run_id}",
        "X-Hub-Signature-256": sign(args.secret, body),
    }
    with httpx.Client(timeout=60) as client:
        response = client.post(f"{args.url}/webhook/github", content=body, headers=headers)
        print(response.status_code, response.text[:1200])
        if response.status_code != 202 or args.mode == "success":
            return 0 if response.status_code == 202 else 1
        run = response.json().get("run")
        if not run:
            return 1
        if args.classify:
            classified = client.post(
                f"{args.url}/api/runs/{run['id']}/classify",
                json={"logs": LOGS, "job_name": "test"},
            )
            print("classify:", classified.status_code, classified.text[:800])
        if args.process:
            processed = client.post(f"{args.url}/api/runs/{run['id']}/process")
            print("process:", processed.status_code, processed.text[:1200])
            return 0 if processed.status_code == 200 else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
