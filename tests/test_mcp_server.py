from __future__ import annotations

import io
import json

from greengate.mcp_server import handle_message, serve_stdio


def test_initialize_and_tools_list():
    init = handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["protocolVersion"]
    assert init["result"]["serverInfo"]["name"] == "greengate"
    listed = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in listed["result"]["tools"]}
    assert names == {"greengate_verify_patch", "greengate_verify_pr"}


def test_unknown_tool_is_an_error():
    response = handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "nope", "arguments": {}},
        }
    )
    assert response["result"]["isError"] is True


def test_stdio_newline_protocol():
    source = io.StringIO(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        + "\n"
    )
    target = io.StringIO()
    assert serve_stdio(source, target) == 0
    lines = [json.loads(line) for line in target.getvalue().splitlines()]
    assert lines[0]["id"] == 1
    assert lines[1]["result"]["tools"]
