"""Query engine tests: refs, impact, deps, path and context packing."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from principle.db import GraphDB
from principle.model import make_edge, make_node
from principle.query import QueryEngine, estimate_tokens
from tests.support import FIXTURE, ROOT, FixtureIngestCase

ROOTS = {
    "core": FIXTURE / "core",
    "gen": FIXTURE / "gen",
    "app": FIXTURE / "app",
}


class QueryTest(FixtureIngestCase):
    def engine(self) -> tuple[GraphDB, QueryEngine]:
        db = self.open_db()
        return db, QueryEngine(db, roots=ROOTS)

    def test_references_include_edge_location(self) -> None:
        db, engine = self.engine()
        try:
            rows = engine.references("core_add")
            qnames = {row["node"]["qname"] for row in rows if row["node"]}
            self.assertIn("app:::main", qnames)
            edges = [row["edge"] for row in rows if row["node"] and row["node"]["qname"] == "app:::main"]
            self.assertTrue(edges)
            self.assertEqual(edges[0]["file"], "src/main.cpp")
            self.assertEqual(edges[0]["line"], 6)
        finally:
            db.close()

    def test_callers_and_callees(self) -> None:
        db, engine = self.engine()
        try:
            callers = {row["node"]["qname"] for row in engine.callers("core_scale") if row["node"]}
            self.assertEqual(callers, {"core:::core_add"})
            callees = {row["node"]["qname"] for row in engine.callees("core_add") if row["node"]}
            self.assertIn("core:::core_scale", callees)
        finally:
            db.close()

    def test_impact_is_transitive_and_grouped(self) -> None:
        db, engine = self.engine()
        try:
            payload = engine.impact("core_scale", depth=2)
            distances = {(item["node"]["qname"], item["distance"]) for item in payload["results"]}
            self.assertIn(("core:::core_add", 1), distances)
            self.assertIn(("app:::main", 2), distances)
            self.assertEqual(payload["total"], len(payload["results"]))
            ordered = [item["distance"] for item in payload["results"]]
            self.assertEqual(ordered, sorted(ordered))
            via = [item for item in payload["results"] if item["node"]["qname"] == "core:::core_add"][0]
            self.assertIn(via["via"]["kind"], {"CALLS", "REFERENCES"})
        finally:
            db.close()

    def test_impact_unresolved_is_empty(self) -> None:
        db, engine = self.engine()
        try:
            self.assertEqual(engine.impact("no_such_symbol")["results"], [])
            self.assertEqual(engine.resolve("no_such_symbol"), [])
        finally:
            db.close()

    def test_deps_reverse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = GraphDB(Path(tmp) / "deps.db").open()
            try:
                nodes = {}
                for name in ("leaf", "middle", "root"):
                    node = make_node(
                        "package",
                        name,
                        f"openwrt:package:{name}",
                        "openwrt",
                        file=f"package/{name}/Makefile",
                    )
                    nodes[name] = node
                    db.upsert_node(node)
                db.upsert_edge(
                    make_edge(
                        nodes["middle"].id,
                        nodes["leaf"].id,
                        "DEPENDS_ON",
                        repo="openwrt",
                        file="package/middle/Makefile",
                        line=3,
                        attrs={"condition": "PACKAGE_leaf"},
                    )
                )
                db.upsert_edge(
                    make_edge(
                        nodes["root"].id,
                        nodes["middle"].id,
                        "DEPENDS_ON",
                        repo="openwrt",
                        file="package/root/Makefile",
                        line=4,
                    )
                )
                db.commit()
                engine = QueryEngine(db)
                forward = engine.deps("leaf", reverse=False, depth=2)
                self.assertEqual([item["node"]["name"] for item in forward["results"]], [])
                reverse = engine.deps("leaf", reverse=True, depth=2)
                by_name = {item["node"]["name"]: item for item in reverse["results"]}
                self.assertEqual(by_name["middle"]["distance"], 1)
                self.assertEqual(by_name["middle"]["conditions"], ["PACKAGE_leaf"])
                self.assertEqual(by_name["root"]["distance"], 2)
            finally:
                db.close()

    def test_path_between_repos(self) -> None:
        db, engine = self.engine()
        try:
            payload = engine.path("app:::main", "core:::core_scale")
            self.assertTrue(payload["found"])
            qnames = [node["qname"] for node in payload["nodes"]]
            self.assertEqual(qnames[0], "app:::main")
            self.assertEqual(qnames[-1], "core:::core_scale")
            self.assertGreaterEqual(len(payload["edges"]), 2)
            missing = engine.path("app:::main", "definitely_absent")
            self.assertFalse(missing["found"])
        finally:
            db.close()

    def test_context_budget_and_baseline(self) -> None:
        db, engine = self.engine()
        try:
            payload = engine.context(symbol="core_add", budget=200)
            self.assertTrue(payload["seeds"])
            self.assertLessEqual(payload["estimated_tokens"], 200)
            self.assertTrue(payload["snippets"])
            self.assertTrue(payload["files"])
            for snippet in payload["snippets"]:
                self.assertNotIn(str(FIXTURE), snippet["file"])
                self.assertLessEqual(estimate_tokens(snippet["text"]), payload["estimated_tokens"])
            self.assertGreater(payload["baseline_tokens"], 0)
            self.assertLessEqual(len(payload["baseline_files"]), 8)
        finally:
            db.close()

    def test_context_task_seeds(self) -> None:
        db, engine = self.engine()
        try:
            payload = engine.context(task="core_add helper config", budget=4000)
            self.assertTrue(payload["seeds"])
            files = {item["path"] for item in payload["files"]}
            self.assertIn("src/core.cpp", files)
            self.assertGreater(len(payload["symbols"]), 0)
        finally:
            db.close()

    def test_cli_exit_codes(self) -> None:
        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(
                [sys.executable, "-m", "principle", "--db", str(self.db_path), "--json", *args],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )

        self.assertEqual(run("impact", "missing_symbol").returncode, 1)
        self.assertEqual(run("deps", "missing_package").returncode, 1)
        self.assertEqual(run("context").returncode, 2)
        self.assertEqual(run("context", "--symbol", "core_add", "--budget", "200").returncode, 0)
        payload = json.loads(run("path", "app:::main", "core:::core_scale").stdout)
        self.assertTrue(payload["found"])
        absent = str(Path(self.db_path).parent / "absent.db")
        proc = subprocess.run(
            [sys.executable, "-m", "principle", "--db", absent, "search", "x"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no database", proc.stderr)

    def test_json_after_subcommand(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "principle",
                "--db",
                str(self.db_path),
                "impact",
                "core_scale",
                "--json",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["results"])

    def test_context_db_in_tmp_with_workspace(self) -> None:
        self.assertTrue(str(self.db_path).startswith("/tmp") or "tmp" in str(self.db_path))
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "principle",
                "--db",
                str(self.db_path),
                "--json",
                "context",
                "--symbol",
                "core_add",
                "--budget",
                "300",
                "--workspace",
                str(FIXTURE),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertGreater(payload["estimated_tokens"], 0)
        self.assertGreater(payload["baseline_tokens"], 0)
        self.assertLessEqual(payload["estimated_tokens"], 300)

    def test_context_relative_workspace_meta_without_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "relative.db"
            ingest = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "principle",
                    "--db",
                    str(db_path),
                    "ingest",
                    "--workspace",
                    "tests/fixtures/cmake_ws",
                    "--reset",
                    "--jobs",
                    "4",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(ingest.returncode, 0, ingest.stderr)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "principle",
                    "--db",
                    str(db_path),
                    "--json",
                    "context",
                    "--symbol",
                    "core_add",
                    "--budget",
                    "300",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertGreater(payload["estimated_tokens"], 0)
            self.assertGreater(payload["baseline_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
