"""Small GitHub REST client for GreenGate.

Supports a GitHub App installation token or an explicit GITHUB_TOKEN. Logs are
fetched through the Actions API; Draft PRs and Check Runs stay draft/human-gated.
"""

from __future__ import annotations

import base64
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from github import Auth, GithubIntegration

API = "https://api.github.com"
WEB = "https://github.com"


def _web_from_api(api: str) -> str:
    if "api.github.com" in api:
        return WEB
    return api.removesuffix("/api/v3").rstrip("/")


@dataclass(frozen=True)
class AppCredentials:
    app_id: int
    private_key: str
    installation_id: int | None = None


def _normalize_key(value: str) -> str:
    key = value.strip()
    while "\\n" in key:
        key = key.replace("\\n", "\n")
    return key


def load_app_credentials(env: dict[str, str] | None = None) -> AppCredentials | None:
    source = os.environ if env is None else env
    app_id = (source.get("GREENGATE_GITHUB_APP_ID") or "").strip()
    key = (source.get("GREENGATE_GITHUB_APP_PRIVATE_KEY") or "").strip()
    key_file = (source.get("GREENGATE_GITHUB_APP_PRIVATE_KEY_FILE") or "").strip()
    if key_file and not key:
        key = Path(key_file).expanduser().read_text(encoding="utf-8")
    if not app_id or not key:
        return None
    installation = (source.get("GREENGATE_GITHUB_INSTALLATION_ID") or "").strip()
    return AppCredentials(
        app_id=int(app_id),
        private_key=_normalize_key(key),
        installation_id=int(installation) if installation else None,
    )


def installation_permissions(
    repository: str, env: dict[str, str] | None = None
) -> dict[str, str] | None:
    credentials = load_app_credentials(env)
    if credentials is None:
        return None
    auth = Auth.AppAuth(credentials.app_id, credentials.private_key)
    integration = GithubIntegration(auth=auth)
    owner, name = repository.split("/", 1)
    installation = integration.get_repo_installation(owner, name)
    data = getattr(installation, "raw_data", None) or {}
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        return None
    return {str(key): str(value) for key, value in permissions.items()}


def token_for_repository(repository: str, env: dict[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    explicit = (source.get("GREENGATE_GITHUB_TOKEN") or source.get("GITHUB_TOKEN") or "").strip()
    if explicit:
        return explicit
    credentials = load_app_credentials(source)
    if credentials is None:
        raise RuntimeError(
            "GitHub credentials missing: set GREENGATE_GITHUB_TOKEN or "
            "GREENGATE_GITHUB_APP_ID + GREENGATE_GITHUB_APP_PRIVATE_KEY_FILE"
        )
    auth = Auth.AppAuth(credentials.app_id, credentials.private_key)
    integration = GithubIntegration(auth=auth)
    installation_id = credentials.installation_id
    if installation_id is None:
        owner, name = repository.split("/", 1)
        installation_id = integration.get_repo_installation(owner, name).id
    return integration.get_access_token(installation_id).token


class GitHubClient:
    def __init__(
        self,
        token: str,
        *,
        repository: str,
        http: httpx.Client | None = None,
        api: str = API,
        web: str | None = None,
    ) -> None:
        self.token = token
        self.repository = repository
        self.api = api.rstrip("/")
        self.web = (web or _web_from_api(self.api)).rstrip("/")
        self._http = http or httpx.Client(timeout=60, follow_redirects=True)

    @property
    def remote_url(self) -> str:
        host = self.web.split("://", 1)[-1].rstrip("/")
        return f"https://{host}/{self.repository}.git"

    @property
    def clone_url(self) -> str:
        host = self.web.split("://", 1)[-1].rstrip("/")
        return f"https://x-access-token:{self.token}@{host}/{self.repository}.git"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        retryable = {429, 500, 502, 503, 504}
        response: httpx.Response | None = None
        for attempt in range(3):
            response = self._http.request(
                method, f"{self.api}{path}", headers=self._headers(), **kwargs
            )
            if response.status_code not in retryable or attempt == 2:
                break
            retry_after = response.headers.get("Retry-After")
            try:
                delay = float(retry_after) if retry_after else 0.5 * (2**attempt)
            except ValueError:
                delay = 0.5 * (2**attempt)
            time.sleep(min(delay, 5))
        assert response is not None
        if response.status_code >= 400:
            raise RuntimeError(
                f"github {method} {path} -> {response.status_code}: {response.text[:300]}"
            )
        return response

    def _get_with_retry(self, url: str) -> httpx.Response:
        retryable = {429, 500, 502, 503, 504}
        response: httpx.Response | None = None
        for attempt in range(3):
            response = self._http.get(url, headers=self._headers(), follow_redirects=True)
            if response.status_code not in retryable or attempt == 2:
                break
            time.sleep(min(0.5 * (2**attempt), 5))
        assert response is not None
        if response.status_code >= 400:
            raise RuntimeError(f"github logs -> {response.status_code}: {response.text[:200]}")
        return response

    def get_repo(self) -> dict[str, Any]:
        return self._request("GET", f"/repos/{self.repository}").json()

    def get_file_text(self, path: str, ref: str) -> str | None:
        try:
            data = self._request(
                "GET",
                f"/repos/{self.repository}/contents/{path}",
                params={"ref": ref},
            ).json()
        except RuntimeError as exc:
            if "-> 404" in str(exc):
                return None
            raise
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            return None
        try:
            return base64.b64decode(data.get("content") or "").decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            return None

    def get_pull_request(self, number: int) -> dict[str, Any]:
        return self._request("GET", f"/repos/{self.repository}/pulls/{number}").json()

    def get_pull_request_diff(self, number: int) -> str:
        response = self._http.get(
            f"{self.api}/repos/{self.repository}/pulls/{number}",
            headers={**self._headers(), "Accept": "application/vnd.github.diff"},
            follow_redirects=True,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"github pull diff -> {response.status_code}: {response.text[:200]}")
        return response.text

    def download_archive(self, ref: str) -> tuple[bytes, str]:
        """Return (tarball bytes, commit sha) without using github.com git."""
        commit = self._request("GET", f"/repos/{self.repository}/commits/{ref}").json()
        sha = str(commit.get("sha") or "")
        response = self._http.get(
            f"{self.api}/repos/{self.repository}/tarball/{ref}",
            headers=self._headers(),
            follow_redirects=True,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"github tarball -> {response.status_code}: {response.text[:200]}")
        return response.content, sha

    def get_workflow_jobs(self, workflow_run_id: int) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        page = 1
        while page <= 10:
            data = self._request(
                "GET",
                f"/repos/{self.repository}/actions/runs/{workflow_run_id}/jobs"
                f"?per_page=100&page={page}",
            ).json()
            batch = data.get("jobs")
            if not isinstance(batch, list) or not batch:
                break
            jobs.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return jobs

    def download_job_logs(self, job: dict[str, Any]) -> str:
        logs_url = job.get("logs_url")
        if not logs_url:
            job_id = job.get("id")
            logs_url = f"{self.api}/repos/{self.repository}/actions/jobs/{job_id}/logs"
        return self._get_with_retry(str(logs_url)).text

    def rerun_failed_jobs(self, workflow_run_id: int) -> None:
        self._request(
            "POST",
            f"/repos/{self.repository}/actions/runs/{workflow_run_id}/rerun-failed-jobs",
        )

    def create_check_run(
        self,
        *,
        head_sha: str,
        name: str,
        conclusion: str,
        title: str,
        summary: str,
        details_url: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "head_sha": head_sha,
            "status": "completed",
            "conclusion": conclusion,
            "output": {"title": title, "summary": summary},
        }
        if details_url:
            body["details_url"] = details_url
        return self._request("POST", f"/repos/{self.repository}/check-runs", json=body).json()

    def upsert_check_run(
        self,
        *,
        head_sha: str,
        name: str,
        conclusion: str,
        title: str,
        summary: str,
        details_url: str | None = None,
    ) -> dict[str, Any]:
        """Update the latest check with this name, or create it if absent."""
        existing = self._request(
            "GET",
            f"/repos/{self.repository}/commits/{head_sha}/check-runs",
            params={"check_name": name, "filter": "all", "per_page": 100},
        ).json()
        body: dict[str, Any] = {
            "status": "completed",
            "conclusion": conclusion,
            "output": {"title": title, "summary": summary},
        }
        if details_url:
            body["details_url"] = details_url
        runs = existing.get("check_runs") if isinstance(existing, dict) else None
        if isinstance(runs, list):
            for run in runs:
                if isinstance(run, dict) and run.get("name") == name and run.get("id"):
                    return self._request(
                        "PATCH",
                        f"/repos/{self.repository}/check-runs/{run['id']}",
                        json=body,
                    ).json()
        body["name"] = name
        body["head_sha"] = head_sha
        return self._request("POST", f"/repos/{self.repository}/check-runs", json=body).json()

    def find_open_pull_request(self, *, head: str, base: str) -> dict[str, Any] | None:
        owner = self.repository.split("/", 1)[0]
        response = self._request(
            "GET",
            f"/repos/{self.repository}/pulls",
            params={"state": "open", "head": f"{owner}:{head}", "base": base},
        )
        pulls = response.json()
        if isinstance(pulls, list) and pulls:
            first = pulls[0]
            return first if isinstance(first, dict) else None
        return None

    def create_draft_pull_request(
        self,
        *,
        head: str,
        base: str,
        title: str,
        body: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/repos/{self.repository}/pulls",
            json={"title": title, "head": head, "base": base, "body": body, "draft": True},
        ).json()


def check_client_for_repository(
    repository: str,
    *,
    env: dict[str, str] | None = None,
    http_factory: Callable[[], httpx.Client] | None = None,
) -> GitHubClient:
    source = os.environ if env is None else env
    token = (source.get("GREENGATE_CHECK_GITHUB_TOKEN") or "").strip()
    if not token:
        return client_for_repository(repository, env=env, http_factory=http_factory)
    api = (source.get("GREENGATE_GITHUB_API_URL") or source.get("GITHUB_API_URL") or API).strip()
    web = (source.get("GREENGATE_GITHUB_WEB_URL") or "").strip() or None
    http = http_factory() if http_factory else None
    return GitHubClient(token, repository=repository, http=http, api=api, web=web)


def client_for_repository(
    repository: str,
    *,
    env: dict[str, str] | None = None,
    http_factory: Callable[[], httpx.Client] | None = None,
) -> GitHubClient:
    source = os.environ if env is None else env
    token = token_for_repository(repository, env)
    http = http_factory() if http_factory else None
    api = (source.get("GREENGATE_GITHUB_API_URL") or source.get("GITHUB_API_URL") or API).strip()
    web = (source.get("GREENGATE_GITHUB_WEB_URL") or "").strip() or None
    return GitHubClient(token, repository=repository, http=http, api=api, web=web)
