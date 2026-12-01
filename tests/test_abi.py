"""ABI layout ingestion, snapshot and diff tests."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from principle.abi import diff, snapshot
from principle.ingest.abi import _parse
from principle.cli import main
from principle.db import GraphDB
from tests.support import ROOT, has_toolchain

V1 = ROOT / "tests" / "fixtures" / "abi_v1" / "abi"
V2 = ROOT / "tests" / "fixtures" / "abi_v2" / "abi"


def _configure(repo: Path) -> Path:
    if not has_toolchain():
        raise unittest.SkipTest("cmake/ninja/clang++ not available")
    build = repo / "build"
    compile_db = build / "compile_commands.json"
    if not compile_db.is_file():
        subprocess.run(
            [
                "cmake",
                "-S",
                str(repo),
                "-B",
                str(build),
                "-G",
                "Ninja",
                "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                "-DCMAKE_C_COMPILER=clang",
                "-DCMAKE_CXX_COMPILER=clang++",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    return compile_db


def _ingest(repo: Path, db_path: Path) -> dict:
    compile_db = _configure(repo)
    argv = [
        "--db",
        str(db_path),
        "--json",
        "ingest",
        "--repo",
        str(repo),
        "--compile-db",
        str(compile_db),
        "--abi",
        "--jobs",
        "2",
    ]
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(argv)
    if code != 0:
        raise AssertionError(f"ingest failed: {buffer.getvalue()}")
    return json.loads(buffer.getvalue().strip().splitlines()[-1])


class ABITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        base = Path(cls._tmp.name)
        cls.db_v1 = base / "v1.db"
        cls.db_v2 = base / "v2.db"
        cls.summary_v1 = _ingest(V1, cls.db_v1)
        cls.summary_v2 = _ingest(V2, cls.db_v2)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _snapshot(self, db_path: Path) -> dict:
        with GraphDB(db_path).open() as db:
            return snapshot(db)

    def test_ingest_attaches_abi(self) -> None:
        self.assertGreater(self.summary_v1["abi_records"], 0)
        with GraphDB(self.db_v1).open() as db:
            nodes = db.get_nodes_by_qname("abi:Config")
            self.assertEqual(len(nodes), 1)
            abi = nodes[0].attrs.get("abi")
            self.assertIsNotNone(abi)
            self.assertEqual(abi["sizeof"], 16)
            self.assertEqual(abi["align"], 8)
            self.assertEqual(abi["source_file"], "include/abi/config.h")
            self.assertEqual(abi["fields"][0]["name"], "a")

    def test_snapshot_is_deterministic(self) -> None:
        first = self._snapshot(self.db_v1)
        second = self._snapshot(self.db_v1)
        self.assertEqual(first, second)
        self.assertIn("abi:Config", first["records"])
        self.assertEqual(first["schema"], "principle.abi/1")

    def test_diff_detects_breaking_and_compatible(self) -> None:
        baseline = self._snapshot(self.db_v1)
        current = self._snapshot(self.db_v2)
        self.assertEqual(baseline["records"]["abi:Config"]["sizeof"], 16)
        self.assertEqual(current["records"]["abi:Config"]["sizeof"], 24)

        result = diff(baseline, current, repo="abi")
        breaking = {(item["change"], item.get("field")) for item in result["breaking"]}
        self.assertIn(("sizeof", None), breaking)
        self.assertIn(("field_offset", "b"), breaking)
        self.assertIn(("field_type", "b"), breaking)
        compatible = {(item["change"], item.get("field")) for item in result["compatible"]}
        self.assertIn(("field_added", "d"), compatible)
        self.assertEqual(result["added"], [])
        self.assertEqual(result["removed"], [])

    def test_diff_record_added_and_removed(self) -> None:
        baseline = self._snapshot(self.db_v1)
        empty = {"schema": "principle.abi/1", "generated_by": "principle", "repos": [], "records": {}}
        added = diff(empty, baseline)
        self.assertEqual(added["added"], ["abi:Config"])
        self.assertIn(
            ("record_added", "abi:Config"),
            {(item["change"], item["qname"]) for item in added["compatible"]},
        )
        removed = diff(baseline, empty)
        self.assertEqual(removed["removed"], ["abi:Config"])
        self.assertIn(
            ("record_removed", "abi:Config"),
            {(item["change"], item["qname"]) for item in removed["breaking"]},
        )

    def test_cli_snapshot_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "baseline.json"
            proc = subprocess.run(
                [
                    "python3",
                    "-m",
                    "principle",
                    "--db",
                    str(self.db_v1),
                    "--json",
                    "abi",
                    "snapshot",
                    "--out",
                    str(baseline),
                    "--repo",
                    "abi",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(baseline.is_file())

            proc = subprocess.run(
                [
                    "python3",
                    "-m",
                    "principle",
                    "--db",
                    str(self.db_v2),
                    "--json",
                    "abi",
                    "diff",
                    "--baseline",
                    str(baseline),
                    "--repo",
                    "abi",
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["breaking"])
            self.assertIn("sizeof", {item["change"] for item in payload["breaking"]})


class LayoutParserTest(unittest.TestCase):
    def test_c_style_summary_without_nv_fields(self) -> None:
        text = (
            "*** Dumping AST Record Layout\n"
            "         0 | struct cJSON\n"
            "         0 |   struct cJSON * next\n"
            "         8 |   int type\n"
            "           | [sizeof=64, align=8]\n"
        )
        layouts = _parse(text)
        self.assertEqual(len(layouts), 1)
        layout = layouts[0]
        self.assertEqual(layout["name"], "cJSON")
        self.assertEqual(layout["sizeof"], 64)
        self.assertEqual(layout["dsize"], 64)
        self.assertEqual(layout["align"], 8)
        self.assertEqual(layout["nvalign"], 8)
        self.assertEqual(layout["fields"][0]["offset"], 0)


if __name__ == "__main__":
    unittest.main()
