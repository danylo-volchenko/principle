"""Repository discovery: unique names and exact generated-dir detection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from principle.discover import discover_repos, is_generated_dir


def _make_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\n")


class RepoNameTest(unittest.TestCase):
    def test_workspace_duplicate_basenames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            _make_repo(ws / "a" / "core")
            _make_repo(ws / "b" / "core")
            repos, _ = discover_repos([], workspace=ws, max_depth=3)
            self.assertEqual(sorted(repo.name for repo in repos), ["a_core", "b_core"])
            again, _ = discover_repos([], workspace=ws, max_depth=3)
            self.assertEqual([repo.name for repo in again], [repo.name for repo in repos])

    def test_explicit_duplicate_basenames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            first = ws / "a" / "core"
            second = ws / "b" / "core"
            _make_repo(first)
            _make_repo(second)
            repos, _ = discover_repos([str(first), str(second)], workspace=None)
            self.assertEqual(sorted(repo.name for repo in repos), ["a_core", "b_core"])


class GeneratedDirTest(unittest.TestCase):
    def test_exact_patterns(self) -> None:
        for name in ("build", "build-debug", "build_app", "cmake-build-release", ".principle", "out", ".cache"):
            self.assertTrue(is_generated_dir(name), name)
        for name in ("buildtools", "builder", "src", "include", "outputs"):
            self.assertFalse(is_generated_dir(name), name)

    def test_buildtools_not_generated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = base / "repo"
            repo.mkdir()
            (repo / "buildtools").mkdir()
            (repo / "build").mkdir()
            (repo / "buildtools" / "tool.cpp").write_text("int tool;\n")
            (repo / "build").mkdir(exist_ok=True)
            from principle.discover import RepoInfo

            info = RepoInfo(name="repo", path=repo)
            self.assertFalse(info.is_generated("buildtools/tool.cpp"))
            self.assertTrue(info.is_generated("build/generated.cpp"))


if __name__ == "__main__":
    unittest.main()
