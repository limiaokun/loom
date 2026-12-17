#!/usr/bin/env python3
"""Trigger a Multica autopilot and optionally watch the created issue."""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def _request(method: str, path: str, *, data: dict | None = None) -> dict:
    token = os.environ["MULTICA_TOKEN"]
    workspace = os.environ["MULTICA_WORKSPACE_ID"]
    slug = os.environ["MULTICA_WORKSPACE_SLUG"]
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(
        f"{os.getenv('MULTICA_API', 'https://api.multica.ai')}/api/{path}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Workspace-ID": workspace,
            "X-Workspace-Slug": slug,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Multica API {method} {path}: {exc.code} {exc.read()[:500]!r}") from exc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--autopilot", default=os.getenv("MULTICA_AUTOPILOT_ID"))
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    if not args.autopilot:
        raise SystemExit("set MULTICA_AUTOPILOT_ID or pass --autopilot")

    run = _request("POST", f"autopilots/{args.autopilot}/trigger", data={})
    print(json.dumps(run, ensure_ascii=False, indent=2))
    issue = run.get("issue_id")
    if not args.watch or not issue:
        return 0

    deadline = time.monotonic() + args.timeout
    seen = 0
    while time.monotonic() < deadline:
        tasks = _request("GET", f"issues/{issue}/task-runs")
        running = [task for task in tasks if task.get("status") in {"running", "dispatched"}]
        comments = _request("GET", f"issues/{issue}/comments")
        for comment in comments[seen:]:
            author = comment.get("author_type")
            content = str(comment.get("content") or "").replace("\n", " ")
            print(f"[{author}] {content[:300]}")
        seen = len(comments)
        print(f"tasks: {[(task.get('status'), task.get('agent_id')) for task in tasks]}")
        if not running:
            break
        time.sleep(max(1, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
