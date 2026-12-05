"""HTTP viewer tests: ephemeral port, index page, JSON APIs, GET-only."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from tests.support import ROOT, FixtureIngestCase


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class HTTPTest(FixtureIngestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "principle",
                "--db",
                str(cls.db_path),
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
            ],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 15
        while True:
            try:
                with urlopen(cls.base + "/api/stats", timeout=0.5) as response:
                    response.read()
                break
            except URLError:
                if time.monotonic() > deadline:
                    cls.proc.kill()
                    stderr = cls.proc.stderr.read().decode("utf-8", "replace")
                    raise AssertionError(f"http server did not start: {stderr}")
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=10)
        if cls.proc.stderr is not None:
            cls.proc.stderr.close()
        super().tearDownClass()

    def get(self, path: str) -> tuple[int, str, str]:
        try:
            with urlopen(self.base + path, timeout=5) as response:
                return response.status, response.headers.get("Content-Type", ""), response.read().decode()
        except HTTPError as error:
            body = error.read().decode()
            content_type = error.headers.get("Content-Type", "")
            error.close()
            return error.code, content_type, body

    def test_index_page(self) -> None:
        status, content_type, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn("PRINCIPLE", body)
        self.assertIn('data-tab="overview"', body)
        self.assertIn('data-tab="explore"', body)
        self.assertIn('data-tab="graph"', body)
        self.assertNotIn('data-tab="tree"', body)
        self.assertNotIn('data-tab="callflow"', body)
        self.assertIn('role="tablist"', body)
        self.assertIn('role="tab"', body)
        self.assertIn('aria-label="Explore codebase"', body)
        for element_id in ("graph", "level-switch", "legend", "cluster-back", "color-by", "show-all", "gstatus"):
            self.assertIn(f'id="{element_id}"', body)
        self.assertIn('<label for="explore-search">Search files and symbols</label>', body)
        self.assertIn('role="listbox"', body)
        self.assertIn('aria-live="polite"', body)
        for element_id in (
            "explore-search",
            "explore-results",
            "explore-tree",
            "explore-main",
            "explore-empty",
            "explore-callers",
            "explore-callees",
            "explore-map-toggle",
            "explore-map",
        ):
            self.assertIn(f'id="{element_id}"', body)
        self.assertIn("/static/viewer.js", body)
        self.assertNotIn("cdn.", body)

    def test_standalone_export_contains_explore_shell(self) -> None:
        from principle.http_server import export_html
        from principle.query import QueryEngine

        db = self.open_db()
        try:
            body = export_html(QueryEngine(db))
        finally:
            db.close()
        self.assertIn('data-tab="overview"', body)
        self.assertIn('data-tab="explore"', body)
        self.assertIn('data-tab="graph"', body)
        self.assertNotIn('data-tab="tree"', body)
        self.assertNotIn('data-tab="callflow"', body)
        for element_id in (
            "graph",
            "level-switch",
            "legend",
            "explore-search",
            "explore-results",
            "explore-tree",
            "explore-main",
            "explore-empty",
            "explore-callers",
            "explore-callees",
            "explore-map-toggle",
            "explore-map",
        ):
            self.assertIn(f'id="{element_id}"', body)
        self.assertIn(
            "Standalone relationships are limited to data embedded in this export.",
            body,
        )

    def test_static_assets(self) -> None:
        status, content_type, body = self.get("/static/viewer.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", content_type)
        self.assertIn("use strict", body)
        status, _, body = self.get("/vendor/vis-network.min.js")
        self.assertEqual(status, 200)
        self.assertIn("vis-network", body[:200])

    def test_tree_endpoint(self) -> None:
        status, _, body = self.get("/api/tree")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("roots", payload)
        self.assertIn('"type"', body)  # leaves carry an item type for colour/annotate

    def test_tree_file_nodes_have_selectable_identity(self) -> None:
        status, _, body = self.get("/api/tree")
        self.assertEqual(status, 200)
        payload = json.loads(body)

        def flatten(node: dict) -> list[dict]:
            return [node] + [
                child
                for item in node.get("children", [])
                for child in flatten(item)
            ]

        nodes = [item for root in payload["roots"] for item in flatten(root)]
        files = [item for item in nodes if item.get("type") == "file"]
        self.assertTrue(files)
        self.assertTrue(all(item.get("id") for item in files))
        self.assertTrue(
            any(child.get("id") and child.get("leaf") for item in files for child in item["children"])
        )

    def test_clusters_endpoint(self) -> None:
        status, _, body = self.get("/api/clusters")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("clusters", payload)
        self.assertIn("edges", payload)
        repos = [c for c in payload["clusters"] if c["type"] == "repo"]
        self.assertTrue(repos)
        status, _, body = self.get("/api/clusters?path=" + repos[0]["path"])
        self.assertEqual(status, 200)
        self.assertIn("clusters", json.loads(body))

    def test_overview_endpoint(self) -> None:
        status, content_type, body = self.get("/api/overview")
        self.assertEqual(status, 200)
        self.assertIn("application/json", content_type)
        payload = json.loads(body)
        for key in ("stats", "repos", "top_symbols", "top_packages"):
            self.assertIn(key, payload)

    def test_node_endpoint(self) -> None:
        _, _, body = self.get("/api/search?q=core_add")
        node_id = json.loads(body)["symbols"][0]["id"]
        status, _, body = self.get("/api/node/" + node_id)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("callers", payload)
        self.assertIn("callees", payload)
        self.assertIn("node", payload)

    def test_node_endpoint_reports_truncated_relationships(self) -> None:
        from principle.model import Edge, Node

        db = self.open_db()
        synthetic_ids: list[str] = []
        try:
            target = db.search("core_add", kind="symbol", limit=1)[0]
            for index in range(101):
                source_id = f"symbol:review-caller-{index}"
                synthetic_ids.append(source_id)
                db.upsert_node(
                    Node(
                        id=source_id,
                        kind="symbol",
                        name=f"review_caller_{index}",
                        qname=f"review_caller_{index}",
                        repo="review",
                        file="review/callers.cpp",
                        attrs={"symbol_kind": "function"},
                    )
                )
                db.upsert_edge(
                    Edge(
                        src=source_id,
                        dst=target.id,
                        kind="CALLS",
                        repo="review",
                        file="review/callers.cpp",
                        line=index + 1,
                    )
                )
            db.commit()
            status, _, body = self.get("/api/node/" + target.id)
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(len(payload["callers"]), 100)
            self.assertTrue(payload["callers_truncated"])
            self.assertFalse(payload["callees_truncated"])
        finally:
            assert db.conn is not None
            db.conn.executemany("DELETE FROM edges WHERE src=?", [(item,) for item in synthetic_ids])
            db.conn.executemany("DELETE FROM nodes WHERE id=?", [(item,) for item in synthetic_ids])
            db.commit()
            db.close()

    def test_node_not_found(self) -> None:
        status, _, body = self.get("/api/node/symbol:deadbeef")
        self.assertEqual(status, 404)

    def test_stats(self) -> None:
        status, content_type, body = self.get("/api/stats")
        self.assertEqual(status, 200)
        self.assertIn("application/json", content_type)
        payload = json.loads(body)
        self.assertGreater(payload["nodes"], 0)
        self.assertEqual(len(payload["graph_hash"]), 64)

    def test_search(self) -> None:
        status, _, body = self.get("/api/search?q=core_add")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertGreater(payload["count"], 0)
        self.assertTrue(any(item["name"] == "core_add" for item in payload["symbols"]))

    def test_search_preserves_duplicate_helper_candidates(self) -> None:
        status, _, body = self.get("/api/search?q=helper")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        helpers = [item for item in payload["symbols"] if item["name"] == "helper"]
        self.assertGreaterEqual(len(helpers), 2)
        files = {item["file"] for item in helpers}
        self.assertGreaterEqual(len(files), 2)
        self.assertTrue(all(item.get("qname") and item.get("file") for item in helpers))

    def test_search_reports_when_result_limit_hides_candidates(self) -> None:
        from principle.model import Node

        db = self.open_db()
        synthetic_ids: list[str] = []
        try:
            for index in range(103):
                node_id = f"symbol:review-search-{index}"
                synthetic_ids.append(node_id)
                name = f"bulksearch_symbol_{index}"
                db.upsert_node(
                    Node(
                        id=node_id,
                        kind="symbol",
                        name=name,
                        qname=f"review::{name}",
                        repo="review",
                        file="review/bulksearch.cpp",
                        attrs={"symbol_kind": "function"},
                    )
                )
            db.commit()

            status, _, body = self.get("/api/search?q=bulksearch&limit=100")
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(payload["count"], 100)
            self.assertEqual(len(payload["symbols"]), 100)
            self.assertTrue(payload["truncated"])

            status, _, body = self.get("/api/search?q=bulksearch&limit=200")
            self.assertEqual(status, 200)
            payload = json.loads(body)
            self.assertEqual(payload["count"], 103)
            self.assertFalse(payload["truncated"])
        finally:
            assert db.conn is not None
            db.conn.executemany("DELETE FROM nodes_fts WHERE id=?", [(item,) for item in synthetic_ids])
            db.conn.executemany("DELETE FROM nodes WHERE id=?", [(item,) for item in synthetic_ids])
            db.commit()
            db.close()

    def test_node_endpoint_relationship_rows_include_edge_provenance(self) -> None:
        _, _, body = self.get("/api/search?q=core_add")
        node_id = json.loads(body)["symbols"][0]["id"]
        status, _, body = self.get("/api/node/" + node_id)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["callees"])
        for row in payload["callees"]:
            self.assertTrue(row["edge"].get("file"))
            self.assertIsNotNone(row["edge"].get("line"))

    def test_symbol_and_impact(self) -> None:
        _, _, body = self.get("/api/search?q=core_add")
        node_id = json.loads(body)["symbols"][0]["id"]
        status, _, body = self.get("/api/symbol/" + node_id)
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["node"]["id"], node_id)
        status, _, body = self.get(f"/api/impact/{node_id}?depth=2")
        self.assertEqual(status, 200)
        self.assertIn("results", json.loads(body))

    def test_graph_limit(self) -> None:
        status, _, body = self.get("/api/graph?limit=5")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertLessEqual(len(payload["nodes"]), 5)
        ids = {node["id"] for node in payload["nodes"]}
        for edge in payload["edges"]:
            self.assertIn(edge["src"], ids)
            self.assertIn(edge["dst"], ids)

    def test_graph_payload_preserves_edge_provenance(self) -> None:
        status, _, body = self.get("/api/graph")
        self.assertEqual(status, 200)
        edges = json.loads(body)["edges"]
        self.assertTrue(edges)
        self.assertTrue(all("file" in edge and "line" in edge for edge in edges))
        self.assertTrue(any(edge["file"] and edge["line"] is not None for edge in edges))

    def test_deps_endpoint(self) -> None:
        status, _, body = self.get("/api/deps?name=no_such_package&reverse=1&depth=2")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("results", payload)

    def test_idle_keepalive_does_not_block_other_requests(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as idle:
            idle.sendall(
                b"GET /api/stats HTTP/1.1\r\nHost: localhost\r\nConnection: keep-alive\r\n\r\n"
            )
            idle.settimeout(5)
            self.assertIn(b"200", idle.recv(65536))
            with urlopen(self.base + "/api/stats", timeout=2) as response:
                self.assertEqual(response.status, 200)

    def test_path_traversal_rejected(self) -> None:
        status, _, body = self.get("/%2e%2e/SPEC.md")
        self.assertEqual(status, 403)
        self.assertIn("traversal", json.loads(body)["error"])

    def test_get_only(self) -> None:
        request = Request(self.base + "/api/stats", method="POST", data=b"{}")
        try:
            with urlopen(request, timeout=5) as response:
                status = response.status
        except HTTPError as error:
            status = error.code
            error.close()
        self.assertEqual(status, 405)


class ViewerAssetTest(unittest.TestCase):
    def test_viewer_js_syntax(self) -> None:
        viewer = ROOT / "principle" / "static" / "viewer.js"
        self.assertTrue(viewer.is_file(), f"missing {viewer}")
        proc = subprocess.run(
            ["node", "--check", str(viewer)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_vendor_libs_present(self) -> None:
        for name in ("vis-network.min.js", "d3.min.js", "mermaid.min.js"):
            path = ROOT / "principle" / "static" / "vendor" / name
            self.assertTrue(path.is_file(), f"missing vendored lib {name}")
            self.assertGreater(path.stat().st_size, 50_000, name)


if __name__ == "__main__":
    unittest.main()
