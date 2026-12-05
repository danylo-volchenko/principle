"""MCP server tests: initialize, tools/list, every tool and error codes."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests.support import ROOT, FixtureIngestCase

TOOL_NAMES = {
    "search_symbols",
    "get_definition",
    "find_references",
    "impact_analysis",
    "package_dependencies",
    "context_pack",
    "abi_diff",
    "graph_stats",
}


def _spawn(db_path: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "principle", "--db", str(db_path), "mcp"],
        cwd=str(ROOT),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def _send(proc: subprocess.Popen, message: dict) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def _recv(proc: subprocess.Popen) -> dict:
    assert proc.stdout is not None
    line = proc.stdout.readline()
    if not line:
        stderr = proc.stderr.read() if proc.stderr else ""
        raise AssertionError(f"server closed unexpectedly: {stderr}")
    return json.loads(line)


def _request(proc: subprocess.Popen, msg_id, method: str, params=None) -> dict:
    message = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        message["params"] = params
    _send(proc, message)
    return _recv(proc)


class MCPTest(FixtureIngestCase):
    @contextlib.contextmanager
    def server(self):
        proc = _spawn(self.db_path)
        try:
            yield proc
        finally:
            if proc.stdin is not None:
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
        response = _request(
            proc,
            "init",
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        return response

    def test_initialize(self) -> None:
        with self.server() as proc:
            response = self.initialize(proc)
            result = response["result"]
            self.assertEqual(result["protocolVersion"], "2024-11-05")
            self.assertIn("tools", result["capabilities"])
            self.assertEqual(result["serverInfo"]["name"], "principle")
            ping = _request(proc, "p", "ping")
            self.assertEqual(ping["result"], {})

    def test_accepts_client_protocol_version(self) -> None:
        with self.server() as proc:
            response = _request(
                proc,
                "init",
                "initialize",
                {"protocolVersion": "2025-06-18", "capabilities": {}},
            )
            self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")

    def test_tools_list(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(proc, 1, "tools/list", {})
            tools = response["result"]["tools"]
            self.assertEqual({tool["name"] for tool in tools}, TOOL_NAMES)
            for tool in tools:
                self.assertEqual(tool["inputSchema"]["type"], "object")
                self.assertIn("description", tool)

    def test_call_every_tool(self) -> None:
        baseline = Path(self._tmp.name) / "baseline.json"
        baseline.write_text(
            json.dumps({"schema": "principle.abi/1", "repos": [], "records": {}}),
            encoding="utf-8",
        )
        calls = [
            ("search_symbols", {"query": "core_add"}),
            ("get_definition", {"symbol": "core_add"}),
            ("find_references", {"symbol": "core_add"}),
            ("impact_analysis", {"symbol": "core_scale", "depth": 2}),
            ("package_dependencies", {"package": "no_such_package"}),
            ("context_pack", {"symbol": "core_add", "budget": 500}),
            ("abi_diff", {"baseline": str(baseline)}),
            ("graph_stats", {}),
        ]
        with self.server() as proc:
            self.initialize(proc)
            for index, (name, arguments) in enumerate(calls):
                response = _request(
                    proc,
                    index,
                    "tools/call",
                    {"name": name, "arguments": arguments},
                )
                self.assertNotIn("error", response, response)
                result = response["result"]
                self.assertFalse(result["isError"])
                self.assertEqual(result["content"][0]["type"], "text")
                payload = json.loads(result["content"][0]["text"])
                self.assertIsInstance(payload, dict)
                if name == "get_definition":
                    self.assertEqual(payload["definition_file"], "src/core.cpp")
                if name == "find_references":
                    self.assertGreaterEqual(payload["count"], 2)
                if name == "graph_stats":
                    self.assertGreater(payload["nodes"], 0)

    def test_tool_error_is_flagged(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(
                proc,
                1,
                "tools/call",
                {"name": "abi_diff", "arguments": {"baseline": "/nonexistent/baseline.json"}},
            )
            self.assertTrue(response["result"]["isError"])
            payload = json.loads(response["result"]["content"][0]["text"])
            self.assertIn("error", payload)

    def test_error_codes(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            unknown = _request(proc, 1, "no/such/method", {})
            self.assertEqual(unknown["error"]["code"], -32601)
            invalid = _request(proc, 2, "tools/call", {"arguments": {}})
            self.assertEqual(invalid["error"]["code"], -32602)
            unknown_tool = _request(proc, 3, "tools/call", {"name": "no_such_tool", "arguments": {}})
            self.assertEqual(unknown_tool["error"]["code"], -32602)
            extra = _request(
                proc,
                4,
                "tools/call",
                {"name": "graph_stats", "arguments": {"bogus": 1}},
            )
            self.assertEqual(extra["error"]["code"], -32602)
            assert proc.stdin is not None
            proc.stdin.write("{not json\n")
            proc.stdin.flush()
            parse_error = _recv(proc)
            self.assertEqual(parse_error["error"]["code"], -32700)

    def test_runtime_error_is_not_invalid_params(self) -> None:
        with self.server() as proc:
            self.initialize(proc)
            response = _request(
                proc,
                1,
                "tools/call",
                {"name": "abi_diff", "arguments": {"baseline": self._tmp.name}},
            )
            self.assertNotIn("error", response)
            self.assertTrue(response["result"]["isError"])


class MCPContentTest(unittest.TestCase):
    def test_oversized_payload_is_truncated_not_replaced(self) -> None:
        from principle.mcp_server import MAX_RESPONSE_BYTES, _content

        payload = {"blob": "x" * (MAX_RESPONSE_BYTES + 100)}
        text = _content(payload)[0]["text"]
        self.assertTrue(text.startswith("{"))
        self.assertIn("truncated", text)
        self.assertLessEqual(len(text.encode("utf-8")), MAX_RESPONSE_BYTES)


if __name__ == "__main__":
    unittest.main()
