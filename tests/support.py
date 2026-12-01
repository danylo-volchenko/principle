"""Shared helpers for the core test-suite."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "cmake_ws"
REPOS = [FIXTURE / "core", FIXTURE / "gen", FIXTURE / "app"]


def has_toolchain() -> bool:
    return bool(shutil.which("cmake") and shutil.which("ninja") and shutil.which("clang++"))


def build_fixture() -> Path:
    """Configure and build the CMake fixture, returning the compile DB."""

    if not has_toolchain():
        raise unittest.SkipTest("cmake/ninja/clang++ not available")
    build = FIXTURE / "app" / "build"
    generated = FIXTURE / "gen" / "build_app" / "generated.cpp"
    compile_db = build / "compile_commands.json"
    if compile_db.is_file() and generated.is_file():
        return compile_db
    for directory in (build, FIXTURE / "core" / "build_app", FIXTURE / "gen" / "build_app"):
        shutil.rmtree(directory, ignore_errors=True)
    configure = [
        "cmake",
        "-S",
        str(FIXTURE / "app"),
        "-B",
        str(build),
        "-G",
        "Ninja",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        "-DCMAKE_C_COMPILER=clang",
        "-DCMAKE_CXX_COMPILER=clang++",
    ]
    subprocess.run(configure, check=True, capture_output=True, text=True)
    subprocess.run(["cmake", "--build", str(build)], check=True, capture_output=True, text=True)
    return compile_db


def run_ingest(db_path: str | Path, *, jobs: int = 4, extra: list[str] | None = None) -> dict:
    """Run the CLI ingest against the fixture and return the JSON summary."""

    from principle.cli import main

    build_fixture()
    argv = ["--db", str(db_path), "--json", "ingest"]
    for repo in REPOS:
        argv.extend(["--repo", str(repo)])
    argv.extend(["--jobs", str(jobs)])
    if extra:
        argv.extend(extra)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(argv)
    output = buffer.getvalue().strip()
    if code != 0:
        raise AssertionError(f"ingest failed ({code}): {output}")
    return json.loads(output.splitlines()[-1])


class FixtureIngestCase(unittest.TestCase):
    """Ingest the fixture once per test class into a shared database."""

    db_path: Path
    summary: dict

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls._tmp.name) / "graph.db"
        cls.summary = run_ingest(cls.db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def open_db(self):
        from principle.db import GraphDB

        return GraphDB(self.db_path).open()
