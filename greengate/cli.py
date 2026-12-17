"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from dotenv import load_dotenv

from greengate import __version__


def _serve(args: argparse.Namespace) -> int:
    from dataclasses import replace

    import uvicorn

    from greengate.app import Settings, create_app
    from greengate.store import RunStore

    settings = Settings.from_env()
    settings = replace(
        settings,
        webhook_secret=args.webhook_secret or settings.webhook_secret,
        db_path=Path(args.db) if args.db else settings.db_path,
        host=args.host or settings.host,
        port=args.port or settings.port,
    )
    if settings.host not in {"127.0.0.1", "localhost", "::1"} and not settings.api_token:
        print(
            "greengate: refusing to bind a non-loopback host without GREENGATE_API_TOKEN",
            file=sys.stderr,
        )
        return 2
    app = create_app(settings, RunStore(settings.db_path))
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    return 0


def _doctor(args: argparse.Namespace) -> int:
    from greengate.github import (
        installation_permissions,
        load_app_credentials,
        token_for_repository,
    )
    from greengate.sandbox import docker_available

    checks: list[dict[str, object]] = []
    webhook_secret = (os.getenv("GREENGATE_WEBHOOK_SECRET") or "").strip()
    checks.append(
        {
            "name": "webhook_secret",
            "ok": bool(webhook_secret) and webhook_secret.lower() not in {"change-me", "changeme"},
            "hint": "set a non-placeholder GREENGATE_WEBHOOK_SECRET",
        }
    )
    has_token = bool(
        (os.getenv("GREENGATE_GITHUB_TOKEN") or "").strip()
        or (os.getenv("GITHUB_TOKEN") or "").strip()
    )
    checks.append(
        {
            "name": "github_credentials",
            "ok": has_token or load_app_credentials() is not None,
            "hint": "set GREENGATE_GITHUB_TOKEN or GitHub App credentials",
        }
    )
    backend = (os.getenv("GREENGATE_AGENT_BACKEND") or "codex").strip()
    exe = {
        "claude-code": "claude",
        "codex": "codex",
        "cursor-agent": "cursor-agent",
        "deepseek-harness": "dsh",
    }.get(backend)
    agent_command = (os.getenv("GREENGATE_AGENT_COMMAND") or "").strip()
    explicit_agent = bool(agent_command) and (
        Path(agent_command).is_file() or bool(shutil.which(agent_command))
    )
    checks.append(
        {
            "name": f"agent:{backend}",
            "ok": bool(explicit_agent or (exe and shutil.which(exe))),
            "hint": f"install {exe or backend} and make sure it is logged in",
        }
    )
    checks.append(
        {
            "name": "docker",
            "ok": docker_available(),
            "hint": "required when GREENGATE_SANDBOX_POLICY=required",
        }
    )
    if args.repo:
        permissions = None
        try:
            permissions = installation_permissions(args.repo)
        except Exception as exc:  # noqa: BLE001
            checks.append(
                {
                    "name": f"github_repo:{args.repo}",
                    "ok": False,
                    "hint": f"cannot inspect installation: {type(exc).__name__}: {exc}",
                }
            )
        if permissions is not None:
            missing = [
                name
                for name in ("contents", "pull_requests", "checks")
                if permissions.get(name) != "write"
            ]
            checks.append(
                {
                    "name": f"github_permissions:{args.repo}",
                    "ok": not missing,
                    "hint": (
                        "missing write: " + ", ".join(missing)
                        if missing
                        else "contents/pull_requests/checks write ready"
                    ),
                }
            )
        elif permissions is None:
            try:
                token_for_repository(args.repo)
                checks.append(
                    {
                        "name": f"github_repo:{args.repo}",
                        "ok": True,
                        "hint": (
                            "token can access repository; verify checks/pull_requests "
                            "scope manually"
                        ),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                checks.append(
                    {
                        "name": f"github_repo:{args.repo}",
                        "ok": False,
                        "hint": f"repository access failed: {type(exc).__name__}: {exc}",
                    }
                )
    checks.append(
        {
            "name": "test_command",
            "ok": bool((os.getenv("GREENGATE_TEST_COMMAND") or "").strip()),
            "hint": "set GREENGATE_TEST_COMMAND to gate patches",
        }
    )
    ok = all(bool(item["ok"]) for item in checks)
    if args.json_output:
        print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
    else:
        for item in checks:
            mark = "OK  " if item["ok"] else "FAIL"
            print(f"[{mark}] {item['name']}: {item['hint'] if not item['ok'] else 'ready'}")
    return 0 if ok else 2


def _demo(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from greengate.classify import classify_failure
    from greengate.evidence import build_evidence
    from greengate.models import WorkflowFailure
    from greengate.store import RunStore

    db = Path(args.db or ".greengate/demo.sqlite3")
    store = RunStore(db)
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    samples = [
        (
            "tests",
            "FAILED tests/test_checkout.py::test_payment - AssertionError: expected 200, got 500",
            "pr_opened",
            "https://github.com/acme/demo/pull/42",
            "allow",
        ),
        (
            "lint",
            "ruff check .\nE501 Line too long (101 > 100)\nFound 1 error.",
            "approval_required",
            None,
            "review",
        ),
        (
            "deps",
            "npm ERR! code ERESOLVE\nERESOLVE unable to resolve dependency tree",
            "rerun_requested",
            None,
            "pending",
        ),
        (
            "build",
            "ModuleNotFoundError: No module named 'pandas'",
            "budget_exceeded",
            None,
            "pending",
        ),
    ]
    for index, (job, logs, status, pr_url, policy) in enumerate(samples, start=1):
        failure = WorkflowFailure(
            repository="acme/demo",
            workflow_name="CI",
            workflow_run_id=9000 + index,
            run_url=f"https://github.com/acme/demo/actions/runs/{9000 + index}",
            branch="main",
            sha="0123456789abcdef0123456789abcdef01234567",
            conclusion="failure",
            event="push",
            actor="alice",
            received_at=now,
        )
        assessment = classify_failure(logs, conclusion="failure", job_name=job)
        record = store.create_run(failure, assessment=assessment)
        if policy == "review":
            patch_text = (
                "diff --git a/Dockerfile b/Dockerfile\n"
                "new file mode 100644\n--- /dev/null\n+++ b/Dockerfile\n"
                "@@ -0,0 +1 @@\n+FROM scratch\n"
            )
            changed_files = ["Dockerfile"]
        elif policy != "pending":
            patch_text = (
                "diff --git a/hello.txt b/hello.txt\n"
                "new file mode 100644\n--- /dev/null\n+++ b/hello.txt\n"
                "@@ -0,0 +1 @@\n+hello\n"
            )
            changed_files = ["hello.txt"]
        else:
            patch_text = ""
            changed_files = []
        evidence = build_evidence(
            failure,
            assessment,
            log_text=logs,
            agent_backend="codex",
            agent_model="auto",
            sandbox_mode="local" if args.local else "docker",
            patch=patch_text.encode(),
            changed_files=changed_files,
            test_command="uv run pytest -q",
            test_status="passed" if policy != "pending" else "not_run",
            policy_verdict=policy,
            approval="pending" if status == "approval_required" else "not_required",
            duration_ms=12400,
            draft_pr_url=pr_url,
            metadata={"tokens_used": 8123} if policy != "pending" else {},
        )
        store.update_assessment(record.id, assessment, evidence=evidence.to_dict(), status=status)
        store.add_event(record.id, "received", f"{failure.workflow_name} failed on main")
        store.add_event(
            record.id, "classified", f"{assessment.failure_class.value}: {assessment.summary}"
        )
        store.add_event(
            record.id, "agent_finished", "codex completed", detail={"tokens_used": 8123}
        )
        if patch_text:
            store.set_patch(record.id, patch_text)
        if status == "approval_required":
            store.set_approval(record.id, approval_status="pending")
            store.add_event(record.id, "approval_required", "high-risk path requires approval")
        if pr_url:
            store.add_event(record.id, "pr_opened", f"Draft PR created: {pr_url}")
    print(f"demo database: {db}")
    print(f"run: uv run greengate serve --db {db} --port {args.port}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    from greengate.verify import verify_evidence

    try:
        evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"greengate: could not read evidence: {exc}", file=sys.stderr)
        return 1
    if not isinstance(evidence, dict):
        print("greengate: evidence JSON must be an object", file=sys.stderr)
        return 1

    patch_text: str | None = None
    if args.patch is not None:
        try:
            patch_text = Path(args.patch).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            print(f"greengate: could not read patch: {exc}", file=sys.stderr)
            return 1

    result = verify_evidence(evidence, patch_text=patch_text)
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "valid" if result["ok"] else "invalid"
        print(f"evidence: {status}")
        print(f"digest: {result['digest']}")
        print(f"stored_digest: {result['stored_digest'] or 'none'}")
        print(f"patch_sha256_matches: {str(result['patch_sha256_matches']).lower()}")
        for error in result["errors"]:
            print(f"error: {error}")
    return 0 if result["ok"] else 2


def _verify_patch(args: argparse.Namespace) -> int:
    from greengate.verifier import verify_patch

    patch_path = Path(args.patch)
    repo_dir = Path(args.repo)
    try:
        patch_text = patch_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"greengate: could not read patch: {exc}", file=sys.stderr)
        return 1
    if not repo_dir.is_dir():
        print(f"greengate: repo not found: {repo_dir}", file=sys.stderr)
        return 1
    result = verify_patch(
        repo_dir,
        patch_text,
        args.test_command,
        runs=args.runs,
        negative_runs=args.negative_runs,
        allow_test_changes=args.allow_test_changes,
    )
    payload = result.to_dict()
    predicate_path = None
    predicate_digest = None
    if args.predicate_out:
        from greengate.predicate import build_statement, statement_digest

        statement = build_statement(repo_dir, result)
        predicate_digest = statement_digest(statement)
        predicate_path = Path(args.predicate_out)
        predicate_path.write_text(
            json.dumps(statement, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        payload["predicate"] = statement
        payload["predicate_digest"] = predicate_digest
    if args.json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"verdict: {result.verdict}")
        print(f"patch_sha256: {result.patch_sha256}")
        print(
            f"runs: {len(result.baseline)} baseline, {len(result.patched)} patched, "
            f"{len(result.negative)} negative"
        )
        for reason in result.reasons:
            print(f"reason: {reason}")
        if result.test_files_changed:
            print("test_files_changed: " + ", ".join(result.test_files_changed))
        if predicate_path is not None:
            print(f"predicate: {predicate_path}")
            print(f"predicate_digest: {predicate_digest}")
    return 0 if result.allowed else 2


def _sign_predicate(args: argparse.Namespace) -> int:
    from greengate.signing import SigningError, sign_statement_file

    try:
        result = sign_statement_file(
            Path(args.statement),
            Path(args.bundle),
            cosign=args.cosign,
            key=args.key,
        )
    except SigningError as exc:
        print(f"greengate: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _eval(args: argparse.Namespace) -> int:
    from greengate.eval import build_eval
    from greengate.store import RunStore

    db = Path(args.db or os.getenv("GREENGATE_DB", ".greengate/greengate.sqlite3"))
    summary = build_eval(RunStore(db), days=args.days)
    if args.json_output:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        totals = summary["totals"]
        print(f"runs: {totals['runs']}")
        print(f"verified allow: {totals['verified_allow']}")
        print(f"verified block: {totals['verified_block']}")
        print(f"acceptance rate: {totals['acceptance_rate']:.1%}")
        print(f"test integrity violations: {totals['test_integrity_violations']}")
        print(f"tokens: {totals['tokens']}")
        print(f"cost: ${totals['cost_usd']:.4f}")
    return 0


def _export_corpus(args: argparse.Namespace) -> int:
    from greengate.eval import export_corpus
    from greengate.store import RunStore

    db = Path(args.db or os.getenv("GREENGATE_DB", ".greengate/greengate.sqlite3"))
    count = export_corpus(RunStore(db), Path(args.out), days=args.days)
    print(f"exported {count} rows to {args.out}")
    return 0


def _verify_predicate(args: argparse.Namespace) -> int:
    from greengate.signing import SigningError, verify_statement_file

    try:
        valid = verify_statement_file(
            Path(args.statement),
            Path(args.bundle),
            cosign=args.cosign,
            certificate_identity=args.identity,
            certificate_oidc_issuer=args.issuer,
        )
    except SigningError as exc:
        print(f"greengate: {exc}", file=sys.stderr)
        return 1
    print("predicate: valid" if valid else "predicate: invalid")
    return 0 if valid else 2


def _mcp(_args: argparse.Namespace) -> int:
    from greengate.mcp_server import serve_stdio

    return serve_stdio()


def _verify_pr(args: argparse.Namespace) -> int:
    from greengate.github import client_for_repository
    from greengate.pr_verify import verify_pull_request

    client = client_for_repository(args.repo)
    data = verify_pull_request(
        args.pr,
        args.test_command,
        repository=args.repo,
        client=client,
        runs=args.runs,
        negative_runs=args.negative_runs,
        allow_test_changes=args.allow_test_changes,
    )
    verdict = data["verification"]["verdict"]
    if args.check:
        conclusion = (
            "success"
            if verdict == "allow"
            else "failure"
            if verdict == "block"
            else "action_required"
        )
        details_url = f"{args.public_url.rstrip('/')}/#run/{args.pr}" if args.public_url else None
        data["check"] = client.upsert_check_run(
            head_sha=data["pull_request"]["head_sha"],
            name="GreenGate / verification",
            conclusion=conclusion,
            title="Counterfactual PR verification",
            summary="; ".join(data["verification"]["reasons"])[:1000],
            details_url=details_url,
        )
    if args.json_output:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"pr: {data['pull_request']['html_url']}")
        print(f"verdict: {verdict}")
        for reason in data["verification"]["reasons"]:
            print(f"reason: {reason}")
        print(f"predicate_digest: {data['predicate_digest']}")
    return 0 if verdict == "allow" else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="greengate")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the GreenGate API and dashboard")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--db", default=None)
    serve.add_argument("--webhook-secret", default=None)
    serve.set_defaults(func=_serve)

    doctor = sub.add_parser("doctor", help="check GreenGate configuration and dependencies")
    doctor.add_argument("--json", dest="json_output", action="store_true")
    doctor.add_argument("--repo", default=None, help="owner/repo to check App permissions")
    doctor.set_defaults(func=_doctor)

    demo = sub.add_parser("demo", help="seed a demo database for the dashboard")
    demo.add_argument("--db", default=None)
    demo.add_argument("--port", type=int, default=8790)
    demo.add_argument("--local", action="store_true", help="label evidence as local sandbox")
    demo.set_defaults(func=_demo)

    verify = sub.add_parser("verify", help="verify an exported evidence bundle offline")
    verify.add_argument("--evidence", required=True, help="path to exported evidence JSON")
    verify.add_argument("--patch", default=None, help="path to patch text to verify")
    verify.add_argument("--json", dest="json_output", action="store_true")
    verify.set_defaults(func=_verify)

    verify_patch = sub.add_parser(
        "verify-patch",
        help="adversarial counterfactual verification of a patch against a clean repo",
    )
    verify_patch.add_argument("--repo", required=True, help="clean git repo at base commit")
    verify_patch.add_argument("--patch", required=True, help="path to patch file")
    verify_patch.add_argument("--test-command", required=True)
    verify_patch.add_argument("--runs", type=int, default=3)
    verify_patch.add_argument("--negative-runs", type=int, default=1)
    verify_patch.add_argument("--allow-test-changes", action="store_true")
    verify_patch.add_argument(
        "--predicate-out", default=None, help="write an in-toto statement JSON here"
    )
    verify_patch.add_argument("--json", dest="json_output", action="store_true")
    verify_patch.set_defaults(func=_verify_patch)

    verify_pr = sub.add_parser(
        "verify-pr",
        help="counterfactual verification of an existing GitHub pull request",
    )
    verify_pr.add_argument("--repo", required=True)
    verify_pr.add_argument("--pr", type=int, required=True)
    verify_pr.add_argument("--test-command", required=True)
    verify_pr.add_argument("--runs", type=int, default=3)
    verify_pr.add_argument("--negative-runs", type=int, default=1)
    verify_pr.add_argument("--allow-test-changes", action="store_true")
    verify_pr.add_argument("--check", action="store_true", help="write a GitHub Check Run")
    verify_pr.add_argument("--public-url", default=None)
    verify_pr.add_argument("--json", dest="json_output", action="store_true")
    verify_pr.set_defaults(func=_verify_pr)

    sign_predicate = sub.add_parser(
        "sign-predicate",
        help="sign an in-toto statement with cosign (trusted job only)",
    )
    sign_predicate.add_argument("--statement", required=True)
    sign_predicate.add_argument("--bundle", required=True)
    sign_predicate.add_argument("--cosign", default="cosign")
    sign_predicate.add_argument("--key", default=None, help="offline key path; omit for keyless")
    sign_predicate.set_defaults(func=_sign_predicate)

    eval_cmd = sub.add_parser("eval", help="show verification outcome metrics")
    eval_cmd.add_argument("--db", default=None)
    eval_cmd.add_argument("--days", type=int, default=30)
    eval_cmd.add_argument("--json", dest="json_output", action="store_true")
    eval_cmd.set_defaults(func=_eval)

    verify_predicate = sub.add_parser(
        "verify-predicate",
        help="verify a cosign-signed in-toto statement bundle",
    )
    verify_predicate.add_argument("--statement", required=True)
    verify_predicate.add_argument("--bundle", required=True)
    verify_predicate.add_argument("--cosign", default="cosign")
    verify_predicate.add_argument("--identity", default=None)
    verify_predicate.add_argument("--issuer", default=None)
    verify_predicate.set_defaults(func=_verify_predicate)

    corpus = sub.add_parser("export-corpus", help="export opt-in repair corpus JSONL")
    corpus.add_argument("--db", default=None)
    corpus.add_argument("--out", required=True)
    corpus.add_argument("--days", type=int, default=30)
    corpus.set_defaults(func=_export_corpus)

    mcp = sub.add_parser("mcp", help="run the GreenGate stdio MCP server")
    mcp.set_defaults(func=_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"greengate: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
