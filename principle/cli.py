"""Command line interface (SPEC section 3 subset)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .abi import diff as abi_diff
from .abi import dumps as abi_dumps
from .abi import snapshot as abi_snapshot
from .bench import benchmark
from .db import GraphDB
from .discover import discover_repos, seed_graph
from .ingest.clang_ast import clang_version, ingest_ast
from .ingest.cmake import build_translation_units
from .ingest.includes import ingest_includes
from .ingest.openwrt import ingest_openwrt, is_openwrt_repo
from .model import SCHEMA_VERSION, canonical_json
from .query import QueryEngine

DEFAULT_DB = ".principle/graph.db"
HUMAN_KINDS = {"symbol"}


def _kind_of(node) -> str:
    return str(node.attrs.get("symbol_kind") or node.kind)


def _location(node) -> str:
    target = node.file or node.qname
    line = node.line if node.line is not None else 0
    return f"{target}:{line}: {node.name}  ({_kind_of(node)}, {node.repo})"


def _location_dict(node: dict) -> str:
    target = node.get("file") or node.get("qname") or node.get("id")
    line = node.get("line") if node.get("line") is not None else 0
    return f"{target}:{line}: {node.get('name')}  ({node.get('kind')}, {node.get('repo')})"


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


def _require_db(path: str) -> None:
    if not Path(path).is_file():
        raise FileNotFoundError(f"no database at {path}")


def _open_db(args: argparse.Namespace) -> GraphDB:
    _require_db(args.db)
    return GraphDB(args.db).open()


def _workspace_label(workspace, repos) -> str:
    if workspace is not None:
        return str(Path(workspace))
    if len(repos) == 1:
        return _path_label(repos[0].path)
    if repos:
        parents = {repo.path.parent for repo in repos}
        if len(parents) == 1:
            return _path_label(next(iter(parents)))
    return "."


def _path_label(path: Path) -> str:
    """Prefer a cwd-relative label so context can resolve it later."""
    try:
        return str(Path(path).resolve().relative_to(Path.cwd().resolve())) or "."
    except ValueError:
        return str(path)


# -- commands -------------------------------------------------------------
def cmd_ingest(args: argparse.Namespace) -> int:
    if args.compile_db and not Path(args.compile_db).is_file():
        print(f"compile database not found: {args.compile_db}", file=sys.stderr)
        return 2
    repos, workspace = discover_repos(args.repo, args.workspace)
    if not repos:
        print("no repositories discovered", file=sys.stderr)
        return 2
    openwrt_repos = [repo for repo in repos if is_openwrt_repo(repo.path)]
    openwrt_paths = {str(repo.path) for repo in openwrt_repos}
    code_repos = [repo for repo in repos if str(repo.path) not in openwrt_paths]

    db = GraphDB(args.db).open()
    if args.reset:
        db.reset()
    db.set_meta("schema_version", SCHEMA_VERSION)
    db.set_meta("created_by", f"principle {__version__}")
    db.set_meta("clang_version", clang_version())
    db.set_meta_json("repos", {r.name: r.commit for r in sorted(repos, key=lambda r: r.name)})
    db.set_meta("workspace", _workspace_label(workspace, repos))

    seed_stats = seed_graph(db, repos, workspace)
    units, cmake_stats = build_translation_units(
        code_repos,
        compile_db=args.compile_db,
        allow_configure=args.allow_configure,
    )
    log_dir = Path(args.db).resolve().parent / "logs"
    ast_stats = ingest_ast(db, units, code_repos, log_dir, jobs=args.jobs, abi=args.abi)
    include_stats = ingest_includes(db, units, code_repos)
    openwrt_stats: dict[str, dict[str, int]] = {}
    for repo in sorted(openwrt_repos, key=lambda item: item.name):
        openwrt_stats[repo.name] = ingest_openwrt(db, repo.path, repo.name)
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
        "abi_records": ast_stats.get("abi_records", 0),
        "openwrt": openwrt_stats,
        "openwrt_packages": sum(item["packages"] for item in openwrt_stats.values()),
        "openwrt_dep_edges": sum(item["dep_edges"] for item in openwrt_stats.values()),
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


# -- lifecycle ------------------------------------------------------------
def cmd_init(args: argparse.Namespace) -> int:
    db = GraphDB(args.db).open()
    try:
        stats = db.stats()
        if stats["nodes"] and not getattr(args, "force", False):
            print(
                f"{args.db} already contains {stats['nodes']} nodes; "
                "refusing to change its workspace (pass --force)",
                file=sys.stderr,
            )
            return 2
        db.set_meta("schema_version", SCHEMA_VERSION)
        db.set_meta("created_by", f"principle {__version__}")
        db.set_meta("workspace", _path_label(Path(args.workspace or ".")))
        db.conn.commit()
        stats = db.stats()
    finally:
        db.close()
    payload = {
        "db": args.db,
        "workspace": _path_label(Path(args.workspace or ".")),
        "schema_version": SCHEMA_VERSION,
        "nodes": stats["nodes"],
        "edges": stats["edges"],
    }
    if args.json:
        print(canonical_json(payload))
    elif not args.quiet:
        print(f"initialized {args.db} (workspace {payload['workspace']})")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    if not Path(args.db).is_file():
        print(f"no database at {args.db}", file=sys.stderr)
        return 2
    db = GraphDB(args.db)
    db.connect()
    try:
        schema = db.get_meta("schema_version")
    except sqlite3.DatabaseError:
        schema = None
    if schema != SCHEMA_VERSION:
        db.close()
        print(
            f"schema mismatch at {args.db}: found {schema!r}, expected {SCHEMA_VERSION!r}",
            file=sys.stderr,
        )
        return 2
    stats = db.stats()
    meta = {
        "schema_version": db.get_meta("schema_version"),
        "clang_version": db.get_meta("clang_version"),
        "created_by": db.get_meta("created_by"),
        "workspace": db.get_meta("workspace"),
        "repos": db.get_meta_json("repos", {}),
        "ingest_stats": db.get_meta_json("ingest_stats", {}),
        "openwrt": db.get_meta_json("openwrt.stats", {}),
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
    db = _open_db(args)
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
    db = _open_db(args)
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
    db = _open_db(args)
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


# -- graph query commands -------------------------------------------------
def _open_engine(args: argparse.Namespace) -> tuple[GraphDB, QueryEngine]:
    db = _open_db(args)
    return db, QueryEngine(db, workspace=getattr(args, "workspace", None))


def cmd_impact(args: argparse.Namespace) -> int:
    db, engine = _open_engine(args)
    try:
        if not engine.resolve(args.symbol):
            if args.json:
                print(canonical_json({"error": "unresolved", "symbol": args.symbol}))
            else:
                print(f"unresolved: {args.symbol}", file=sys.stderr)
            return 1
        payload = engine.impact(args.symbol, depth=args.depth, limit=args.limit)
    finally:
        db.close()
    if args.json:
        print(canonical_json(payload))
    else:
        for item in payload["results"]:
            print(_location_dict(item["node"]))
    return 0


def cmd_deps(args: argparse.Namespace) -> int:
    db, engine = _open_engine(args)
    try:
        payload = engine.deps(args.package, reverse=args.reverse, depth=args.depth)
    finally:
        db.close()
    if args.json:
        print(canonical_json(payload))
    else:
        if not payload["found"]:
            print(f"unresolved: {args.package}", file=sys.stderr)
            return 1
        for item in payload["results"]:
            line = _location_dict(item["node"])
            if item["conditions"]:
                line += "  [" + ",".join(item["conditions"]) + "]"
            print(line)
    return 0 if payload["found"] else 1


def cmd_path(args: argparse.Namespace) -> int:
    db, engine = _open_engine(args)
    try:
        payload = engine.path(args.source, args.target)
    finally:
        db.close()
    if args.json:
        print(canonical_json(payload))
    else:
        if not payload["found"]:
            print(f"no path: {args.source} -> {args.target}", file=sys.stderr)
            return 1
        for node in payload["nodes"]:
            print(_location_dict(node))
    return 0 if payload["found"] else 1


def cmd_graph(args: argparse.Namespace) -> int:
    if not args.html:
        print("graph requires --html", file=sys.stderr)
        return 2
    db, engine = _open_engine(args)
    try:
        from .http_server import export_html

        page = export_html(engine, limit=max(1, min(2000, args.limit)))
    finally:
        db.close()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    if args.json:
        print(canonical_json({"out": args.out, "bytes": len(page.encode("utf-8"))}))
    elif not args.quiet:
        print(f"wrote {args.out} ({len(page.encode('utf-8'))} bytes)")
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    if not args.symbol and not args.task:
        print("context requires --symbol or --task", file=sys.stderr)
        return 2
    db, engine = _open_engine(args)
    try:
        payload = engine.context(symbol=args.symbol, task=args.task, budget=args.budget)
    finally:
        db.close()
    if not payload["seeds"]:
        if args.json:
            print(canonical_json({"error": "unresolved", "symbol": args.symbol, "task": args.task}))
        else:
            print(f"unresolved: {args.symbol or args.task}", file=sys.stderr)
        return 1
    if args.json:
        print(canonical_json(payload))
    else:
        print(
            f"context: {payload['estimated_tokens']} tokens "
            f"(baseline {payload['baseline_tokens']}, {payload['reduction_pct']:+.2f}%) "
            f"{len(payload['files'])} files"
        )
        for item in payload["files"]:
            print(f"  {item['path']}  ({item['repo']}, {item['tokens']} tok)")
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    db, engine = _open_engine(args)
    try:
        payload = benchmark(engine, args.task, budget=args.budget)
    finally:
        db.close()
    if not payload["baseline"]["files"]:
        if args.json:
            print(canonical_json(payload))
        else:
            print(f"no baseline files for task: {args.task}", file=sys.stderr)
        return 1
    if args.json:
        print(canonical_json(payload))
    else:
        print(
            f"graph: {payload['graph']['tokens']} tok / {payload['graph']['bytes']} B / "
            f"{payload['graph']['files']} files"
        )
        print(
            f"baseline: {payload['baseline']['tokens']} tok / {payload['baseline']['bytes']} B / "
            f"{payload['baseline']['files']} files"
        )
        print(f"reduction: {payload['reduction_pct']:+.2f}%")
    return 0


def cmd_abi_snapshot(args: argparse.Namespace) -> int:
    db = _open_db(args)
    try:
        payload = abi_snapshot(db, repo=args.repo)
    finally:
        db.close()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(abi_dumps(payload), encoding="utf-8")
    if args.json:
        print(canonical_json({"out": args.out, "records": len(payload["records"])}))
    else:
        print(f"wrote {len(payload['records'])} records to {args.out}")
    return 0


def cmd_abi_diff(args: argparse.Namespace) -> int:
    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read baseline: {exc}", file=sys.stderr)
        return 2
    db = _open_db(args)
    try:
        current = abi_snapshot(db, repo=args.repo)
    finally:
        db.close()
    payload = abi_diff(baseline, current, repo=args.repo)
    if args.json:
        print(canonical_json(payload))
    else:
        for item in payload["breaking"]:
            field = f" {item['field']}" if item.get("field") else ""
            print(
                f"breaking {item['qname']} {item['change']}{field} "
                f"{item.get('from')} -> {item.get('to')}"
            )
        for item in payload["compatible"]:
            field = f" {item['field']}" if item.get("field") else ""
            print(f"compatible {item['qname']} {item['change']}{field}")
        if not payload["breaking"] and not payload["compatible"]:
            print("no differences")
    return 0


# -- servers --------------------------------------------------------------
def cmd_mcp(args: argparse.Namespace) -> int:
    db = _open_db(args)
    try:
        from .mcp_server import serve as mcp_serve

        return mcp_serve(QueryEngine(db))
    finally:
        db.close()


def cmd_lsp(args: argparse.Namespace) -> int:
    db = _open_db(args)
    try:
        from .lsp_server import serve as lsp_serve

        return lsp_serve(QueryEngine(db))
    finally:
        db.close()


def cmd_serve(args: argparse.Namespace) -> int:
    _require_db(args.db)
    db = GraphDB(args.db, check_same_thread=False).open()
    try:
        from .http_server import serve as http_serve

        return http_serve(QueryEngine(db), args.host, args.port)
    finally:
        db.close()


# -- parser ---------------------------------------------------------------
def _output_parent() -> argparse.ArgumentParser:
    """Options accepted both before and after a subcommand."""

    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="machine-readable output",
    )
    parent.add_argument(
        "--quiet",
        action="store_true",
        default=argparse.SUPPRESS,
        help="suppress human output",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="principle", description="Read-only code knowledge graph")
    parser.add_argument("--db", default=DEFAULT_DB, help="graph database path")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--quiet", action="store_true", help="suppress human output")
    output = _output_parent()
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", parents=[output], help="create an empty graph database")
    init.add_argument("--workspace", help="workspace root recorded in the database")
    init.add_argument("--force", action="store_true", help="allow changing a non-empty database")
    init.set_defaults(func=cmd_init)

    ingest = sub.add_parser("ingest", parents=[output], help="ingest repositories")
    ingest.add_argument("--repo", action="append", default=[], help="repository root (repeatable)")
    ingest.add_argument("--workspace", help="workspace directory to scan")
    ingest.add_argument("--compile-db", help="explicit compile_commands.json")
    ingest.add_argument("--allow-configure", action="store_true", help="run cmake configure if needed")
    ingest.add_argument("--abi", action="store_true", help="record ABI record layouts")
    ingest.add_argument("--jobs", type=int, default=0, help="parallel clang jobs (<=4)")
    ingest.add_argument("--reset", action="store_true", help="drop existing graph before ingest")
    ingest.set_defaults(func=cmd_ingest)

    status = sub.add_parser("status", parents=[output], help="graph statistics")
    status.set_defaults(func=cmd_status)

    search = sub.add_parser("search", parents=[output], help="full-text symbol search")
    search.add_argument("query")
    search.add_argument("--kind", help="filter by kind")
    search.add_argument("--limit", type=int, default=20)
    search.set_defaults(func=cmd_search)

    definition = sub.add_parser("def", parents=[output], help="resolve a symbol definition")
    definition.add_argument("symbol")
    definition.set_defaults(func=cmd_def)

    refs = sub.add_parser("refs", parents=[output], help="incoming calls and references")
    refs.add_argument("symbol")
    refs.add_argument("--limit", type=int, default=100)
    refs.set_defaults(func=cmd_refs)

    callers = sub.add_parser("callers", parents=[output], help="incoming calls")
    callers.add_argument("symbol")
    callers.add_argument("--limit", type=int, default=100)
    callers.set_defaults(func=cmd_callers)

    callees = sub.add_parser("callees", parents=[output], help="outgoing calls")
    callees.add_argument("symbol")
    callees.add_argument("--limit", type=int, default=100)
    callees.set_defaults(func=cmd_callees)

    impact = sub.add_parser("impact", parents=[output], help="reverse transitive impact")
    impact.add_argument("symbol")
    impact.add_argument("--depth", type=int, default=2)
    impact.add_argument("--limit", type=int, default=200)
    impact.set_defaults(func=cmd_impact)

    deps = sub.add_parser("deps", parents=[output], help="package dependency closure")
    deps.add_argument("package")
    deps.add_argument("--reverse", action="store_true", help="follow dependents instead")
    deps.add_argument("--depth", type=int, default=3)
    deps.set_defaults(func=cmd_deps)

    path = sub.add_parser("path", parents=[output], help="shortest graph path between two nodes")
    path.add_argument("source")
    path.add_argument("target")
    path.set_defaults(func=cmd_path)

    graph = sub.add_parser("graph", parents=[output], help="export a standalone HTML graph")
    graph.add_argument("--html", action="store_true", help="write the HTML viewer")
    graph.add_argument("--out", required=True, help="output HTML file")
    graph.add_argument("--limit", type=int, default=400, help="maximum nodes")
    graph.set_defaults(func=cmd_graph)

    context = sub.add_parser("context", parents=[output], help="token-bounded context pack")
    context_group = context.add_mutually_exclusive_group()
    context_group.add_argument("--symbol", help="seed symbol")
    context_group.add_argument("--task", help="task description keywords")
    context.add_argument("--budget", type=int, default=4000)
    context.add_argument("--workspace", help="workspace root for resolving repo paths")
    context.set_defaults(func=cmd_context)

    bench = sub.add_parser("bench", parents=[output], help="graph context versus file baseline")
    bench.add_argument("--task", required=True)
    bench.add_argument("--budget", type=int, default=4000)
    bench.add_argument("--workspace", help="workspace root for resolving repo paths")
    bench.set_defaults(func=cmd_bench)

    abi = sub.add_parser("abi", parents=[output], help="ABI snapshot and diff")
    abi_sub = abi.add_subparsers(dest="abi_command", required=True)
    abi_snap = abi_sub.add_parser("snapshot", parents=[output], help="write a canonical ABI snapshot")
    abi_snap.add_argument("--out", required=True)
    abi_snap.add_argument("--repo", help="limit to one repo")
    abi_snap.set_defaults(func=cmd_abi_snapshot)
    abi_diff_parser = abi_sub.add_parser("diff", parents=[output], help="compare a baseline snapshot")
    abi_diff_parser.add_argument("--baseline", required=True)
    abi_diff_parser.add_argument("--repo", help="limit to one repo")
    abi_diff_parser.set_defaults(func=cmd_abi_diff)

    mcp = sub.add_parser("mcp", parents=[output], help="serve MCP over stdio")
    mcp.set_defaults(func=cmd_mcp)

    lsp = sub.add_parser("lsp", parents=[output], help="serve an LSP subset over stdio")
    lsp.set_defaults(func=cmd_lsp)

    serve = sub.add_parser("serve", parents=[output], help="read-only HTTP API and graph viewer")
    serve.add_argument("--http", action="store_true", help="serve HTTP (default)")
    serve.add_argument("--host", default="127.0.0.1", help="bind address")
    serve.add_argument("--port", type=int, default=8765, help="bind port")
    serve.set_defaults(func=cmd_serve)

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
