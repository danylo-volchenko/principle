"""Command line interface (SPEC section 3 subset)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .db import GraphDB
from .discover import discover_repos, seed_graph
from .ingest.clang_ast import clang_version, ingest_ast
from .ingest.cmake import build_translation_units
from .ingest.includes import ingest_includes
from .model import SCHEMA_VERSION, canonical_json

DEFAULT_DB = ".principle/graph.db"
HUMAN_KINDS = {"symbol"}


def _kind_of(node) -> str:
    return str(node.attrs.get("symbol_kind") or node.kind)


def _location(node) -> str:
    target = node.file or node.qname
    line = node.line if node.line is not None else 0
    return f"{target}:{line}: {node.name}  ({_kind_of(node)}, {node.repo})"


def _print(obj: Any, as_json: bool) -> None:
    if as_json:
        print(canonical_json(obj))
    else:
        if isinstance(obj, str):
            print(obj)
        else:
            print(canonical_json(obj))


def _emit_nodes(nodes: list, as_json: bool) -> None:
    if as_json:
        print(canonical_json([n.as_dict() for n in nodes]))
    else:
        for node in nodes:
            print(_location(node))


# -- commands -------------------------------------------------------------
def cmd_ingest(args: argparse.Namespace) -> int:
    repos, workspace = discover_repos(args.repo, args.workspace)
    if not repos:
        print("no repositories discovered", file=sys.stderr)
        return 2
    db = GraphDB(args.db).open()
    if args.reset:
        db.reset()
    db.set_meta("schema_version", SCHEMA_VERSION)
    db.set_meta("created_by", f"principle {__version__}")
    db.set_meta("clang_version", clang_version())
    db.set_meta_json("repos", {r.name: r.commit for r in sorted(repos, key=lambda r: r.name)})
    workspace_label = "." if workspace is None else "."
    db.set_meta("workspace", workspace_label)

    seed_stats = seed_graph(db, repos, workspace)
    units, cmake_stats = build_translation_units(
        repos,
        compile_db=args.compile_db,
        allow_configure=args.allow_configure,
    )
    log_dir = Path(args.db).resolve().parent / "logs"
    ast_stats = ingest_ast(db, units, repos, log_dir, jobs=args.jobs)
    include_stats = ingest_includes(db, units, repos)
    db.merge_symbols_by_qname()
    db.commit()

    stats = db.stats()
    summary = {
        "repos": seed_stats["repos"],
        "files": seed_stats["files"],
        "translation_units": ast_stats["tus"],
        "tus_ok": ast_stats["tus_ok"],
        "tus_failed": ast_stats["tus_failed"],
        "symbols": len([n for n in db.all_nodes() if n.kind == "symbol"]),
        "include_edges": include_stats["include_edges"],
        "nodes": stats["nodes"],
        "edges": stats["edges"],
        "graph_hash": stats["graph_hash"],
    }
    db.set_meta_json("ingest_stats", summary)
    db.commit()
    db.close()

    if args.json:
        print(canonical_json(summary))
    elif not args.quiet:
        print(
            "repos={repos} files={files} tus={translation_units} symbols={symbols} "
            "nodes={nodes} edges={edges} hash={graph_hash}".format(**summary)
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    db = GraphDB(args.db)
    if not Path(args.db).exists():
        print(f"no database at {args.db}", file=sys.stderr)
        return 1
    db.connect()
    stats = db.stats()
    meta = {
        "schema_version": db.get_meta("schema_version"),
        "clang_version": db.get_meta("clang_version"),
        "created_by": db.get_meta("created_by"),
        "workspace": db.get_meta("workspace"),
        "repos": db.get_meta_json("repos", {}),
    }
    db.close()
    payload = {"stats": stats, "meta": meta}
    if args.json:
        print(canonical_json(payload))
    elif not args.quiet:
        print(f"repos: {', '.join(sorted(meta['repos'])) or '-'}")
        print(f"nodes: {stats['nodes']}  edges: {stats['edges']}  hash: {stats['graph_hash']}")
        for kind, count in stats["kinds"].items():
            print(f"  {kind}: {count}")
        for kind, count in stats["edge_kinds"].items():
            print(f"  {kind}: {count}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    db = GraphDB(args.db).open()
    nodes = db.search(args.query, kind=args.kind, limit=args.limit)
    db.close()
    if args.json:
        print(canonical_json([n.as_dict() for n in nodes]))
    else:
        for node in nodes:
            print(_location(node))
    return 0


def _definitions(db: GraphDB, text: str) -> list:
    nodes = db.resolve(text, kinds=HUMAN_KINDS)
    if not nodes:
        return []
    # Prefer nodes that actually own a DEFINES edge.
    defined = []
    for node in nodes:
        for edge in db.edges_to(node.id, ["DEFINES"]):
            if edge.file:
                defined.append(node)
                break
    return defined or nodes


def cmd_def(args: argparse.Namespace) -> int:
    db = GraphDB(args.db).open()
    nodes = _definitions(db, args.symbol)
    if not nodes:
        db.close()
        if args.json:
            print(canonical_json({"error": "unresolved", "symbol": args.symbol}))
        else:
            print(f"unresolved: {args.symbol}", file=sys.stderr)
        return 1
    definitions = []
    for node in nodes:
        define_edge = None
        for edge in db.edges_to(node.id, ["DEFINES"]):
            define_edge = edge
            break
        definitions.append(
            {
                "id": node.id,
                "qname": node.qname,
                "kind": _kind_of(node),
                "file": define_edge.file if define_edge and define_edge.file else node.file,
                "line": define_edge.line if define_edge and define_edge.line else node.line,
                "col": define_edge.col if define_edge and define_edge.col else node.col,
                "signature": node.attrs.get("signature"),
                "repo": node.repo,
            }
        )
    db.close()
    if args.json:
        payload = definitions[0] if len(definitions) == 1 else {"symbols": definitions}
        print(canonical_json(payload))
    else:
        for item in definitions:
            file = item["file"] or item["qname"]
            line = item["line"] or 0
            print(f"{file}:{line}: {item['qname']}  ({item['kind']}, {item['repo']})")
    return 0


def _edge_rows(db: GraphDB, text: str, direction: str, kinds: list[str], limit: int) -> tuple[list, bool]:
    targets = db.resolve(text, kinds=HUMAN_KINDS)
    if not targets:
        return [], False
    rows = []
    for target in targets:
        edges = db.edges_to(target.id, kinds) if direction == "in" else db.edges_from(target.id, kinds)
        for edge in edges:
            other_id = edge.src if direction == "in" else edge.dst
            other = db.get_node(other_id)
            rows.append(
                {
                    "edge": edge.as_dict(),
                    "node": other.as_dict() if other else None,
                }
            )
    rows.sort(key=lambda r: (r["edge"]["file"] or "", r["edge"]["line"] or 0, r["edge"]["kind"], r["edge"]["src"], r["edge"]["dst"]))
    return rows[:limit], True


def cmd_refs(args: argparse.Namespace) -> int:
    return _emit_edges(args, "in", ["CALLS", "REFERENCES"])


def cmd_callers(args: argparse.Namespace) -> int:
    return _emit_edges(args, "in", ["CALLS"])


def cmd_callees(args: argparse.Namespace) -> int:
    return _emit_edges(args, "out", ["CALLS"])


def _emit_edges(args: argparse.Namespace, direction: str, kinds: list[str]) -> int:
    db = GraphDB(args.db).open()
    rows, resolved = _edge_rows(db, args.symbol, direction, kinds, args.limit)
    db.close()
    if not resolved:
        if args.json:
            print(canonical_json({"error": "unresolved", "symbol": args.symbol}))
        else:
            print(f"unresolved: {args.symbol}", file=sys.stderr)
        return 1
    if args.json:
        print(canonical_json(rows))
    else:
        for row in rows:
            edge = row["edge"]
            node = row["node"]
            file = edge["file"] or (node or {}).get("file") or ""
            line = edge["line"] or 0
            name = (node or {}).get("name") or edge["src"] if direction == "in" else (node or {}).get("name") or edge["dst"]
            print(f"{file}:{line}: {name}  ({edge['kind']}, {(node or {}).get('repo') or edge.get('repo') or '-'})")
    return 0


# -- parser ---------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="principle", description="Read-only code knowledge graph")
    parser.add_argument("--db", default=DEFAULT_DB, help="graph database path")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--quiet", action="store_true", help="suppress human output")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="ingest repositories")
    ingest.add_argument("--repo", action="append", default=[], help="repository root (repeatable)")
    ingest.add_argument("--workspace", help="workspace directory to scan")
    ingest.add_argument("--compile-db", help="explicit compile_commands.json")
    ingest.add_argument("--allow-configure", action="store_true", help="run cmake configure if needed")
    ingest.add_argument("--abi", action="store_true", help="record ABI layouts (accepted, not implemented)")
    ingest.add_argument("--jobs", type=int, default=0, help="parallel clang jobs (<=4)")
    ingest.add_argument("--reset", action="store_true", help="drop existing graph before ingest")
    ingest.set_defaults(func=cmd_ingest)

    status = sub.add_parser("status", help="graph statistics")
    status.set_defaults(func=cmd_status)

    search = sub.add_parser("search", help="full-text symbol search")
    search.add_argument("query")
    search.add_argument("--kind", help="filter by kind")
    search.add_argument("--limit", type=int, default=20)
    search.set_defaults(func=cmd_search)

    definition = sub.add_parser("def", help="resolve a symbol definition")
    definition.add_argument("symbol")
    definition.set_defaults(func=cmd_def)

    refs = sub.add_parser("refs", help="incoming calls and references")
    refs.add_argument("symbol")
    refs.add_argument("--limit", type=int, default=100)
    refs.set_defaults(func=cmd_refs)

    callers = sub.add_parser("callers", help="incoming calls")
    callers.add_argument("symbol")
    callers.add_argument("--limit", type=int, default=100)
    callers.set_defaults(func=cmd_callers)

    callees = sub.add_parser("callees", help="outgoing calls")
    callees.add_argument("symbol")
    callees.add_argument("--limit", type=int, default=100)
    callees.set_defaults(func=cmd_callees)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
