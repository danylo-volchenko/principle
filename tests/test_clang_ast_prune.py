"""Unit tests for the AST walker's pruning (variant D).

The Linux kernel produces ~32k symbols per TU, ~80% of them struct fields,
enum constants, and forward declarations. The walker must skip those and keep
functions, record *definitions*, enums, and calls.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from principle.discover import RepoInfo
from principle.ingest.clang_ast import _Parser
from principle.ingest.cmake import TranslationUnit


def _loc(path: str, line: int) -> dict:
    return {"file": path, "line": line, "col": 1}


def _build_parser() -> tuple[_Parser, str]:
    tmpdir = Path(tempfile.mkdtemp(prefix="prune-test-"))
    src = str(tmpdir / "a.c")
    repo = RepoInfo(name="repo", path=tmpdir.resolve())
    unit = TranslationUnit(path=src, directory=str(tmpdir), args=["clang", src], repo="repo")
    parser = _Parser(unit, [repo])

    elements = [
        # foo: a function definition (control; also the callee of main).
        {
            "id": "0x2",
            "kind": "FunctionDecl",
            "name": "foo",
            "loc": _loc(src, 1),
            "type": {"qualType": "void ()"},
            "isThisDeclarationADefinition": True,
            "inner": [{"kind": "CompoundStmt"}],
        },
        # main: calls foo.
        {
            "id": "0x1",
            "kind": "FunctionDecl",
            "name": "main",
            "loc": _loc(src, 10),
            "type": {"qualType": "int ()"},
            "isThisDeclarationADefinition": True,
            "inner": [
                {
                    "kind": "CompoundStmt",
                    "inner": [
                        {
                            "kind": "CallExpr",
                            "loc": _loc(src, 11),
                            "inner": [
                                {
                                    "kind": "ImplicitCastExpr",
                                    "inner": [
                                        {
                                            "kind": "DeclRefExpr",
                                            "referencedDecl": {"id": "0x2", "kind": "FunctionDecl", "name": "foo"},
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        },
        # config: a complete struct definition whose fields must be pruned.
        {
            "id": "0x3",
            "kind": "RecordDecl",
            "name": "config",
            "loc": _loc(src, 20),
            "completeDefinition": True,
            "inner": [
                {"kind": "FieldDecl", "name": "value", "type": {"qualType": "int"}, "loc": _loc(src, 21)},
                {"kind": "FieldDecl", "name": "label", "type": {"qualType": "char *"}, "loc": _loc(src, 22)},
            ],
        },
        # fwd: a forward declaration (no completeDefinition) that must be pruned.
        {"id": "0x4", "kind": "RecordDecl", "name": "fwd", "loc": _loc(src, 30)},
        # mode: an enum whose constants must be pruned (the enum itself is kept).
        {
            "id": "0x5",
            "kind": "EnumDecl",
            "name": "mode",
            "loc": _loc(src, 40),
            "inner": [
                {
                    "kind": "EnumConstantDecl",
                    "name": "MODE_A",
                    "loc": _loc(src, 41),
                    "inner": [{"kind": "ConstantExpr", "inner": [{"kind": "IntegerLiteral"}]}],
                },
                {
                    "kind": "EnumConstantDecl",
                    "name": "MODE_B",
                    "loc": _loc(src, 42),
                    "inner": [{"kind": "ConstantExpr", "inner": [{"kind": "IntegerLiteral"}]}],
                },
            ],
        },
    ]
    ctx = {"file": src, "scope": [], "in_anon": False, "fn": None, "fn_name": None}
    for element in elements:
        parser.walk(element, ctx)
    return parser, src


class PruneWalkTest(unittest.TestCase):
    def _symbol_names(self, parser: _Parser) -> dict[str, str]:
        return {
            node.name: node.attrs.get("symbol_kind", "")
            for node in parser.result.nodes.values()
            if node.kind == "symbol"
        }

    def test_keeps_functions_records_enums_and_calls(self) -> None:
        parser, _ = _build_parser()
        symbols = self._symbol_names(parser)
        self.assertIn("main", symbols)
        self.assertIn("foo", symbols)
        self.assertIn("config", symbols)
        self.assertEqual(symbols["config"], "struct")
        self.assertIn("mode", symbols)
        self.assertEqual(symbols["mode"], "enum")

        calls = [e for e in parser.result.edges.values() if e.kind == "CALLS"]
        self.assertEqual(len(calls), 1)
        by_id = {n.id: n.name for n in parser.result.nodes.values() if n.kind == "symbol"}
        self.assertEqual(by_id[calls[0].src], "main")
        self.assertEqual(by_id[calls[0].dst], "foo")

    def test_prunes_fields_enum_constants_and_forward_decls(self) -> None:
        parser, _ = _build_parser()
        symbols = self._symbol_names(parser)
        self.assertNotIn("value", symbols)
        self.assertNotIn("label", symbols)
        self.assertNotIn("MODE_A", symbols)
        self.assertNotIn("MODE_B", symbols)
        self.assertNotIn("fwd", symbols)


if __name__ == "__main__":
    unittest.main()
