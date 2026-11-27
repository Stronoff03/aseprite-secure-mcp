"""Aseprite MCP server (stdio, JSON-RPC 2.0, newline-delimited).

Standard library only - nothing is downloaded or imported from third parties.
Drives the locally installed Aseprite in batch mode through its own Lua API.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import guide  # noqa: E402
import tools  # noqa: E402

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "aseprite-mcp", "version": tools.SERVER_VERSION}


def _log(msg):
    try:
        sys.stderr.write(f"[aseprite-mcp] {msg}\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass


def _send(obj):
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = sys.stdout.buffer
    out.write(data + b"\n")
    out.flush()


def _result(mid, result):
    _send({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid, code, message):
    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})


def _call_tool(params):
    name = params.get("name")
    args = params.get("arguments")
    try:
        content = tools.call(name, args)
        return {"content": content, "isError": False}
    except tools.ToolError as e:
        return {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
    except Exception as e:  # noqa: BLE001
        _log("unexpected error in %s:\n%s" % (name, traceback.format_exc()))
        return {"content": [{"type": "text", "text": f"Error: internal server error ({type(e).__name__}: {e})"}],
                "isError": True}


def handle(msg):
    if not isinstance(msg, dict):
        return
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    is_request = "id" in msg and method is not None
    if method is None:
        return  # a response to something we never asked; ignore
    if method == "initialize":
        want = params.get("protocolVersion")
        proto = want if want in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        _result(mid, {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
            "instructions": guide.INSTRUCTIONS,
        })
    elif method == "ping":
        _result(mid, {})
    elif method == "tools/list":
        _result(mid, {"tools": tools.list_tools()})
    elif method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            _error(mid, -32602, "tools/call needs params.name")
        else:
            _result(mid, _call_tool(params))
    elif method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates", "prompts/list": "prompts"}[method]
        _result(mid, {key: []})
    elif is_request:
        _error(mid, -32601, f"method not found: {method}")
    # notifications (initialized, cancelled, ...) need no reply


def main():
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline()
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            _error(None, -32700, "parse error")
            continue
        try:
            if isinstance(msg, list):
                for m in msg:
                    handle(m)
            else:
                handle(msg)
        except Exception:  # noqa: BLE001
            _log("fatal handler error:\n" + traceback.format_exc())
            if isinstance(msg, dict) and "id" in msg:
                _error(msg.get("id"), -32603, "internal error")


if __name__ == "__main__":
    main()
