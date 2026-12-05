"""Tests for the streaming clang AST JSON splitter."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from principle.ingest.ast_stream import iter_ast_roots


def _write(doc: object) -> Path:
    fd, path = tempfile.mkstemp(prefix="ast-stream-", suffix=".json")
    with Path(path).open("wb") as f:
        f.write(json.dumps(doc).encode("utf-8"))
    return Path(path)


class IterAstRootsTest(unittest.TestCase):
    def _roots(self, doc: object) -> list[dict]:
        path = _write(doc)
        try:
            with path.open("rb") as f:
                return list(iter_ast_roots(f))
        finally:
            path.unlink(missing_ok=True)

    def test_yields_inner_elements(self) -> None:
        doc = {
            "id": "0x1",
            "kind": "TranslationUnitDecl",
            "loc": {"file": "a.c"},
            "range": {"begin": {"offset": 0}, "end": {"offset": 10}},
            "inner": [
                {"id": "0x2", "kind": "FunctionDecl", "name": "f", "inner": []},
                {"id": "0x3", "kind": "FunctionDecl", "name": "g", "inner": []},
            ],
        }
        self.assertEqual(self._roots(doc), doc["inner"])

    def test_round_trip_nested_and_escaped(self) -> None:
        # Nested objects/arrays, escaped quotes/backslashes/unicode, numbers,
        # booleans, and null must survive the splitter byte-for-byte.
        tricky_string = 'a "quoted" \\ slash \u00e9 } ] ['
        inner = [
            {
                "kind": "CallExpr",
                "name": tricky_string,
                "esc": "tab\tnewline\nunicode \u00e9 \u2028",
                "num": -3.14e2,
                "big": 12345678901234567890,
                "t": True,
                "f": False,
                "n": None,
                "arr": [1, "two", {"three": [4, 5]}],
                "obj": {"a": {"b": {"c": [{"d": tricky_string, "e": [1, 2]}]}}},
            },
            {"kind": "FunctionDecl", "name": "g", "inner": [{"kind": "Stmt"}]},
        ]
        doc = {"kind": "TranslationUnitDecl", "inner": inner}
        self.assertEqual(self._roots(doc), inner)

    def test_empty_inner(self) -> None:
        doc = {"kind": "TranslationUnitDecl", "inner": []}
        self.assertEqual(self._roots(doc), [])

    def test_inner_not_last_key(self) -> None:
        doc = {
            "kind": "TranslationUnitDecl",
            "inner": [{"kind": "A"}, {"kind": "B"}],
            "trailing": {"nested": {"inner": [{"kind": "SHOULD_NOT_APPEAR"}]}},
        }
        self.assertEqual(self._roots(doc), [{"kind": "A"}, {"kind": "B"}])

    def test_no_inner_falls_back_to_whole_doc(self) -> None:
        doc = {"kind": "NotATranslationUnit", "value": 42}
        self.assertEqual(self._roots(doc), [doc])

    def test_top_level_scalar_array_is_skipped(self) -> None:
        # A non-inner top-level array value must be skipped without error.
        doc = {"kind": "TranslationUnitDecl", "junk": [1, 2, 3], "inner": [{"kind": "X"}]}
        self.assertEqual(self._roots(doc), [{"kind": "X"}])


if __name__ == "__main__":
    unittest.main()
