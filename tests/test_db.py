"""Unit tests for the graph store: ids, upserts, FTS and deterministic dumps."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from principle.db import GraphDB
from principle.model import canonical_json, make_edge, make_node, make_symbol, stable_id


def expected_id(kind: str, qname: str, repo: str, file: str | None) -> str:
    digest = hashlib.sha1(f"{kind}|{qname}|{repo}|{file or ''}".encode()).hexdigest()[:16]
    return f"{kind}:{digest}"


class DBTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = GraphDB(Path(self._tmp.name) / "db.sqlite").open()

    def tearDown(self) -> None:
        self.db.close()
        self._tmp.cleanup()

    def test_stable_id_formula(self) -> None:
        node = make_symbol("core", "core:::core_add", "core_add", "src/core.cpp")
        self.assertEqual(node.id, expected_id("symbol", "core:::core_add", "core", "src/core.cpp"))
        self.assertEqual(stable_id("repo", "repo:core", "core", None), expected_id("repo", "repo:core", "core", None))

    def test_upsert_is_idempotent(self) -> None:
        node = make_symbol("core", "core:::core_add", "core_add", "src/core.cpp", line=10)
        self.db.upsert_node(node)
        self.db.upsert_node(node)
        self.db.commit()
        rows = self.db.get_nodes_by_qname("core:::core_add")
        self.assertEqual(len(rows), 1)
        edge = make_edge(node.id, node.id, "CALLS", repo="core", file="src/core.cpp", line=10)
        self.db.upsert_edge(edge)
        self.db.upsert_edge(edge)
        self.db.commit()
        self.assertEqual(len(self.db.all_edges()), 1)

    def test_fts_search(self) -> None:
        self.db.upsert_node(make_symbol("core", "core:::core_add", "core_add", "src/core.cpp"))
        self.db.upsert_node(make_symbol("core", "core:Config", "Config", "include/core/config.h"))
        self.db.commit()
        found = self.db.search("core_add")
        self.assertEqual([n.name for n in found], ["core_add"])
        self.assertEqual([n.name for n in self.db.search("conf")], ["Config"])

    def test_canonical_attrs(self) -> None:
        node = make_symbol("core", "core:::x", "x", "src/x.cpp", attrs={"b": 2, "a": 1})
        self.assertEqual(node.attrs_json(), '{"a":1,"b":2}')
        self.assertEqual(node.attrs_json(), canonical_json({"a": 1, "b": 2}))

    def test_norm_dump_hash_is_stable(self) -> None:
        for name in ("beta", "alpha", "gamma"):
            self.db.upsert_node(make_symbol("core", f"core:::{name}", name, "src/x.cpp"))
        self.db.commit()
        first = self.db.graph_hash()
        second = self.db.graph_hash()
        self.assertEqual(first, second)
        lines = self.db.norm_dump().splitlines()
        self.assertEqual(lines, sorted(lines))

    def test_dump_sorted_by_id(self) -> None:
        ids = []
        for name in ("c", "a", "b"):
            node = make_symbol("core", f"core:::{name}", name, "src/x.cpp")
            ids.append(node.id)
            self.db.upsert_node(node)
        self.db.commit()
        dumped = [line.split('"id":"')[1].split('"')[0] for line in self.db.norm_dump().splitlines()]
        self.assertEqual(dumped, sorted(ids))

    def test_merge_edges_pk_collision(self) -> None:
        qname = "core:::f"
        declaration = make_symbol(
            "core", qname, "f", "include/f.h", attrs={"linkage": "external", "is_definition": False}
        )
        definition = make_symbol(
            "core", qname, "f", "src/f.cpp", attrs={"linkage": "external", "is_definition": True}
        )
        caller = make_symbol(
            "core",
            "core:::caller",
            "caller",
            "src/caller.cpp",
            attrs={"linkage": "external", "is_definition": True},
        )
        for node in (declaration, definition, caller):
            self.db.upsert_node(node)
        for target in (declaration, definition):
            self.db.upsert_edge(
                make_edge(
                    caller.id,
                    target.id,
                    "CALLS",
                    repo="core",
                    file="src/caller.cpp",
                    line=3,
                    col=5,
                )
            )
        self.db.commit()

        remapped = self.db.merge_symbols_by_qname()
        self.assertGreaterEqual(remapped, 1)
        self.assertIsNone(self.db.get_node(declaration.id))
        edges = self.db.edges_from(caller.id, ["CALLS"])
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0].dst, definition.id)
        self.assertEqual(self.db.graph_hash(), self.db.graph_hash())


if __name__ == "__main__":
    unittest.main()
