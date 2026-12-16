"""Command-line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from greengate import __version__


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from greengate.app import Settings, create_app
    from greengate.store import RunStore

    settings = Settings.from_env()
    settings = Settings(
        webhook_secret=args.webhook_secret or settings.webhook_secret,
        db_path=Path(args.db) if args.db else settings.db_path,
        host=args.host or settings.host,
        port=args.port or settings.port,
    )
    app = create_app(settings, RunStore(settings.db_path))
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    return 0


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
