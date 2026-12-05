"""LSP subset over stdio with Content-Length framing (SPEC section 7).

Positions cross the wire as UTF-16 code units while clang reports byte
columns; every conversion is derived from the on-disk file text. The server
is read-only and never emits workspace edits.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import __version__
from .model import Node, canonical_json
from .query import QueryEngine

SERVER_NAME = "principle"
WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

SYMBOL_KINDS = {
    "function": 12,
    "method": 6,
    "constructor": 9,
    "destructor": 9,
    "class": 5,
    "struct": 23,
    "union": 23,
    "enum": 10,
    "enum_member": 22,
    "variable": 13,
    "field": 8,
    "namespace": 3,
    "template_function": 12,
    "template_class": 5,
    "typedef": 5,
}
DEFAULT_SYMBOL_KIND = 13
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024


def _log(message: str) -> None:
    print(f"principle lsp: {message}", file=sys.stderr, flush=True)


# -- UTF-16 <-> byte conversion ------------------------------------------
def utf16_units(text: str) -> int:
    """Number of UTF-16 code units in ``text``."""

    return sum(2 if ord(char) > 0xFFFF else 1 for char in text)


def byte_col_to_utf16(line_text: str, col: int | None) -> int:
    """Convert a clang 1-based byte column to a 0-based UTF-16 character."""

    byte_offset = max(0, (col or 1) - 1)
    prefix = line_text.encode("utf-8")[:byte_offset]
    return utf16_units(prefix.decode("utf-8", errors="ignore"))


def utf16_to_char_index(line_text: str, character: int) -> int:
    """Convert a 0-based UTF-16 character offset to a Python string index."""

    if character <= 0:
        return 0
    units = 0
    for index, char in enumerate(line_text):
        if units >= character:
            return index
        units += 2 if ord(char) > 0xFFFF else 1
    return len(line_text)


def utf16_to_byte_col(line_text: str, character: int) -> int:
    """Convert a 0-based UTF-16 character offset to a 1-based byte column."""

    index = utf16_to_char_index(line_text, character)
    return len(line_text[:index].encode("utf-8")) + 1


# -- workspace helpers ----------------------------------------------------
def _roots(engine: QueryEngine) -> dict[str, Path]:
    return engine._repo_roots()


def _repo_relative(engine: QueryEngine, uri: str) -> tuple[str, str, str] | None:
    """Map a ``file:`` URI to ``(repo, relpath, text)`` when readable."""

    parsed = urlsplit(uri)
    if parsed.scheme != "file":
        return None
    target = Path(unquote(parsed.path)).resolve()
    for repo, root in sorted(_roots(engine).items()):
        try:
            relpath = target.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        text = engine._read_file(repo, relpath)
        if text is not None:
            return repo, relpath, text
        return None
    return None


def _uri_for(engine: QueryEngine, repo: str, relpath: str) -> str | None:
    root = _roots(engine).get(repo)
    if root is None:
        return None
    return (root / relpath).resolve().as_uri()


def _line_text(text: str, line0: int) -> str:
    lines = text.splitlines()
    if 0 <= line0 < len(lines):
        return lines[line0]
    return ""


def _symbols_in_file(engine: QueryEngine, repo: str, relpath: str) -> list[Node]:
    assert engine.db.conn is not None
    rows = engine.db.conn.execute(
        "SELECT * FROM nodes WHERE kind='symbol' AND repo=? AND file=? "
        "ORDER BY line,col,qname,id",
        (repo, relpath),
    ).fetchall()
    return [engine.db._node(row) for row in rows]


def _word_at(line_text: str, character: int) -> str | None:
    index = utf16_to_char_index(line_text, character)
    for match in WORD_RE.finditer(line_text):
        if match.start() <= index <= match.end():
            return match.group(0)
    return None


def _target(engine: QueryEngine, uri: str, line0: int, character: int) -> tuple[Node, str, str, str] | None:
    """Resolve the symbol under a position to ``(node, repo, relpath, text)``."""

    location = _repo_relative(engine, uri)
    if location is None:
        return None
    repo, relpath, text = location
    line_text = _line_text(text, line0)
    line1 = line0 + 1
    word = _word_at(line_text, character)
    if word:
        candidates = [node for node in engine._resolve_nodes(word) if node.kind == "symbol"]
        if candidates:
            same = [node for node in candidates if node.repo == repo and node.file == relpath]
            pool = same or candidates
            pool.sort(key=lambda node: (0 if node.line == line1 else 1, node.col or 0, node.qname, node.id))
            return pool[0], repo, relpath, text
    byte_col = utf16_to_byte_col(line_text, character)
    containing = [
        node
        for node in _symbols_in_file(engine, repo, relpath)
        if node.line
        and node.line <= line1
        and (node.end_line is None or line1 <= node.end_line)
        and (node.line != line1 or (node.col or 1) <= byte_col)
    ]
    if containing:
        containing.sort(key=lambda node: (-(node.col or 0), node.qname, node.id))
        return containing[0], repo, relpath, text
    return None


def _location(
    engine: QueryEngine, repo: str, relpath: str, line: int | None, col: int | None, name: str
) -> dict[str, Any] | None:
    uri = _uri_for(engine, repo, relpath)
    if uri is None or not line:
        return None
    text = engine._read_file(repo, relpath)
    line_text = _line_text(text or "", line - 1)
    start = byte_col_to_utf16(line_text, col)
    end = start + utf16_units(name)
    return {
        "uri": uri,
        "range": {
            "start": {"line": line - 1, "character": start},
            "end": {"line": line - 1, "character": end},
        },
    }


def _definition_location(engine: QueryEngine, node: Node) -> dict[str, Any] | None:
    row = engine.definition(node.id)
    if row is None:
        return None
    return _location(
        engine,
        row["repo"],
        row["definition_file"],
        row["definition_line"],
        row["definition_col"],
        row["name"],
    )


def _symbol_information(engine: QueryEngine, node: Node) -> dict[str, Any] | None:
    if not node.file or not node.line:
        return None
    location = _location(engine, node.repo, node.file, node.line, node.col, node.name)
    if location is None:
        return None
    kind = str(node.attrs.get("symbol_kind") or node.kind)
    return {
        "name": node.name,
        "kind": SYMBOL_KINDS.get(kind, DEFAULT_SYMBOL_KIND),
        "location": location,
        "containerName": node.repo,
    }


def _dedupe(locations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    result: list[dict[str, Any]] = []
    for item in locations:
        key = (
            item["uri"],
            item["range"]["start"]["line"],
            item["range"]["start"]["character"],
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    result.sort(
        key=lambda item: (
            item["uri"],
            item["range"]["start"]["line"],
            item["range"]["start"]["character"],
        )
    )
    return result


# -- method handlers ------------------------------------------------------
def _position(params: Any) -> tuple[str, int, int]:
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    document = params.get("textDocument")
    position = params.get("position")
    if not isinstance(document, dict) or not isinstance(document.get("uri"), str):
        raise ValueError("textDocument.uri is required")
    if not isinstance(position, dict):
        raise ValueError("position is required")
    line = position.get("line")
    character = position.get("character")
    if isinstance(line, bool) or not isinstance(line, int) or line < 0:
        raise ValueError("position.line must be a non-negative integer")
    if isinstance(character, bool) or not isinstance(character, int) or character < 0:
        raise ValueError("position.character must be a non-negative integer")
    return document["uri"], line, character


def _handle(engine: QueryEngine, message: Any) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error(None, -32700, "parse error")
    msg_id = message.get("id")
    is_notification = "id" not in message
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return _error(msg_id, -32600, "invalid request")
    params = message.get("params", {})

    if method in {"initialized", "exit", "$/cancelRequest"}:
        return None
    if method == "shutdown":
        return None if is_notification else _result(msg_id, None)
    if method == "initialize":
        result = {
            "capabilities": {
                "definitionProvider": True,
                "referencesProvider": True,
                "hoverProvider": True,
                "workspaceSymbolProvider": True,
                "positionEncoding": "utf-16",
            },
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
        }
        return None if is_notification else _result(msg_id, result)

    if is_notification:
        return None
    try:
        if method == "textDocument/definition":
            uri, line0, character = _position(params)
            found = _target(engine, uri, line0, character)
            if found is None:
                return _result(msg_id, [])
            location = _definition_location(engine, found[0])
            return _result(msg_id, [location] if location else [])
        if method == "textDocument/references":
            uri, line0, character = _position(params)
            include_declaration = True
            context = params.get("context") if isinstance(params, dict) else None
            if isinstance(context, dict) and isinstance(context.get("includeDeclaration"), bool):
                include_declaration = context["includeDeclaration"]
            found = _target(engine, uri, line0, character)
            if found is None:
                return _result(msg_id, [])
            node, _repo, _relpath, _text = found
            locations: list[dict[str, Any]] = []
            for edge in engine.db.edges_to(node.id, ["CALLS", "REFERENCES"]):
                if not edge.file or not edge.line:
                    continue
                location = _location(
                    engine,
                    edge.repo or node.repo,
                    edge.file,
                    edge.line,
                    edge.col,
                    node.name,
                )
                if location is not None:
                    locations.append(location)
            if include_declaration:
                declaration = _definition_location(engine, node)
                if declaration is not None:
                    locations.append(declaration)
            return _result(msg_id, _dedupe(locations))
        if method == "textDocument/hover":
            uri, line0, character = _position(params)
            found = _target(engine, uri, line0, character)
            if found is None:
                return _result(msg_id, None)
            node = found[0]
            signature = node.attrs.get("signature") or node.name
            kind = str(node.attrs.get("symbol_kind") or node.kind)
            calls = len(engine.db.edges_to(node.id, ["CALLS"]))
            value = (
                f"```cpp\n{signature}\n```\n\n"
                f"**kind**: {kind}  \n"
                f"**repo**: {node.repo}  \n"
                f"**calls**: {calls}"
            )
            location = _location(engine, node.repo, node.file or "", node.line, node.col, node.name)
            result: dict[str, Any] = {"contents": {"kind": "markdown", "value": value}}
            if location is not None:
                result["range"] = location["range"]
            return _result(msg_id, result)
        if method == "workspace/symbol":
            query = params.get("query") if isinstance(params, dict) else None
            if not isinstance(query, str):
                raise ValueError("query is required")
            if query.strip():
                nodes = engine.db.search(query, limit=100)
            else:
                assert engine.db.conn is not None
                rows = engine.db.conn.execute(
                    "SELECT * FROM nodes WHERE kind='symbol' ORDER BY qname,id LIMIT 100"
                ).fetchall()
                nodes = [engine.db._node(row) for row in rows]
            symbols = [
                item
                for item in (_symbol_information(engine, node) for node in nodes if node.kind == "symbol")
                if item is not None
            ]
            return _result(msg_id, symbols)
    except ValueError as exc:
        return _error(msg_id, -32602, str(exc))
    return _error(msg_id, -32601, f"unknown method: {method}")


def _result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


# -- framing --------------------------------------------------------------
class ProtocolError(Exception):
    """Malformed framing or body; ``fatal`` means the stream cannot resync."""

    def __init__(self, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


def _read_message(stream) -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    header_bytes = 0
    while True:
        line = stream.readline(8192)
        if not line:
            return None
        header_bytes += len(line)
        if header_bytes > MAX_HEADER_BYTES:
            raise ProtocolError("header exceeds 64 KiB", fatal=True)
        if line in (b"\r\n", b"\n"):
            break
        name, _, value = line.decode("ascii", errors="replace").partition(":")
        headers[name.strip().lower()] = value.strip()
    try:
        length = int(headers.get("content-length", "0"))
    except ValueError as exc:
        raise ProtocolError("invalid Content-Length", fatal=True) from exc
    if length <= 0:
        raise ProtocolError("Content-Length must be positive", fatal=True)
    if length > MAX_MESSAGE_BYTES:
        raise ProtocolError(
            f"Content-Length exceeds {MAX_MESSAGE_BYTES} bytes", fatal=True
        )
    body = stream.read(length)
    if body is None or len(body) < length:
        return None
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid JSON body") from exc
    if not isinstance(message, dict):
        raise ProtocolError("JSON-RPC message must be an object")
    return message


def _write_message(stream, message: dict[str, Any]) -> None:
    body = canonical_json(message).encode("utf-8")
    stream.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    stream.flush()


def serve(engine: QueryEngine, stdin=None, stdout=None) -> int:
    """Serve framed JSON-RPC until ``exit`` or EOF.

    Returns 0 only when ``exit`` arrives after ``shutdown`` (LSP lifecycle).
    """

    input_stream = stdin if stdin is not None else sys.stdin.buffer
    output_stream = stdout if stdout is not None else sys.stdout.buffer
    _log(f"serving stdio ({SERVER_NAME} {__version__})")
    shutdown = False
    while True:
        try:
            message = _read_message(input_stream)
        except ProtocolError as exc:
            _write_message(output_stream, _error(None, -32700, str(exc)))
            if exc.fatal:
                return 1
            continue
        if message is None:
            break
        method = message.get("method")
        if shutdown and method != "exit":
            _write_message(output_stream, _error(message.get("id"), -32600, "server is shutting down"))
            continue
        try:
            response = _handle(engine, message)
        except Exception as exc:  # noqa: BLE001 - JSON-RPC must survive handler failures
            _log(f"internal error: {type(exc).__name__}: {exc}")
            response = _error(message.get("id"), -32603, "internal error")
        if response is not None:
            _write_message(output_stream, response)
        if method == "shutdown":
            shutdown = True
        if method == "exit":
            break
    return 0 if shutdown else 1
