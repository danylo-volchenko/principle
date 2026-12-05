"""Tests for the AST temp-dir selection in clang_ast.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from principle.ingest.clang_ast import _ast_tmp_dir


class AstTmpDirTest(unittest.TestCase):
    def test_env_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict("os.environ", {"PRINCIPLE_TMPDIR": td}):
                self.assertEqual(_ast_tmp_dir(), Path(td))

    def test_default_uses_cache_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(
                "os.environ",
                {"XDG_CACHE_HOME": td},
                clear=True,
            ):
                # PRINCIPLE_TMPDIR and XDG_CACHE_HOME cleared by clear=True
                self.assertEqual(_ast_tmp_dir(), Path(td) / "principle" / "ast")
                self.assertTrue((Path(td) / "principle" / "ast").is_dir())


if __name__ == "__main__":
    unittest.main()
