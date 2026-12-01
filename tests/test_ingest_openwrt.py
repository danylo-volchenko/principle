"""CLI ingest integration for OpenWrt repositories (package graph, no clang)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT

FIXTURE = ROOT / "tests" / "fixtures" / "openwrt_mini"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "principle", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )


class OpenWrtIngestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db = str(Path(cls._tmp.name) / "openwrt.db")
        cls.proc = _run("--db", cls.db, "--json", "ingest", "--repo", str(FIXTURE))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_ingest_summary(self) -> None:
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        payload = json.loads(self.proc.stdout)
        self.assertEqual(payload["openwrt_packages"], 9)
        self.assertEqual(payload["openwrt_dep_edges"], 13)
        self.assertEqual(payload["translation_units"], 0)
        self.assertIn("openwrt_mini", payload["openwrt"])
        self.assertEqual(payload["openwrt"]["openwrt_mini"]["files_scanned"], 6)

    def test_status_has_workspace_and_schema(self) -> None:
        proc = _run("--db", self.db, "--json", "status")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["meta"]["schema_version"], "1")
        self.assertEqual(payload["meta"]["workspace"], "tests/fixtures/openwrt_mini")
        self.assertEqual(payload["stats"]["kinds"]["package"], 11)

    def test_deps_query_uses_package_graph(self) -> None:
        proc = _run("--db", self.db, "--json", "deps", "demo-tools")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["found"])
        names = {item["node"]["name"] for item in payload["results"]}
        self.assertIn("libbaz", names)


if __name__ == "__main__":
    unittest.main()
