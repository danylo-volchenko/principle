"""CLI contract tests: JSON output and exit codes."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import FIXTURE, REPOS, ROOT, build_fixture


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "principle", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )


class CLITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        build_fixture()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = str(Path(cls._tmp.name) / "cli.db")
        argv = ["--db", cls.db, "--json", "ingest"]
        for repo in REPOS:
            argv.extend(["--repo", str(repo)])
        argv.extend(["--jobs", "4"])
        proc = run_cli(*argv)
        if proc.returncode != 0:
            raise AssertionError(proc.stderr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_help(self) -> None:
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("usage:", proc.stdout)

    def test_ingest_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "second.db")
            argv = ["--db", db, "--json", "ingest"]
            for repo in REPOS:
                argv.extend(["--repo", str(repo)])
            proc = run_cli(*argv)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertGreater(payload["symbols"], 0)
            self.assertEqual(len(payload["graph_hash"]), 64)

    def test_init_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "empty.db")
            proc = run_cli("--db", db, "--json", "init", "--workspace", tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["schema_version"], "1")
            self.assertTrue(Path(db).is_file())

    def test_init_refuses_to_rewrite_nonempty_graph(self) -> None:
        proc = run_cli("--db", self.db, "init", "--workspace", "/tmp")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--force", proc.stderr)
        proc = run_cli("--db", self.db, "init", "--workspace", "/tmp", "--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_graph_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "graph.html"
            proc = run_cli("--db", self.db, "graph", "--html", "--out", str(out), "--limit", "10")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            page = out.read_text(encoding="utf-8")
            self.assertIn("PRINCIPLE", page)
            self.assertIn("window.__PRINCIPLE_DATA__", page)
            self.assertIn("core", page)
            self.assertNotIn("cdn.", page)

    def test_graph_requires_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = run_cli("--db", self.db, "graph", "--out", str(Path(tmp) / "g.html"))
            self.assertEqual(proc.returncode, 2)

    def test_status_json(self) -> None:
        proc = run_cli("--db", self.db, "--json", "status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIn("stats", payload)
        self.assertGreater(payload["stats"]["nodes"], 0)

    def test_search_json(self) -> None:
        proc = run_cli("--db", self.db, "--json", "search", "core_add")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(any(item["name"] == "core_add" for item in payload))

    def test_def_json(self) -> None:
        proc = run_cli("--db", self.db, "--json", "def", "core_add")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["file"], "src/core.cpp")
        self.assertEqual(payload["line"], 10)
        self.assertEqual(payload["repo"], "core")

    def test_def_unresolved_exit_1(self) -> None:
        proc = run_cli("--db", self.db, "--json", "def", "definitely_missing_symbol")
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["error"], "unresolved")

    def test_usage_error_exit_2(self) -> None:
        proc = run_cli("bogus-command")
        self.assertEqual(proc.returncode, 2)

    def test_callers_json(self) -> None:
        proc = run_cli("--db", self.db, "--json", "callers", "core_add")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(any(row["node"] and row["node"]["qname"] == "app:main" for row in payload))

    def test_fixture_has_three_repos(self) -> None:
        self.assertEqual([p.name for p in REPOS], ["core", "gen", "app"])
        self.assertTrue((FIXTURE / "app" / "build" / "compile_commands.json").is_file())


if __name__ == "__main__":
    unittest.main()
