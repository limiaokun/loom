from __future__ import annotations

import httpx

from greengate.github import GitHubClient, client_for_repository


def test_ghes_clone_url_uses_web_host():
    client = GitHubClient(
        "token",
        repository="acme/demo",
        api="https://ghes.example.com/api/v3",
    )
    assert client.api == "https://ghes.example.com/api/v3"
    assert client.clone_url == "https://x-access-token:token@ghes.example.com/acme/demo.git"


def test_find_open_pull_request_uses_head_filter():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json=[{"html_url": "https://example.test/pr/1"}])

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = GitHubClient("token", repository="acme/demo", http=http)
    pr = client.find_open_pull_request(head="greengate/ci-1", base="main")
    assert pr == {"html_url": "https://example.test/pr/1"}
    assert (
        "head=acme%3Agreengate%2Fci-1" in seen["url"] or "head=acme:greengate/ci-1" in seen["url"]
    )


def test_client_for_repository_reads_enterprise_env(monkeypatch):
    monkeypatch.setenv("GREENGATE_GITHUB_TOKEN", "token")
    monkeypatch.setenv("GREENGATE_GITHUB_API_URL", "https://ghes.example.com/api/v3")
    monkeypatch.setenv("GREENGATE_GITHUB_WEB_URL", "https://ghes.example.com")
    client = client_for_repository("acme/demo")
    assert client.api == "https://ghes.example.com/api/v3"
    assert "ghes.example.com/acme/demo.git" in client.clone_url


def test_request_retries_transient_errors(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, text="try later")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr("greengate.github.time.sleep", lambda _: None)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = GitHubClient("token", repository="acme/demo", http=http)
    assert client.get_repo() == {"ok": True}
    assert calls["n"] == 3


def test_workflow_jobs_are_paginated():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"jobs": [{"id": i} for i in range(100)]})
        return httpx.Response(200, json={"jobs": [{"id": 100}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = GitHubClient("token", repository="acme/demo", http=http)
    jobs = client.get_workflow_jobs(1)
    assert len(jobs) == 101
    assert calls["n"] == 2


def test_upsert_check_run_updates_existing():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "check_runs": [
                        {"id": 7, "name": "GreenGate / verification"},
                        {"id": 8, "name": "other"},
                    ]
                },
            )
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": 7, "conclusion": "success"})
        return httpx.Response(500)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = GitHubClient("token", repository="acme/demo", http=http)
    result = client.upsert_check_run(
        head_sha="abc",
        name="GreenGate / verification",
        conclusion="success",
        title="passed",
        summary="ok",
    )
    assert result["id"] == 7
    assert seen[0][0] == "GET"
    assert seen[1][0] == "PATCH"
    assert seen[1][1].endswith("/check-runs/7")
