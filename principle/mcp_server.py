"""MCP server: newline-delimited JSON-RPC 2.0 over stdio (SPEC section 6).

The server is read-only, logs only to stderr and caps every tool response at
1 MB. All payloads are canonical JSON so output is deterministic.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .abi import diff as abi_diff
from .abi import snapshot as abi_snapshot
from .model import canonical_json
from .query import QueryEngine

PROTOCOL_VERSION = "2024-11-05"
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_BASELINE_BYTES = 10 * 1024 * 1024
SERVER_NAME = "principle"


class InvalidParams(Exception):
    """Raised when a tools/call argument fails validation."""


class ToolError(Exception):
    """Raised when a validated tool call fails at runtime."""


def _log(message: str) -> None:
    print(f"principle mcp: {message}", file=sys.stderr, flush=True)


# -- argument helpers -----------------------------------------------------
def _string(args: dict[str, Any], key: str, *, required: bool = True, default: str | None = None) -> str:
    value = args.get(key, default)
    if value is None:
        if required:
            raise InvalidParams(f"missing required string argument: {key}")
        return ""
    if not isinstance(value, str):
        raise InvalidParams(f"argument {key!r} must be a string")
    return value


def _integer(
    args: dict[str, Any],
    key: str,
    *,
    default: int,
    minimum: int = 0,
    maximum: int = 100000,
) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidParams(f"argument {key!r} must be an integer")
    if value < minimum or value > maximum:
        raise InvalidParams(f"argument {key!r} must be between {minimum} and {maximum}")
    return value


def _boolean(args: dict[str, Any], key: str, *, default: bool = False) -> bool:
    value = args.get(key, default)
    if not isinstance(value, bool):
        raise InvalidParams(f"argument {key!r} must be a boolean")
    return value


# -- tool implementations -------------------------------------------------
def _search_symbols(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    query = _string(args, "query")
    kind = args.get("kind")
    if kind is not None and not isinstance(kind, str):
        raise InvalidParams("argument 'kind' must be a string")
    limit = _integer(args, "limit", default=20, minimum=1, maximum=200)
    rows = engine.resolve(query, kinds=[kind] if kind else None)
    return {"query": query, "kind": kind, "count": len(rows), "symbols": rows[:limit]}


def _get_definition(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    symbol = _string(args, "symbol")
    result = engine.definition(symbol)
    if result is None:
        return {"symbol": symbol, "found": False}
    return {"symbol": symbol, "found": True, **result}


def _find_references(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    symbol = _string(args, "symbol")
    limit = _integer(args, "limit", default=100, minimum=1, maximum=2000)
    rows = engine.references(symbol, limit=limit)
    return {"symbol": symbol, "count": len(rows), "references": rows}


def _impact_analysis(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    symbol = _string(args, "symbol")
    depth = _integer(args, "depth", default=2, minimum=1, maximum=10)
    limit = _integer(args, "limit", default=200, minimum=1, maximum=2000)
    return engine.impact(symbol, depth=depth, limit=limit)


def _package_dependencies(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    package = _string(args, "package")
    reverse = _boolean(args, "reverse", default=False)
    depth = _integer(args, "depth", default=3, minimum=1, maximum=10)
    return engine.deps(package, reverse=reverse, depth=depth)


def _context_pack(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    symbol = args.get("symbol")
    task = args.get("task")
    if symbol is not None and not isinstance(symbol, str):
        raise InvalidParams("argument 'symbol' must be a string")
    if task is not None and not isinstance(task, str):
        raise InvalidParams("argument 'task' must be a string")
    if not symbol and not task:
        raise InvalidParams("context_pack requires 'symbol' or 'task'")
    budget = _integer(args, "budget", default=4000, minimum=1, maximum=200000)
    return engine.context(symbol=symbol or None, task=task or None, budget=budget)


def _abi_diff_tool(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    baseline_path = _string(args, "baseline")
    repo = args.get("repo")
    if repo is not None and not isinstance(repo, str):
        raise InvalidParams("argument 'repo' must be a string")
    path = Path(baseline_path)
    try:
        stat = path.stat()
        if not path.is_file():
            raise ToolError(f"baseline is not a regular file: {baseline_path}")
        if stat.st_size > MAX_BASELINE_BYTES:
            raise ToolError(
                f"baseline exceeds {MAX_BASELINE_BYTES} bytes: {baseline_path}"
            )
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except ToolError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolError(f"cannot read baseline: {exc}") from exc
    if not isinstance(baseline, dict):
        raise ToolError("baseline is not a JSON object")
    current = abi_snapshot(engine.db, repo=repo)
    return abi_diff(baseline, current, repo=repo)


def _graph_stats(engine: QueryEngine, args: dict[str, Any]) -> dict[str, Any]:
    return engine.stats()


Tools = dict[str, Callable[[QueryEngine, dict[str, Any]], dict[str, Any]]]

TOOL_FUNCS: Tools = {
    "search_symbols": _search_symbols,
    "get_definition": _get_definition,
    "find_references": _find_references,
    "impact_analysis": _impact_analysis,
    "package_dependencies": _package_dependencies,
    "context_pack": _context_pack,
    "abi_diff": _abi_diff_tool,
    "graph_stats": _graph_stats,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_symbols",
        "description": "Full-text search for symbols, files and packages.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "search text"},
                "kind": {"type": "string", "description": "optional kind filter"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_definition",
        "description": "Resolve a symbol to its definition location.",
        "inputSchema": {
            "type": "object",
            "properties": {"symbol": {"type": "string", "description": "symbol name, qname or id"}},
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_references",
        "description": "List incoming calls and references with call sites.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 100},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "impact_analysis",
        "description": "Reverse transitive impact grouped by graph distance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "depth": {"type": "integer", "minimum": 1, "maximum": 10, "default": 2},
                "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    },
    {
        "name": "package_dependencies",
        "description": "Package dependency closure, optionally reverse.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "package": {"type": "string"},
                "reverse": {"type": "boolean", "default": False},
                "depth": {"type": "integer", "minimum": 1, "maximum": 10, "default": 3},
            },
            "required": ["package"],
            "additionalProperties": False,
        },
    },
    {
        "name": "context_pack",
        "description": "Token-bounded context pack seeded by symbol or task keywords.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "task": {"type": "string"},
                "budget": {"type": "integer", "minimum": 1, "maximum": 200000, "default": 4000},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "abi_diff",
        "description": "Compare the current ABI layout against a baseline snapshot file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "baseline": {"type": "string", "description": "path to an ABI snapshot JSON"},
                "repo": {"type": "string", "description": "optional repo filter"},
            },
            "required": ["baseline"],
            "additionalProperties": False,
        },
    },
    {
        "name": "graph_stats",
        "description": "Node/edge counts, per-kind totals and the graph hash.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    tool["name"]: tool["inputSchema"]["properties"] for tool in TOOLS
}


# -- envelope helpers -----------------------------------------------------
def _result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": code, "message": message},
    }


def _content(payload: dict[str, Any]) -> list[dict[str, Any]]:
    text = canonical_json(payload)
    encoded = text.encode("utf-8")
    if len(encoded) > MAX_RESPONSE_BYTES:
        marker = "\n...[truncated: response exceeds 1 MB]"
        budget = MAX_RESPONSE_BYTES - len(marker.encode("utf-8"))
        text = encoded[:budget].decode("utf-8", errors="ignore") + marker
    return [{"type": "text", "text": text}]


def _tool_envelope(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {"content": _content(payload), "isError": is_error}


def _call_tool(engine: QueryEngine, params: Any) -> dict[str, Any]:
    if not isinstance(params, dict):
        raise InvalidParams("tools/call params must be an object")
    name = params.get("name")
    if not isinstance(name, str):
        raise InvalidParams("tools/call requires a string 'name'")
    args = params.get("arguments", {})
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise InvalidParams("tools/call 'arguments' must be an object")
    func = TOOL_FUNCS.get(name)
    if func is None:
        raise InvalidParams(f"unknown tool: {name}")
    allowed = TOOL_SCHEMAS.get(name, {})
    unknown = sorted(set(args) - set(allowed))
    if unknown:
        raise InvalidParams(f"unknown argument(s) for {name}: {', '.join(unknown)}")
    try:
        payload = func(engine, args)
    except InvalidParams:
        raise
    except ToolError as exc:
        return _tool_envelope({"error": str(exc)}, is_error=True)
    except (ValueError, KeyError, TypeError) as exc:
        return _tool_envelope({"error": f"{type(exc).__name__}: {exc}"}, is_error=True)
    return _tool_envelope(payload)


def _handle(engine: QueryEngine, message: Any) -> dict[str, Any] | None:
    """Handle one decoded JSON-RPC message; return a response or None."""

    if not isinstance(message, dict):
        return _error(None, -32600, "invalid request")
    msg_id = message.get("id")
    is_notification = "id" not in message
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return _error(msg_id, -32600, "invalid request")
    params = message.get("params", {})

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        client_version = params.get("protocolVersion") if isinstance(params, dict) else None
        version = client_version if isinstance(client_version, str) and client_version else PROTOCOL_VERSION
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
        }
        return None if is_notification else _result(msg_id, result)
    if method == "ping":
        return None if is_notification else _result(msg_id, {})
    if method == "tools/list":
        return None if is_notification else _result(msg_id, {"tools": TOOLS})
    if method == "tools/call":
        try:
            envelope = _call_tool(engine, params)
        except InvalidParams as exc:
            return None if is_notification else _error(msg_id, -32602, str(exc))
        return None if is_notification else _result(msg_id, envelope)
    return None if is_notification else _error(msg_id, -32601, f"unknown method: {method}")


def serve(engine: QueryEngine, stdin=None, stdout=None) -> int:
    """Serve newline-delimited JSON-RPC until EOF; returns 0."""

    input_stream = stdin if stdin is not None else sys.stdin
    output_stream = stdout if stdout is not None else sys.stdout
    _log(f"serving stdio (protocol {PROTOCOL_VERSION})")
    for raw in input_stream:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            response: dict[str, Any] | None = _error(None, -32700, "parse error")
        else:
            try:
                response = _handle(engine, message)
            except Exception as exc:  # noqa: BLE001 - keep the server alive
                _log(f"internal error: {type(exc).__name__}: {exc}")
                msg_id = message.get("id") if isinstance(message, dict) else None
                response = _error(msg_id, -32603, "internal error")
        if response is None:
            continue
        output_stream.write(canonical_json(response) + "\n")
        output_stream.flush()
    return 0
