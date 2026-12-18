#!/usr/bin/env python3
"""Create or update the GreenGate branch ruleset.

Requires a repository-admin token. The token is read from an environment
variable and is never written to disk or printed.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from typing import Any, Protocol

RULESET_NAME = "GreenGate main protection"
DEFAULT_TOKEN_ENV = "GREENGATE_ADMIN_GITHUB_TOKEN"


class GovernanceError(RuntimeError):
    pass


class RulesetClient(Protocol):
    def default_branch(self) -> str: ...

    def list_rulesets(self) -> list[dict[str, Any]]: ...

    def create_ruleset(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def update_ruleset(self, ruleset_id: int, payload: dict[str, Any]) -> dict[str, Any]: ...


def build_ruleset_payload(default_branch: str, required_approvals: int = 0) -> dict[str, Any]:
    return {
        "name": RULESET_NAME,
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {
            "ref_name": {
                "include": ["~DEFAULT_BRANCH"],
                "exclude": [],
            }
        },
        "rules": [
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {
                "type": "pull_request",
                "parameters": {
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_approving_review_count": required_approvals,
                    "required_review_thread_resolution": False,
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": True,
                    "required_status_checks": [{"context": "test"}],
                },
            },
        ],
    }


def configure_governance(
    client: RulesetClient,
    *,
    dry_run: bool = False,
    default_branch: str | None = None,
    required_approvals: int = 0,
) -> tuple[dict[str, Any], str]:
    branch = default_branch or client.default_branch()
    payload = build_ruleset_payload(branch, required_approvals)
    if dry_run:
        return payload, "dry-run"
    existing = [item for item in client.list_rulesets() if item.get("name") == RULESET_NAME]
    if not existing:
        client.create_ruleset(payload)
        return payload, "created"
    client.update_ruleset(int(existing[0]["id"]), payload)
    return payload, "updated"


class GitHubRulesetClient:
    def __init__(
        self, token: str, repository: str, api_url: str = "https://api.github.com"
    ) -> None:
        if "/" not in repository:
            raise GovernanceError("--repo must be owner/name")
        self._token = token
        self._repository = repository
        self._api_url = api_url.rstrip("/")

    def _request(self, method: str, path: str, data: dict[str, Any] | None = None) -> Any:
        body = json.dumps(data).encode() if data is not None else None
        request = urllib.request.Request(
            f"{self._api_url}/repos/{self._repository}{path}",
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read().decode() or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise GovernanceError(f"GitHub API {method} {path}: {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise GovernanceError(f"GitHub API {method} {path}: {exc.reason}") from exc

    def default_branch(self) -> str:
        repository = self._request("GET", "")
        branch = repository.get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise GovernanceError("GitHub repository response has no default_branch")
        return branch

    def list_rulesets(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/rulesets")
        if not isinstance(payload, list):
            raise GovernanceError("GitHub rulesets response is not a list")
        return payload

    def create_ruleset(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/rulesets", payload)

    def update_ruleset(self, ruleset_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", f"/rulesets/{ruleset_id}", payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--token-env", default=DEFAULT_TOKEN_ENV)
    parser.add_argument("--api-url", default=os.getenv("GITHUB_API_URL", "https://api.github.com"))
    parser.add_argument("--default-branch", default=None)
    parser.add_argument("--required-approvals", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    token = os.getenv(args.token_env, "").strip()
    if not token and not args.dry_run:
        print(f"ERROR: set {args.token_env} to a repository-admin token", flush=True)
        return 2

    if args.dry_run and not token:
        payload = build_ruleset_payload(args.default_branch or "main", args.required_approvals)
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print("dry-run: no API calls made", flush=True)
        return 0

    client = GitHubRulesetClient(token, args.repo, args.api_url)
    try:
        payload, action = configure_governance(
            client,
            dry_run=args.dry_run,
            default_branch=args.default_branch,
            required_approvals=args.required_approvals,
        )
    except GovernanceError as exc:
        print(f"ERROR: {exc}", flush=True)
        return 1
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"ruleset {action}: {RULESET_NAME}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
