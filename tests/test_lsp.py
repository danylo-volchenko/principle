"""LSP server tests: framing, definition, references, hover, UTF-16 positions."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from principle.db import GraphDB
from principle.model import make_edge, make_node, make_symbol
from tests.support import FIXTURE, ROOT, FixtureIngestCase

CORE_ADD_URI = (FIXTURE / "core" / "src" / "core.cpp").as_uri()
MAIN_URI = (FIXTURE / "app" / "src" / "main.cpp").as_uri()


def _spawn(db_path: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "principle", "--db", str(db_path), "lsp"],
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _send(proc: subprocess.Popen, message: dict) -> None:
    assert proc.stdin is not None
    body = json.dumps(message, separators=(",", ":")).encode("utf-8")
    proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
    proc.stdin.flush()


def _recv(proc: subprocess.Popen) -> dict:
    assert proc.stdout is not None
    headers: dict[str, str] = {}
    while True:
        line = proc.stdout.readline()
        if not line:
            stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
            raise AssertionError(f"server closed unexpectedly: {stderr}")
        if line in (b"\r\n", b"\n"):
            break
        name, _, value = line.decode("ascii", "replace").partition(":")
        headers[name.strip().lower()] = value.strip()
    length = int(headers["content-length"])
    body = proc.stdout.read(length)
    return json.loads(body.decode("utf-8"))


def _request(proc: subprocess.Popen, msg_id, method: str, params=None) -> dict:
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    _send(proc, message)
    return _recv(proc)


def _position(uri: str, line: int, character: int) -> dict:
    return {"textDocument": {"uri": uri}, "position": {"line": line, "character": character}}


class LSPTest(FixtureIngestCase):
    @contextlib.contextmanager
    def server(self, db_path: Path | None = None):
        proc = _spawn(db_path or self.db_path)
        try:
            yield proc
        finally:
            if proc.stdin is not None:
                with contextlib.suppress(OSError):
                    proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()

    def initialize(self, proc: subprocess.Popen) -> dict:
        response = _request(proc, 1, "initialize", {"capabilities": {}, "rootUri": None})
        _send(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})
        return response

    def test_initialize_capabilities(self) -> None:
        with self.server() as proc:
            result = self.initialize(proc)["result"]
            capabilities = result["capabilities"]
            self.assertTrue(capabilities["definitionProvider"])
            self.assertTrue(capabilities["referencesProvider"])
            self.assertTrue(capabilities["hoverProvider"])
            self.assertTrue(capabilities["workspaceSymbolProvider"])
            self.assertEqual(result["serverInfo"]["name"], "principle")

    def test_definition_from_app_main_to_core_symbol(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(proc, 2, "textDocument/definition", _position(MAIN_URI, 5, 12))
            locations = response["result"]
            self.assertTrue(locations)
            location = locations[0]
            self.assertTrue(location["uri"].endswith("/core/src/core.cpp"))
            self.assertEqual(location["range"]["start"]["line"], 9)
            self.assertEqual(location["range"]["start"]["character"], 4)

    def test_references_include_declaration(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            without = _request(
                proc,
                2,
                "textDocument/references",
                {**_position(CORE_ADD_URI, 9, 4), "context": {"includeDeclaration": False}},
            )["result"]
            self.assertGreaterEqual(len(without), 2)
            with_declaration = _request(
                proc,
                3,
                "textDocument/references",
                {**_position(CORE_ADD_URI, 9, 4), "context": {"includeDeclaration": True}},
            )["result"]
            self.assertGreater(len(with_declaration), len(without))
            declaration = [
                item
                for item in with_declaration
                if item["uri"].endswith("/core/src/core.cpp")
                and item["range"]["start"] == {"line": 9, "character": 4}
            ]
            self.assertTrue(declaration)

    def test_hover_markdown(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(proc, 2, "textDocument/hover", _position(CORE_ADD_URI, 9, 4))
            contents = response["result"]["contents"]
            self.assertEqual(contents["kind"], "markdown")
            self.assertIn("function", contents["value"])
            self.assertIn("core", contents["value"])
            self.assertIn("calls", contents["value"])

    def test_workspace_symbol(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(proc, 2, "workspace/symbol", {"query": "core"})
            symbols = response["result"]
            self.assertTrue(symbols)
            names = {symbol["name"] for symbol in symbols}
            self.assertIn("core_add", names)
            for symbol in symbols:
                self.assertIn("location", symbol)

    def test_workspace_symbol_empty_query(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(proc, 2, "workspace/symbol", {"query": ""})
            symbols = response["result"]
            self.assertTrue(symbols)
            names = {symbol["name"] for symbol in symbols}
            self.assertIn("core_add", names)

    def test_shutdown_and_exit(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            shutdown = _request(proc, 2, "shutdown", None)
            self.assertIsNone(shutdown["result"])
            _send(proc, {"jsonrpc": "2.0", "method": "exit"})
            self.assertEqual(proc.wait(timeout=10), 0)

    def test_request_after_shutdown_is_invalid(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            _request(proc, 2, "shutdown", None)
            response = _request(proc, 3, "textDocument/definition", _position(CORE_ADD_URI, 9, 4))
            self.assertEqual(response["error"]["code"], -32600)
            _send(proc, {"jsonrpc": "2.0", "method": "exit"})
            self.assertEqual(proc.wait(timeout=10), 0)

    def test_malformed_body_gets_parse_error_and_server_survives(self) -> None:
        with self.server() as proc:
            assert proc.stdin is not None
            body = b"{not json"
            proc.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
            proc.stdin.flush()
            response = _recv(proc)
            self.assertEqual(response["error"]["code"], -32700)
            initialized = self.initialize(proc)
            self.assertIn("capabilities", initialized["result"])

    def test_oversized_content_length_is_rejected(self) -> None:
        with self.server() as proc:
            assert proc.stdin is not None
            proc.stdin.write(b"Content-Length: 5000000\r\n\r\n")
            proc.stdin.flush()
            response = _recv(proc)
            self.assertEqual(response["error"]["code"], -32700)
            self.assertIn("exceeds", response["error"]["message"])

    def test_exit_without_shutdown_returns_nonzero(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            _send(proc, {"jsonrpc": "2.0", "method": "exit"})
            self.assertNotEqual(proc.wait(timeout=10), 0)

    def test_non_ascii_utf16_position(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            line0 = "/* Δ */ int wide_canary(int x);"
            (root / "src" / "uni.cpp").write_text(line0 + "\n", encoding="utf-8")
            char_index = line0.index("wide_canary")
            byte_col = len(line0[:char_index].encode("utf-8")) + 1
            utf16_char = len(line0[:char_index])
            self.assertNotEqual(byte_col - 1, utf16_char)

            db_path = root / "uni.db"
            db = GraphDB(db_path).open()
            try:
                db.set_meta("schema_version", "1")
                db.set_meta("workspace", str(root))
                repo = make_node("repo", "uni", "repo:uni", "uni", attrs={"path": "."})
                file_node = make_node(
                    "file",
                    "src/uni.cpp",
                    "uni:src/uni.cpp",
                    "uni",
                    file="src/uni.cpp",
                    lang="cpp",
                )
                symbol = make_symbol(
                    "uni",
                    "uni:wide_canary",
                    "wide_canary",
                    "src/uni.cpp",
                    line=1,
                    col=byte_col,
                    lang="cpp",
                    attrs={
                        "symbol_kind": "function",
                        "is_definition": True,
                        "signature": "int wide_canary(int)",
                    },
                )
                for node in (repo, file_node, symbol):
                    db.upsert_node(node)
                db.upsert_edge(
                    make_edge(
                        file_node.id,
                        symbol.id,
                        "DEFINES",
                        repo="uni",
                        file="src/uni.cpp",
                        line=1,
                        col=byte_col,
                    )
                )
                db.commit()
            finally:
                db.close()

            with self.server(db_path) as proc:
                self.initialize(proc)
                response = _request(
                    proc,
                    2,
                    "textDocument/definition",
                    _position((root / "src" / "uni.cpp").as_uri(), 0, utf16_char),
                )
                locations = response["result"]
                self.assertTrue(locations)
                start = locations[0]["range"]["start"]
                self.assertEqual(start["line"], 0)
                self.assertEqual(start["character"], utf16_char)


if __name__ == "__main__":
    unittest.main()
