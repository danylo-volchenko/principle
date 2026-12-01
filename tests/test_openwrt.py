"""Tests for the static OpenWrt Makefile connector (SPEC section 4)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from principle.ingest.openwrt import (  # noqa: E402
    OpenWrtResult,
    ingest_openwrt,
    is_openwrt_repo,
    parse_openwrt_repo,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "openwrt_mini"


def _node(result: OpenWrtResult, name: str, kind: str = "package"):
    for node in result.nodes:
        if node.name == name and node.kind == kind:
            return node
    raise AssertionError(f"missing {kind} node {name!r}")


def _edge(
    result: OpenWrtResult,
    src: str,
    dst: str,
    kind: str,
    src_kind: str = "package",
    dst_kind: str = "package",
):
    src_node = _node(result, src, src_kind)
    dst_node = _node(result, dst, dst_kind)
    for edge in result.edges:
        if edge.src == src_node.id and edge.dst == dst_node.id and edge.kind == kind:
            return edge
    raise AssertionError(f"missing {kind} edge {src!r} -> {dst!r}")


class FakeSingularDB:
    def __init__(self) -> None:
        self.nodes: list = []
        self.edges: list = []
        self.committed = False

    def upsert_node(self, node) -> None:
        self.nodes.append(node)

    def upsert_edge(self, edge) -> None:
        self.edges.append(edge)

    def commit(self) -> None:
        self.committed = True


class FakeDB:
    def __init__(self) -> None:
        self.nodes: list = []
        self.edges: list = []
        self.meta: dict[str, object] = {}
        self.committed = False

    def upsert_nodes(self, nodes) -> None:
        self.nodes.extend(nodes)

    def upsert_edges(self, edges) -> None:
        self.edges.extend(edges)

    def set_meta_json(self, key: str, value) -> None:
        self.meta[key] = value

    def commit(self) -> None:
        self.committed = True


class OpenWrtParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = parse_openwrt_repo(FIXTURE)

    def test_repo_detection(self) -> None:
        self.assertTrue(is_openwrt_repo(FIXTURE))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_openwrt_repo(Path(tmp)))

    def test_package_count(self) -> None:
        packages = [
            n
            for n in self.result.nodes
            if n.kind == "package" and not n.attrs.get("virtual")
        ]
        self.assertEqual(len(packages), 9)
        self.assertEqual(self.result.stats["packages"], 9)

    def test_multi_package_file(self) -> None:
        demo_nodes = [
            n
            for n in self.result.nodes
            if n.kind == "package" and n.file == "package/demo/Makefile"
        ]
        self.assertEqual(sorted(n.name for n in demo_nodes), ["demo", "demo-tools"])
        tools = _node(self.result, "demo-tools")
        self.assertEqual(tools.attrs["title"], "Fixture demo tools (extended)")

    def test_depends_condition_token(self) -> None:
        edge = _edge(self.result, "demo-tools", "libbaz", "DEPENDS_ON")
        self.assertEqual(edge.attrs["token"], "+PACKAGE_bar:libbaz")
        self.assertEqual(edge.attrs["condition"], "PACKAGE_bar")
        self.assertIn("PACKAGE_bar", edge.attrs["conditions"])

    def test_target_condition_is_not_a_dependency(self) -> None:
        names = {n.name for n in self.result.nodes if n.kind == "package"}
        self.assertNotIn("TARGET_x86", names)
        app = _node(self.result, "app")
        dep_targets = {
            e.dst
            for e in self.result.edges
            if e.src == app.id and e.kind == "DEPENDS_ON"
        }
        target_ids = {n.id for n in self.result.nodes if n.name == "TARGET_x86"}
        self.assertFalse(dep_targets & target_ids)
        self.assertIn("TARGET_x86", app.attrs["conditions"])
        self.assertIn("!LINUX_5_15", app.attrs["conditions"])
        self.assertIn("APP_FEATURE", app.attrs["conditions"])

    def test_buildpackage_target_and_edge(self) -> None:
        target = _node(self.result, "demo", "target")
        package = _node(self.result, "demo", "package")
        edge = _edge(self.result, "demo", "demo", "BUILDS", src_kind="target")
        self.assertEqual((edge.src, edge.dst), (target.id, package.id))
        self.assertEqual(self.result.stats["targets"], 9)
        self.assertEqual(target.file, "package/demo/Makefile")
        self.assertGreater(target.line or 0, 0)

    def test_unresolved_external_placeholders(self) -> None:
        externals = [n for n in self.result.nodes if n.kind == "external"]
        self.assertEqual(sorted(n.name for n in externals), ["libbar", "libconditional", "missing-dep"])
        self.assertEqual(self.result.stats["unresolved_deps"], 3)
        for node in externals:
            self.assertEqual(node.repo, "external")
            self.assertEqual(node.qname, f"openwrt:package:{node.name}")
            self.assertTrue(node.attrs["unresolved"])
        self.assertEqual(len({n.name for n in externals}), len(externals))
        edge = _edge(self.result, "app", "missing-dep", "DEPENDS_ON", dst_kind="external")
        self.assertEqual(edge.attrs["token"], "+missing-dep")
        conditional = _edge(
            self.result, "app", "libconditional", "DEPENDS_ON", dst_kind="external"
        )
        self.assertEqual(conditional.attrs["condition"], "PACKAGE_feature")

    def test_provides_virtual_package(self) -> None:
        virtual = _node(self.result, "libfoo-virtual")
        self.assertTrue(virtual.attrs.get("virtual"))
        self.assertIsNone(virtual.file)
        edge = _edge(self.result, "libfoo", "libfoo-virtual", "PROVIDES")
        self.assertTrue(edge.attrs["virtual"])
        self.assertIsNotNone(_node(self.result, "demo-utils"))
        self.assertEqual(self.result.stats["provides_edges"], 2)

    def test_package_attributes(self) -> None:
        libfoo = _node(self.result, "libfoo")
        attrs = libfoo.attrs
        self.assertEqual(attrs["title"], "Fixture utility library")
        self.assertEqual(attrs["section"], "libs")
        self.assertEqual(attrs["category"], "Libraries")
        self.assertEqual(attrs["version"], "1.2.3")
        self.assertEqual(attrs["release"], "4")
        self.assertEqual(attrs["license"], "MIT")
        self.assertEqual(attrs["maintainer"], "Fixture Author <fixture@example.invalid>")
        self.assertEqual(attrs["url"], "https://example.invalid/libfoo")
        self.assertEqual(attrs["variant"], "full")
        self.assertEqual(attrs["provides"], ["libfoo-virtual"])
        self.assertEqual(attrs["conflicts"], ["libfoo-legacy"])
        self.assertEqual(libfoo.file, "package/libfoo/Makefile")
        self.assertGreater(libfoo.line or 0, 0)
        self.assertGreaterEqual(libfoo.end_line or 0, libfoo.line or 0)

    def test_default_template_inheritance(self) -> None:
        inherit = _node(self.result, "inherit")
        self.assertEqual(inherit.attrs["title"], "Shared template title")
        self.assertEqual(inherit.attrs["section"], "libs")
        self.assertEqual(inherit.attrs["category"], "Libraries")
        self.assertEqual(inherit.attrs["url"], "https://example.invalid/shared")
        self.assertIsNotNone(_edge(self.result, "inherit", "libbaz", "DEPENDS_ON"))

    def test_local_override_and_append(self) -> None:
        node = _node(self.result, "inherit-plus")
        self.assertEqual(node.attrs["title"], "Overridden title")
        self.assertEqual(node.attrs["section"], "libs")
        self.assertIsNotNone(_edge(self.result, "inherit-plus", "libbaz", "DEPENDS_ON"))
        self.assertIsNotNone(_edge(self.result, "inherit-plus", "libfoo", "DEPENDS_ON"))

    def test_template_cycle_guard(self) -> None:
        node = _node(self.result, "cycle-main")
        self.assertEqual(node.attrs["title"], "Cycle A main")
        self.assertEqual(node.attrs["category"], "Cycles")

    def test_one_line_package(self) -> None:
        node = _node(self.result, "oneline")
        self.assertEqual(node.attrs["title"], "One line package")
        self.assertEqual(node.attrs["section"], "utils")
        self.assertEqual(node.attrs["category"], "Utilities")
        self.assertEqual(node.file, "package/templates/Makefile")
        self.assertGreater(node.line or 0, 0)
        self.assertIsNotNone(_edge(self.result, "oneline", "libbaz", "DEPENDS_ON"))

    def test_call_only_template_is_not_a_package(self) -> None:
        names = {n.name for n in self.result.nodes if n.kind == "package"}
        self.assertNotIn("oneline-default", names)
        self.assertNotIn("shared/Default", names)
        self.assertNotIn("cycle-a/Default", names)

    def test_nested_helper_blocks_ignored(self) -> None:
        names = {n.name for n in self.result.nodes if n.kind == "package"}
        self.assertNotIn("libfoo/description", names)
        self.assertNotIn("libfoo/install", names)

    def test_target_tree_is_not_parsed(self) -> None:
        self.assertFalse(
            any((n.file or "").startswith("target/") for n in self.result.nodes)
        )

    def test_deterministic_ordering(self) -> None:
        nodes = self.result.nodes
        self.assertEqual(
            nodes,
            sorted(nodes, key=lambda n: (n.kind, n.qname, n.file or "", n.line or 0)),
        )
        edges = self.result.edges
        self.assertEqual(
            edges,
            sorted(
                edges,
                key=lambda e: (e.src, e.dst, e.kind, e.file or "", e.line or 0),
            ),
        )

    def test_idempotent_parse(self) -> None:
        again = parse_openwrt_repo(FIXTURE)
        self.assertEqual(
            [n.as_dict() for n in self.result.nodes],
            [n.as_dict() for n in again.nodes],
        )
        self.assertEqual(
            [e.as_dict() for e in self.result.edges],
            [e.as_dict() for e in again.edges],
        )
        self.assertEqual(self.result.stats, again.stats)

    def test_stats_keys(self) -> None:
        self.assertEqual(
            set(self.result.stats),
            {
                "files_scanned",
                "packages",
                "targets",
                "dep_edges",
                "unresolved_deps",
                "provides_edges",
            },
        )
        self.assertEqual(self.result.stats["files_scanned"], 6)
        self.assertEqual(self.result.stats["dep_edges"], 13)

    def test_resolved_dep_edge(self) -> None:
        edge = _edge(self.result, "libfoo", "libbaz", "DEPENDS_ON")
        self.assertEqual(edge.attrs["token"], "+libbaz")
        self.assertNotIn("condition", edge.attrs)
        self.assertEqual(edge.attrs["conditions"], [])


class OpenWrtIngestTests(unittest.TestCase):
    def test_ingest_adapter(self) -> None:
        db = FakeDB()
        stats = ingest_openwrt(db, FIXTURE)
        parsed = parse_openwrt_repo(FIXTURE)
        self.assertEqual(stats, parsed.stats)
        self.assertEqual(len(db.nodes), len(parsed.nodes))
        self.assertEqual(len(db.edges), len(parsed.edges))
        self.assertTrue(db.committed)
        self.assertEqual(db.meta["openwrt.packages"], 9)
        self.assertEqual(db.meta["openwrt.dep_edges"], 13)
        self.assertEqual(db.meta["openwrt.files"], 6)

    def test_singular_adapter(self) -> None:
        db = FakeSingularDB()
        stats = ingest_openwrt(db, FIXTURE)
        parsed = parse_openwrt_repo(FIXTURE)
        self.assertEqual(stats, parsed.stats)
        self.assertEqual(len(db.nodes), len(parsed.nodes))
        self.assertEqual(len(db.edges), len(parsed.edges))
        self.assertTrue(db.committed)

    def test_ingest_requires_upsert_methods(self) -> None:
        class Bare:
            pass

        with self.assertRaises(AttributeError) as ctx:
            ingest_openwrt(Bare(), FIXTURE)
        self.assertIn("upsert_nodes", str(ctx.exception))
        self.assertIn("upsert_node", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
