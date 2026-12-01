"""Clang AST ingestion tests against the synthetic multi-repo fixture."""

from __future__ import annotations

import unittest

from principle.ingest.clang_ast import _merge_node
from principle.model import make_symbol
from tests.support import FIXTURE, FixtureIngestCase


class ClangIngestTest(FixtureIngestCase):
    def test_cross_repo_calls_edge(self) -> None:
        db = self.open_db()
        try:
            main_nodes = db.get_nodes_by_qname("app:::main")
            self.assertEqual(len(main_nodes), 1)
            core_add = db.get_nodes_by_qname("core:::core_add")
            self.assertEqual(len(core_add), 1)
            edges = [e for e in db.edges_from(main_nodes[0].id, ["CALLS"]) if e.dst == core_add[0].id]
            self.assertTrue(edges, "app main must call core_add across repos")
            self.assertEqual(edges[0].file, "src/main.cpp")
            self.assertEqual(core_add[0].repo, "core")
        finally:
            db.close()

    def test_definition_resolves_to_core_source(self) -> None:
        db = self.open_db()
        try:
            node = db.get_nodes_by_qname("core:::core_add")[0]
            defines = db.edges_to(node.id, ["DEFINES"])
            self.assertEqual(len(defines), 1)
            source = db.get_node(defines[0].src)
            self.assertEqual(source.qname, "core:src/core.cpp")
            self.assertEqual(defines[0].line, 10)
            self.assertTrue(node.attrs["is_definition"])
            self.assertEqual(node.attrs["linkage"], "external")
        finally:
            db.close()

    def test_internal_linkage_duplicates_disambiguated(self) -> None:
        db = self.open_db()
        try:
            helpers = [n for n in db.get_nodes_by_name("helper") if n.attrs.get("symbol_kind") == "function"]
            qnames = sorted(n.qname for n in helpers)
            self.assertEqual(
                qnames,
                [
                    "core:::helper#src/core.cpp",
                    "core:::helper#src/helper_a.cpp",
                    "core:::helper#src/helper_b.cpp",
                ],
            )
            self.assertEqual(len({n.id for n in helpers}), 3)
            for node in helpers:
                self.assertEqual(node.attrs["linkage"], "internal")
        finally:
            db.close()

    def test_macro_expansion_location(self) -> None:
        db = self.open_db()
        try:
            node = db.get_nodes_by_qname("core:::config_get_a")[0]
            self.assertEqual(node.file, "include/core/ops.h")
            self.assertEqual(node.line, 9)
            spelling = node.attrs.get("spelling_loc")
            self.assertIsNotNone(spelling)
            self.assertEqual(spelling.get("line"), 4)
            self.assertFalse(str(spelling.get("file") or "").startswith("/"))
        finally:
            db.close()

    def test_merge_prefers_definition(self) -> None:
        attrs = {"symbol_kind": "function", "linkage": "external"}
        declaration = make_symbol(
            "core", "core:::f", "f", "src/f.cpp", attrs={**attrs, "is_definition": False}
        )
        definition = make_symbol(
            "core", "core:::f", "f", "src/f.cpp", attrs={**attrs, "is_definition": True}
        )
        nodes = {declaration.id: declaration}
        _merge_node(nodes, definition)
        self.assertTrue(nodes[declaration.id].attrs["is_definition"])
        _merge_node(nodes, declaration)
        self.assertTrue(nodes[declaration.id].attrs["is_definition"])

    def test_include_edges(self) -> None:
        db = self.open_db()
        try:
            core_src = db.get_nodes_by_qname("core:src/core.cpp")[0]
            includes = {db.get_node(e.dst).qname for e in db.edges_from(core_src.id, ["INCLUDES"])}
            self.assertIn("core:include/core/config.h", includes)
            self.assertIn("core:include/core/ops.h", includes)
            self.assertIn("gen:build_app/generated.h", includes)
            app_main = db.get_nodes_by_qname("app:src/main.cpp")[0]
            app_includes = {db.get_node(e.dst).qname for e in db.edges_from(app_main.id, ["INCLUDES"])}
            self.assertIn("core:include/core/config.h", app_includes)
            self.assertIn("gen:build_app/generated.h", app_includes)
        finally:
            db.close()

    def test_generated_file_marked(self) -> None:
        db = self.open_db()
        try:
            generated = db.get_nodes_by_qname("gen:build_app/generated.h")[0]
            self.assertTrue(generated.attrs["generated"])
            self.assertEqual(generated.repo, "gen")
        finally:
            db.close()

    def test_no_absolute_paths_in_artifacts(self) -> None:
        db = self.open_db()
        try:
            self.assertNotIn(str(FIXTURE), db.norm_dump())
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
