"""Minimal stdio MCP server exposing GreenGate verification tools.

The server uses newline-delimited JSON-RPC 2.0, which is what MCP clients use
for stdio transport. It is intentionally small and dependency-free so agents
can call the verifier without installing another SDK.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from greengate import __version__
from greengate.pr_verify import verify_pull_request
from greengate.predicate import build_statement, statement_digest
from greengate.verifier import verify_patch

PROTOCOL_VERSION = "2024-11-05"


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "greengate_verify_patch",
            "description": (
                "Run GreenGate counterfactual verification on a patch against a "
                "clean repository: baseline fail, patched pass, negative control, "
                "test integrity. Returns allow/block/inconclusive plus predicate."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repo_path": {"type": "string"},
                    "patch": {"type": "string"},
                    "test_command": {"type": "string"},
                    "runs": {"type": "integer", "minimum": 1, "maximum": 10},
                    "negative_runs": {"type": "integer", "minimum": 1, "maximum": 10},
                    "allow_test_changes": {"type": "boolean"},
                },
                "required": ["repo_path", "patch", "test_command"],
            },
        },
        {
            "name": "greengate_verify_pr",
            "description": (
                "Verify an existing GitHub pull request against its base commit. "
                "Optionally publish a GreenGate / verification Check Run."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "repository": {"type": "string"},
                    "pull_request": {"type": "integer"},
                    "test_command": {"type": "string"},
                    "runs": {"type": "integer", "minimum": 1, "maximum": 10},
                    "negative_runs": {"type": "integer", "minimum": 1, "maximum": 10},
                    "allow_test_changes": {"type": "boolean"},
                    "write_check": {"type": "boolean"},
                    "public_url": {"type": "string"},
                },
                "required": ["repository", "pull_request", "test_command"],
            },
        },
    ]


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "greengate_verify_patch":
        repo_dir = Path(str(arguments["repo_path"])).expanduser().resolve()
        if not repo_dir.is_dir():
            raise ValueError(f"repo_path not found: {repo_dir}")
        result = verify_patch(
            repo_dir,
            str(arguments["patch"]),
            str(arguments["test_command"]),
            runs=int(arguments.get("runs", 3)),
            negative_runs=int(arguments.get("negative_runs", 1)),
            allow_test_changes=bool(arguments.get("allow_test_changes", False)),
        )
        statement = build_statement(repo_dir, result)
        return {
            "verification": result.to_dict(),
            "predicate": statement,
            "predicate_digest": statement_digest(statement),
        }
    if name == "greengate_verify_pr":
        from greengate.github import client_for_repository

        repository = str(arguments["repository"])
        client = client_for_repository(repository)
        data = verify_pull_request(
            int(arguments["pull_request"]),
            str(arguments["test_command"]),
            repository=repository,
            client=client,
            runs=int(arguments.get("runs", 3)),
            negative_runs=int(arguments.get("negative_runs", 1)),
            allow_test_changes=bool(arguments.get("allow_test_changes", False)),
        )
        if arguments.get("write_check"):
            verdict = data["verification"]["verdict"]
            conclusion = {
                "allow": "success",
                "block": "failure",
            }.get(verdict, "action_required")
            public_url = str(arguments.get("public_url") or "").rstrip("/")
            data["check"] = client.upsert_check_run(
                head_sha=data["pull_request"]["head_sha"],
                name="GreenGate / verification",
                conclusion=conclusion,
                title="Counterfactual PR verification",
                summary="; ".join(data["verification"]["reasons"])[:1000],
                details_url=f"{public_url}/#pr/{arguments['pull_request']}" if public_url else None,
            )
        return data
    raise ValueError(f"unknown tool: {name}")


def handle_message(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    request_id = message.get("id")
    if request_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "greengate", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": _tool_definitions()},
        }
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        try:
            payload = _call_tool(name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": payload,
                    "isError": False,
                },
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": f"{type(exc).__name__}: {exc}",
                        }
                    ],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def serve_stdio(
    input_stream: TextIO | None = None,
    output_stream: TextIO | None = None,
) -> int:
    source = input_stream or sys.stdin
    target = output_stream or sys.stdout
    for line in source:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            target.write(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"parse error: {exc}"},
                    }
                )
                + "\n"
            )
            target.flush()
            continue
        if not isinstance(message, dict):
            continue
        response = handle_message(message)
        if response is None:
            continue
        target.write(json.dumps(response, ensure_ascii=False) + "\n")
        target.flush()
    return 0
