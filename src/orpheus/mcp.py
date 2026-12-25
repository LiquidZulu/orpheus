"""The Model Context Protocol, for agents: JSON-RPC over `POST /mcp` of the
studio's server, or over stdin and stdout with `orpheus mcp`.

The second passes everything on to the first, so there is one studio however
many agents there are. It answers what needs no studio by itself, so that an
agent may be started before `orpheus serve` is.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from . import __version__
from .tools import INSTRUCTIONS, Tool, Tools

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def answer(message: object, tools: Tools) -> dict | None:
    """The reply to a JSON-RPC message; None if it wants none."""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        if isinstance(message, dict) and ("result" in message or "error" in message):
            return None
        return _error(None, -32600, "not a JSON-RPC request")
    if "id" not in message:
        return None  # a notification
    n, method, params = message["id"], message["method"], message.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(n, {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "orpheus", "version": __version__},
            "instructions": INSTRUCTIONS})
    if method == "ping":
        return _result(n, {})
    if method == "tools/list":
        return _result(n, {"tools": [_describe(t) for t in tools.all.values()]})
    if method == "tools/call":
        given = params.get("arguments") or {}
        if params.get("name") not in tools.all or not isinstance(given, dict):
            return _error(n, -32602, f"no tool called {params.get('name')!r}")
        try:
            text, failed = tools.call(params["name"], given), False
        except Exception as e:  # for the agent to read, and do better
            text, failed = str(e.args[0] if isinstance(e, KeyError) and e.args else e) or repr(e), True
        return _result(n, {"content": [{"type": "text", "text": text}], "isError": failed})
    return _error(n, -32601, f"no method called {method!r}")


def _describe(t: Tool) -> dict:
    return {"name": t.name, "description": t.about,
            "inputSchema": {"type": "object", "properties": t.inputs, "required": list(t.required),
                            "additionalProperties": False},
            "annotations": {"readOnlyHint": t.reads, "destructiveHint": t.destroys, "openWorldHint": False}}


def _result(n: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": n, "result": result}


def _error(n: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": n, "error": {"code": code, "message": message}}


def bridge(port: int) -> None:
    """`orpheus mcp`: a line in, a line out."""
    from .drafts import Drafts
    from .pages import Pages
    from .scheduler import Scheduler
    tools = Tools(Scheduler(), Drafts(), Pages())  # only to say what there is
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = _error(None, -32700, "not JSON")
        else:
            here = not isinstance(message, dict) or message.get("method") != "tools/call"
            reply = answer(message, tools) if here else _pass_on(message, port)
        if reply is not None:
            print(json.dumps(reply), flush=True)


def _pass_on(message: dict, port: int) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/mcp", json.dumps(message).encode(),
        {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=600) as reply:
            return json.load(reply)
    except (urllib.error.URLError, OSError, ValueError) as e:
        gone = isinstance(getattr(e, "reason", e), ConnectionRefusedError)
        text = (f"The studio is not running on port {port}. Ask the person to start it with "
                "`orpheus serve`, then try again." if gone else f"the studio did not answer: {e}")
        return _result(message.get("id"), {"content": [{"type": "text", "text": text}], "isError": True})
