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
    app = create_app(settings, RunStore(settings.db_path))
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    return 0


def _doctor(_args: argparse.Namespace) -> int:
    from greengate.github import load_app_credentials
    from greengate.sandbox import docker_available

    checks: list[dict[str, object]] = []
    checks.append(
        {
            "name": "webhook_secret",
            "ok": bool((os.getenv("GREENGATE_WEBHOOK_SECRET") or "").strip()),
            "hint": "set GREENGATE_WEBHOOK_SECRET",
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
    checks.append(
        {
            "name": f"agent:{backend}",
            "ok": bool(exe and shutil.which(exe)),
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
    checks.append(
        {
            "name": "test_command",
            "ok": bool((os.getenv("GREENGATE_TEST_COMMAND") or "").strip()),
            "hint": "set GREENGATE_TEST_COMMAND to gate patches",
        }
    )
    ok = all(bool(item["ok"]) for item in checks)
    if _args.json_output:
        print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
    else:
        for item in checks:
            mark = "OK  " if item["ok"] else "FAIL"
            print(f"[{mark}] {item['name']}: {item['hint'] if not item['ok'] else 'ready'}")
    return 0 if ok else 2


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
    doctor.set_defaults(func=_doctor)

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
