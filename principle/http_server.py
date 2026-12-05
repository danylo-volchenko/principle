"""Read-only HTTP API and graph viewer (SPEC section 8).

The server binds loopback by default, answers ``GET`` only, rejects path
traversal, escapes all output and caps every response body. The viewer is a
three-tab frontend (Graph / Tree / Call flow) backed by vendored JS libraries
served from ``principle/static``; ``export_html`` inlines everything into a
single self-contained file.
"""

from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .model import Node, canonical_json
from .query import QueryEngine

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_GRAPH_NODES = 10000

STATIC_DIR = Path(__file__).parent / "static"

# URL path -> (relative file under STATIC_DIR, content type).
STATIC_FILES: dict[str, tuple[str, str]] = {
    "/static/viewer.css": ("viewer.css", "text/css; charset=utf-8"),
    "/static/viewer.js": ("viewer.js", "application/javascript; charset=utf-8"),
    "/vendor/vis-network.min.js": ("vendor/vis-network.min.js", "application/javascript; charset=utf-8"),
    "/vendor/d3.min.js": ("vendor/d3.min.js", "application/javascript; charset=utf-8"),
    "/vendor/mermaid.min.js": ("vendor/mermaid.min.js", "application/javascript; charset=utf-8"),
}

HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>principle graph</title>
<link rel="stylesheet" href="/static/viewer.css">
<script src="/vendor/vis-network.min.js"></script>
<script src="/vendor/d3.min.js"></script>
<script src="/vendor/mermaid.min.js"></script>
</head>
<body>
<header>
  <h1>PRINCIPLE</h1>
  <nav class="tabs" role="tablist" aria-label="views">
    <button data-tab="overview" class="active" role="tab" aria-selected="true">Overview</button>
    <button data-tab="explore" role="tab" aria-selected="false">Explore</button>
    <button data-tab="graph" role="tab" aria-selected="false">Graph</button>
  </nav>
  <span class="spacer"></span>
  <span class="hint" id="hint"></span>
</header>
<div id="main">
  <div id="canvas">
    <section id="tab-overview" class="tab active"><div id="overview"></div></section>
    <section id="tab-explore" class="tab">
      <div class="explore-shell">
        <section class="explore-sidebar" aria-label="Explore codebase">
          <label for="explore-search">Search files and symbols</label>
          <input id="explore-search" type="search" autocomplete="off" placeholder="Search files and symbols…">
          <div id="explore-results" role="listbox" aria-label="Search results" aria-live="polite"></div>
          <div id="explore-tree" aria-label="Project hierarchy"></div>
        </section>
        <main id="explore-main">
          <div id="explore-empty" class="empty">Search for a file or symbol, or browse the project hierarchy.</div>
          <section id="explore-selected" hidden>
            <h2 id="explore-title"></h2>
            <p id="explore-location"></p>
            <section aria-labelledby="explore-callers-heading">
              <h3 id="explore-callers-heading">Callers</h3>
              <div id="explore-callers"></div>
            </section>
            <section aria-labelledby="explore-callees-heading">
              <h3 id="explore-callees-heading">Callees</h3>
              <div id="explore-callees"></div>
            </section>
          </section>
          <button id="explore-map-toggle" type="button" aria-controls="explore-map" aria-expanded="false" hidden>Show local map</button>
          <div id="explore-map" role="region" hidden aria-label="Local relationship map"></div>
        </main>
      </div>
    </section>
    <section id="tab-graph" class="tab">
      <div id="cluster-bar" hidden>
        <button id="cluster-back" type="button" aria-label="Back up one level">← back</button>
        <div id="cluster-crumbs"></div>
      </div>
      <div id="gbar">
        <div id="level-switch" role="tablist" aria-label="Graph level">
          <button data-level="repos" class="active" type="button" role="tab" aria-selected="true">Repos</button>
          <button data-level="files" type="button" role="tab" aria-selected="false">Files</button>
          <button data-level="symbols" type="button" role="tab" aria-selected="false">Symbols</button>
          <button data-level="all" type="button" role="tab" aria-selected="false">All</button>
        </div>
        <input id="search" type="search" placeholder="Search graph…" aria-label="Search graph">
        <select id="color-by" aria-label="Color by">
          <option value="type">By type</option>
          <option value="repo">By repo</option>
        </select>
        <button id="show-all" type="button">show more</button>
        <span id="gstatus" class="gstatus"></span>
      </div>
      <div id="graph"></div>
      <div id="legend"></div>
    </section>
  </div>
</div>
<script src="/static/viewer.js"></script>
</body>
</html>
"""


def _log(message: str) -> None:
    print(f"principle http: {message}", file=sys.stderr, flush=True)


def _query_int(params: dict[str, list[str]], key: str, default: int, minimum: int, maximum: int) -> int:
    raw = params.get(key, [str(default)])[0]
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _node_row(node: Node) -> dict[str, Any]:
    return {
        "id": node.id,
        "kind": node.kind,
        "name": node.name,
        "qname": node.qname,
        "repo": node.repo,
        "file": node.file,
        "line": node.line,
        "symbol_kind": node.attrs.get("symbol_kind"),
        "signature": node.attrs.get("signature"),
        "abi": node.attrs.get("abi"),
    }


def graph_payload(engine: QueryEngine, limit: int = 400) -> dict[str, Any]:
    """Deterministic node/edge subset used by the API and static export."""

    assert engine.db.conn is not None
    total = engine.db.conn.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
    rows = engine.db.conn.execute(
        "SELECT * FROM nodes ORDER BY qname,id LIMIT ?", (limit,)
    ).fetchall()
    nodes = [engine.db._node(row) for row in rows]
    ids = {node.id for node in nodes}
    edges = [
        edge
        for edge in engine.db.all_edges()
        if edge.src in ids and edge.dst in ids
    ]
    edges.sort(key=lambda edge: (edge.src, edge.dst, edge.kind, edge.file or "", edge.line or 0))
    return {
        "limit": limit,
        "total": total,
        "nodes": [_node_row(node) for node in nodes],
        "edges": [
            {
                "src": edge.src,
                "dst": edge.dst,
                "kind": edge.kind,
                "file": edge.file,
                "line": edge.line,
            }
            for edge in edges
        ],
    }


# -- tree (hierarchy) -----------------------------------------------------
def _sort_tree(node: dict[str, Any]) -> None:
    node["children"].sort(key=lambda c: (1 if c.get("leaf") else 0, c["name"]))
    for child in node["children"]:
        if not child.get("leaf"):
            _sort_tree(child)


def _file_tree(repo: str, members: list[Node]) -> dict[str, Any]:
    """repo -> directory -> file -> symbol."""

    files = [n for n in members if n.kind == "file"]
    symbols = [n for n in members if n.kind == "symbol"]
    symbols_by_file: dict[str, list[Node]] = {}
    for sym in symbols:
        if sym.file:
            symbols_by_file.setdefault(sym.file, []).append(sym)

    root: dict[str, Any] = {"name": repo, "children": []}

    def find(children: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
        for child in children:
            if child.get("name") == name:
                return child
        return None

    for node in files:
        parts = (node.file or "").split("/")
        if not parts or not parts[0]:
            continue
        cursor = root
        for segment in parts[:-1]:
            if not segment:
                continue
            nxt = find(cursor["children"], segment)
            if nxt is None:
                nxt = {"name": segment, "children": []}
                cursor["children"].append(nxt)
            cursor = nxt
        fname = parts[-1]
        fnode = find(cursor["children"], fname)
        if fnode is None:
            fnode = {
                "name": fname,
                "id": node.id,
                "leaf": False,
                "type": "file",
                "children": [],
            }
            cursor["children"].append(fnode)
        for sym in symbols_by_file.get(node.file, []):
            fnode["children"].append(
                {"name": sym.name, "id": sym.id, "leaf": True, "type": sym.attrs.get("symbol_kind") or "symbol"}
            )
    _sort_tree(root)
    return root


def _package_tree(
    repo: str,
    packages: list[Node],
    targets: list[Node],
    target_pkg: dict[str, str],
) -> dict[str, Any]:
    """repo -> package -> target (OpenWrt)."""

    children: list[dict[str, Any]] = []
    attached: set[str] = set()
    for package in sorted(packages, key=lambda n: n.qname):
        kids = [
            {"name": t.name, "id": t.id, "leaf": True, "type": "target"}
            for t in targets
            if target_pkg.get(t.id) == package.id
        ]
        kids.sort(key=lambda c: c["name"])
        for kid in kids:
            attached.add(kid["id"])
        children.append({"name": package.name, "id": package.id, "type": "package", "children": kids})
    orphans = [t for t in targets if t.id not in attached]
    if orphans:
        children.append(
            {
                "name": "(targets)",
                "type": "package",
                "children": [
                    {"name": t.name, "id": t.id, "leaf": True, "type": "target"}
                    for t in sorted(orphans, key=lambda n: n.qname)
                ],
            }
        )
    children.sort(key=lambda c: (1 if c["name"] == "(targets)" else 0, c["name"]))
    return {"name": repo, "children": children}


def tree_payload(engine: QueryEngine) -> dict[str, Any]:
    """Full hierarchy: repo -> dir/file/symbol (code) or package/target (OpenWrt)."""

    assert engine.db.conn is not None
    nodes = engine.db.all_nodes()
    by_repo: dict[str, list[Node]] = {}
    for node in nodes:
        repo = node.repo or "workspace"
        by_repo.setdefault(repo, []).append(node)

    target_pkg: dict[str, str] = {}
    for edge in engine.db.all_edges():
        if edge.kind == "BUILDS":
            target_pkg[edge.src] = edge.dst

    roots: list[dict[str, Any]] = []
    for repo in sorted(by_repo):
        members = by_repo[repo]
        packages = [n for n in members if n.kind == "package"]
        targets = [n for n in members if n.kind == "target"]
        if packages or targets:
            roots.append(_package_tree(repo, packages, targets, target_pkg))
        else:
            roots.append(_file_tree(repo, members))
    return {"roots": roots}


# -- clusters (hierarchical graph) ----------------------------------------
def _cluster_index(
    nodes: list[Node],
) -> tuple[dict[str, tuple[str, ...]], dict[tuple[str, ...], int]]:
    """Per-node location path and per-prefix symbol counts for clustering."""

    loc: dict[str, tuple[str, ...]] = {}
    sym_count: dict[tuple[str, ...], int] = {}
    for node in nodes:
        repo = node.repo or "workspace"
        parts = [p for p in (node.file or "").strip("/").split("/") if p]
        path = (repo,) + tuple(parts)
        loc[node.id] = path
        if node.kind == "symbol":
            for i in range(1, len(path) + 1):
                key = path[:i]
                sym_count[key] = sym_count.get(key, 0) + 1
    return loc, sym_count


def _cluster_level(
    nodes: list[Node],
    edges: list[Any],
    node_by_id: dict[str, Node],
    loc: dict[str, tuple[str, ...]],
    sym_count: dict[tuple[str, ...], int],
    scope: tuple[str, ...],
) -> dict[str, Any]:
    """One cluster level: repo -> dir -> ... -> file -> symbol (leaf)."""

    child_paths: dict[str, list[tuple[str, ...]]] = {}
    for node in nodes:
        if node.kind != "symbol":
            continue
        p = loc[node.id]
        if len(p) <= len(scope) or p[:len(scope)] != scope:
            continue
        child_paths.setdefault(p[len(scope)], []).append(p)

    path_str = "/".join(scope)
    parent = "/".join(scope[:-1])
    label = scope[-1] if scope else "workspace"

    if not child_paths:
        symbols = [n for n in nodes if n.kind == "symbol" and loc[n.id] == scope]
        symbol_ids = {n.id for n in symbols}
        return {
            "path": path_str,
            "parent": parent,
            "label": label,
            "leaf": True,
            "clusters": [_node_row(n) for n in symbols],
            "edges": [
                {"src": e.src, "dst": e.dst, "kind": e.kind, "count": 1}
                for e in edges
                if e.src in symbol_ids and e.dst in symbol_ids
            ],
        }

    def cluster_for(seg: str, child_key: tuple[str, ...], is_dir: bool) -> dict[str, Any]:
        cpath = "/".join(child_key)
        ctype = "repo" if not scope else ("dir" if is_dir else "file")
        cid = ("repo:" if ctype == "repo" else ctype + ":") + cpath
        return {"id": cid, "name": seg, "type": ctype,
                "count": sym_count.get(child_key, 0), "path": cpath}

    clusters: list[dict[str, Any]] = []
    child_id: dict[str, str] = {}
    for seg in sorted(child_paths):
        child_key = scope + (seg,)
        is_dir = any(len(p) > len(child_key) for p in child_paths[seg])
        cluster = cluster_for(seg, child_key, is_dir)
        child_id[seg] = cluster["id"]
        clusters.append(cluster)

    def child_of(node: Node) -> str | None:
        p = loc[node.id]
        if len(p) <= len(scope) or p[:len(scope)] != scope:
            return None
        return child_id.get(p[len(scope)])

    # External target: a sibling cluster under the parent scope, else the repo.
    def ext_target(node: Node) -> tuple[str, ...]:
        p = loc[node.id]
        parent = scope[:-1]
        if len(p) > len(parent) and p[:len(parent)] == parent:
            return parent + (p[len(parent)],)
        return (node.repo or "workspace",)

    def ext_id(target: tuple[str, ...]) -> str:
        return ("repo:" if len(target) == 1 else "dir:") + "/".join(target)

    def in_scope(node: Node) -> bool:
        p = loc[node.id]
        return len(p) > len(scope) and p[:len(scope)] == scope

    agg: dict[tuple[str, str], int] = {}
    ext_edges: dict[tuple[str, str], int] = {}
    ext_clusters: dict[tuple[str, ...], str] = {}
    for edge in edges:
        sn = node_by_id.get(edge.src)
        dn = node_by_id.get(edge.dst)
        if sn is None or dn is None:
            continue
        sc = child_of(sn)
        dc = child_of(dn)
        if sc is not None and dc is not None:
            if sc != dc:
                agg[(sc, dc)] = agg.get((sc, dc), 0) + 1
        elif sc is not None:
            if in_scope(dn):
                continue
            t = ext_target(dn)
            eid = ext_id(t)
            ext_clusters[t] = eid
            ext_edges[(sc, eid)] = ext_edges.get((sc, eid), 0) + 1
        elif dc is not None:
            if in_scope(sn):
                continue
            t = ext_target(sn)
            eid = ext_id(t)
            ext_clusters[t] = eid
            ext_edges[(eid, dc)] = ext_edges.get((eid, dc), 0) + 1

    for target, eid in sorted(ext_clusters.items()):
        if any(c["id"] == eid for c in clusters):
            continue
        cpath = "/".join(target)
        ctype = "repo" if len(target) == 1 else "dir"
        clusters.append({"id": eid, "name": target[-1], "type": ctype,
                         "count": sym_count.get(target, 0), "path": cpath, "external": True})

    edge_list = [
        {"src": s, "dst": d, "count": c}
        for (s, d), c in sorted(agg.items(), key=lambda kv: -kv[1])
    ]
    edge_list += [
        {"src": s, "dst": d, "count": c, "external": True}
        for (s, d), c in sorted(ext_edges.items(), key=lambda kv: -kv[1])
    ]

    return {
        "path": path_str,
        "parent": parent,
        "label": label,
        "leaf": False,
        "clusters": clusters,
        "edges": edge_list,
    }


def cluster_payload(engine: QueryEngine, path: str | None = None) -> dict[str, Any]:
    """One level of the hierarchical graph (see :func:`_cluster_level`)."""

    assert engine.db.conn is not None
    nodes = engine.db.all_nodes()
    edges = engine.db.all_edges()
    node_by_id = {n.id: n for n in nodes}
    loc, sym_count = _cluster_index(nodes)
    scope = tuple(p for p in (path or "").split("/") if p)
    return _cluster_level(nodes, edges, node_by_id, loc, sym_count, scope)


def clusters_all(engine: QueryEngine) -> dict[str, dict[str, Any]]:
    """Precompute every cluster level (keyed by scope path) for the static export."""

    assert engine.db.conn is not None
    nodes = engine.db.all_nodes()
    edges = engine.db.all_edges()
    node_by_id = {n.id: n for n in nodes}
    loc, sym_count = _cluster_index(nodes)
    levels: dict[str, dict[str, Any]] = {}
    stack: list[tuple[str, ...]] = [()]
    seen: set[tuple[str, ...]] = set()
    while stack:
        scope = stack.pop()
        if scope in seen:
            continue
        seen.add(scope)
        level = _cluster_level(nodes, edges, node_by_id, loc, sym_count, scope)
        levels["/".join(scope)] = level
        for cluster in level["clusters"]:
            cpath = cluster.get("path")
            if not cpath:
                continue
            child = tuple(cpath.split("/"))
            if child not in seen:
                stack.append(child)
    return levels


# -- relations (per-level graphs: files / symbols / all) --------------------
_KIND_DISPLAY = {
    "CALLS": "call",
    "REFERENCES": "use",
    "INCLUDES": "include",
    "DEFINES": "define",
}


def _display_kind(kind: str) -> str:
    return _KIND_DISPLAY.get(kind, kind.lower())


def relations_payload(
    engine: QueryEngine, mode: str = "files", connectors: bool = False
) -> dict[str, Any]:
    """Flat relation graphs at a chosen granularity.

    ``files``   — one node per file; edges are ``include`` (INCLUDES) plus
                  ``call``/``use`` (CALLS/REFERENCES rolled up to file pairs).
    ``symbols`` — one node per symbol; edges are real ``call``/``use`` pairs.
                  With ``connectors`` only symbols that touch another file are
                  returned (the cross-file/cross-repo bridge nodes).
    ``all``     — repos + files + symbols with every edge (for a clustered,
                  expandable combined view).
    """

    assert engine.db.conn is not None
    nodes = engine.db.all_nodes()
    edges = engine.db.all_edges()
    node_by_id = {n.id: n for n in nodes}

    if mode == "files":
        file_nodes = [n for n in nodes if n.kind == "file"]
        sym_count: dict[str, int] = {}
        for n in nodes:
            if n.kind == "symbol" and n.file:
                sym_count[n.file] = sym_count.get(n.file, 0) + 1
        file_id = {n.file: n.id for n in file_nodes}
        rows = [
            {
                "id": n.id,
                "name": n.file or n.name,
                "repo": n.repo or "workspace",
                "count": sym_count.get(n.file, 0),
                "lang": n.lang,
            }
            for n in file_nodes
        ]
        agg: dict[tuple[str, str, str], int] = {}
        for edge in edges:
            sn = node_by_id.get(edge.src)
            dn = node_by_id.get(edge.dst)
            if sn is None or dn is None:
                continue
            if edge.kind == "INCLUDES":
                if sn.kind == "file" and dn.kind == "file" and sn.id != dn.id:
                    key = (sn.id, dn.id, "include")
                    agg[key] = agg.get(key, 0) + 1
            elif edge.kind in ("CALLS", "REFERENCES"):
                if sn.kind == "symbol" and dn.kind == "symbol" and sn.file != dn.file:
                    sf = file_id.get(sn.file)
                    df = file_id.get(dn.file)
                    if sf and df and sf != df:
                        key = (sf, df, _display_kind(edge.kind))
                        agg[key] = agg.get(key, 0) + 1
        edge_rows = [
            {"src": s, "dst": d, "kind": k, "count": c}
            for (s, d, k), c in sorted(agg.items(), key=lambda kv: -kv[1])
        ]
        return {"mode": mode, "nodes": rows, "edges": edge_rows, "total": len(rows)}

    if mode == "symbols":
        sym_nodes = [n for n in nodes if n.kind == "symbol"]
        if connectors:
            bridge: set[str] = set()
            for edge in edges:
                sn = node_by_id.get(edge.src)
                dn = node_by_id.get(edge.dst)
                if (
                    sn is not None
                    and dn is not None
                    and sn.kind == "symbol"
                    and dn.kind == "symbol"
                    and edge.kind in ("CALLS", "REFERENCES")
                    and sn.file != dn.file
                ):
                    bridge.add(sn.id)
                    bridge.add(dn.id)
            sym_nodes = [n for n in sym_nodes if n.id in bridge]
        ids = {n.id for n in sym_nodes}
        rows = [_node_row(n) for n in sym_nodes]
        edge_rows = [
            {"src": e.src, "dst": e.dst, "kind": _display_kind(e.kind), "count": 1}
            for e in edges
            if e.kind in ("CALLS", "REFERENCES") and e.src in ids and e.dst in ids
        ]
        return {"mode": mode, "nodes": rows, "edges": edge_rows, "total": len(rows)}

    # mode == "all"
    rows = [_node_row(n) for n in nodes if n.kind in ("repo", "file", "symbol")]
    ids = {r["id"] for r in rows}
    edge_rows = [
        {"src": e.src, "dst": e.dst, "kind": _display_kind(e.kind), "count": 1}
        for e in edges
        if e.src in ids and e.dst in ids
    ]
    return {"mode": mode, "nodes": rows, "edges": edge_rows, "total": len(rows)}


def node_detail(engine: QueryEngine, node_id: str) -> dict[str, Any] | None:
    """Rich per-node detail: callers/callees first, then signature/ABI/location."""

    node = engine.db.get_node(node_id)
    if node is None:
        return None
    callers = engine.callers(node_id, limit=101)
    callees = engine.callees(node_id, limit=101)
    return {
        "node": _node_row(node),
        "definition": engine.definition(node_id),
        "callers": callers[:100],
        "callees": callees[:100],
        "callers_truncated": len(callers) > 100,
        "callees_truncated": len(callees) > 100,
    }


def overview_payload(engine: QueryEngine, top_n: int = 12) -> dict[str, Any]:
    """High-level "what is this codebase" summary for the Overview tab."""

    assert engine.db.conn is not None
    nodes = engine.db.all_nodes()
    edges = engine.db.all_edges()
    node_by_id = {n.id: n for n in nodes}

    degree: dict[str, int] = {}
    for edge in edges:
        degree[edge.src] = degree.get(edge.src, 0) + 1
        degree[edge.dst] = degree.get(edge.dst, 0) + 1

    repos: dict[str, dict[str, int]] = {}
    for node in nodes:
        name = node.repo or "workspace"
        counts = repos.setdefault(name, {"files": 0, "symbols": 0, "packages": 0, "targets": 0})
        if node.kind == "file":
            counts["files"] += 1
        elif node.kind == "symbol":
            counts["symbols"] += 1
        elif node.kind == "package":
            counts["packages"] += 1
        elif node.kind == "target":
            counts["targets"] += 1

    deps: dict[str, set[str]] = {}
    for edge in edges:
        src = node_by_id.get(edge.src)
        dst = node_by_id.get(edge.dst)
        if src is None or dst is None:
            continue
        sr = src.repo or "workspace"
        dr = dst.repo or "workspace"
        if sr == dr or dr == "external":
            continue
        deps.setdefault(sr, set()).add(dr)

    repo_list = [
        {
            "name": name,
            "files": repos[name]["files"],
            "symbols": repos[name]["symbols"],
            "packages": repos[name]["packages"],
            "targets": repos[name]["targets"],
            "depends_on": sorted(deps.get(name, [])),
        }
        for name in sorted(repos)
    ]

    top_symbols = sorted(
        (n for n in nodes if n.kind == "symbol"),
        key=lambda n: (-degree.get(n.id, 0), n.qname),
    )[:top_n]
    top_symbol_rows = [
        {
            "id": n.id,
            "name": n.name,
            "repo": n.repo,
            "symbol_kind": n.attrs.get("symbol_kind"),
            "degree": degree.get(n.id, 0),
        }
        for n in top_symbols
    ]

    package_dependents: dict[str, int] = {}
    for edge in edges:
        if edge.kind == "DEPENDS_ON":
            package_dependents[edge.dst] = package_dependents.get(edge.dst, 0) + 1
    top_packages = []
    if package_dependents:
        ranked = sorted(
            ((node_by_id.get(pid), c) for pid, c in package_dependents.items() if pid in node_by_id),
            key=lambda pair: (-pair[1], pair[0].qname),
        )[:top_n]
        top_packages = [
            {"id": n.id, "name": n.name, "repo": n.repo, "dependents": c}
            for n, c in ranked
        ]

    return {
        "stats": engine.db.stats(),
        "repos": repo_list,
        "top_symbols": top_symbol_rows,
        "top_packages": top_packages,
    }


def _read_static(relative: str) -> str:
    return (STATIC_DIR / relative).read_text(encoding="utf-8")


def _js_safe(obj: Any) -> str:
    return canonical_json(obj).replace("<", "\\u003c")


def export_html(engine: QueryEngine, limit: int = 400) -> str:
    """Render a standalone, fully self-contained viewer (no API, no network)."""

    data = _js_safe({
        "graph": graph_payload(engine, limit),
        "tree": tree_payload(engine),
        "overview": overview_payload(engine),
        "clusters": clusters_all(engine),
        "relations": {
            "files": relations_payload(engine, "files"),
            "symbols": relations_payload(engine, "symbols", connectors=False),
        },
    })
    css = _read_static("viewer.css")
    vis = _read_static("vendor/vis-network.min.js")
    d3 = _read_static("vendor/d3.min.js")
    mermaid = _read_static("vendor/mermaid.min.js")
    viewer = _read_static("viewer.js")
    title = "principle graph"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
<script>{vis}</script>
<script>{d3}</script>
<script>{mermaid}</script>
</head>
<body>
<header>
  <h1>PRINCIPLE</h1>
  <nav class="tabs" role="tablist" aria-label="views">
    <button data-tab="overview" class="active" role="tab" aria-selected="true">Overview</button>
    <button data-tab="explore" role="tab" aria-selected="false">Explore</button>
    <button data-tab="graph" role="tab" aria-selected="false">Graph</button>
  </nav>
  <span class="spacer"></span>
  <span class="hint" id="hint"></span>
</header>
<div id="main">
  <div id="canvas">
    <section id="tab-overview" class="tab active"><div id="overview"></div></section>
    <section id="tab-explore" class="tab">
      <div class="explore-shell">
        <section class="explore-sidebar" aria-label="Explore codebase">
          <label for="explore-search">Search files and symbols</label>
          <input id="explore-search" type="search" autocomplete="off" placeholder="Search files and symbols…">
          <p class="explore-export-note" role="note">Standalone relationships are limited to data embedded in this export.</p>
          <div id="explore-results" role="listbox" aria-label="Search results" aria-live="polite"></div>
          <div id="explore-tree" aria-label="Project hierarchy"></div>
        </section>
        <main id="explore-main">
          <div id="explore-empty" class="empty">Search for a file or symbol, or browse the project hierarchy.</div>
          <section id="explore-selected" hidden>
            <h2 id="explore-title"></h2>
            <p id="explore-location"></p>
            <section aria-labelledby="explore-callers-heading">
              <h3 id="explore-callers-heading">Callers</h3>
              <div id="explore-callers"></div>
            </section>
            <section aria-labelledby="explore-callees-heading">
              <h3 id="explore-callees-heading">Callees</h3>
              <div id="explore-callees"></div>
            </section>
          </section>
          <button id="explore-map-toggle" type="button" aria-controls="explore-map" aria-expanded="false" hidden>Show local map</button>
          <div id="explore-map" role="region" hidden aria-label="Local relationship map"></div>
        </main>
      </div>
    </section>
    <section id="tab-graph" class="tab">
      <div id="cluster-bar" hidden>
        <button id="cluster-back" type="button" aria-label="Back up one level">← back</button>
        <div id="cluster-crumbs"></div>
      </div>
      <div id="gbar">
        <div id="level-switch" role="tablist" aria-label="Graph level">
          <button data-level="repos" class="active" type="button" role="tab" aria-selected="true">Repos</button>
          <button data-level="files" type="button" role="tab" aria-selected="false">Files</button>
          <button data-level="symbols" type="button" role="tab" aria-selected="false">Symbols</button>
          <button data-level="all" type="button" role="tab" aria-selected="false">All</button>
        </div>
        <input id="search" type="search" placeholder="Search graph…" aria-label="Search graph">
        <select id="color-by" aria-label="Color by">
          <option value="type">By type</option>
          <option value="repo">By repo</option>
        </select>
        <button id="show-all" type="button">show more</button>
        <span id="gstatus" class="gstatus"></span>
      </div>
      <div id="graph"></div>
      <div id="legend"></div>
    </section>
  </div>
</div>
<script>window.__PRINCIPLE_DATA__={data};</script>
<script>{viewer}</script>
</body>
</html>
"""


def _locked(method):
    """Serialize access to the shared SQLite connection across handler threads."""

    def wrapped(self, *args, **kwargs):
        with self.server.db_lock:
            return method(self, *args, **kwargs)

    return wrapped


def _safe_path(path: str) -> str | None:
    decoded = unquote(path)
    if "\x00" in decoded or "\\" in decoded:
        return None
    if any(part == ".." for part in decoded.split("/")):
        return None
    return decoded


def make_handler(engine: QueryEngine) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"principle/{__version__}"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = canonical_json(payload).encode("utf-8")
            if len(body) > MAX_RESPONSE_BYTES:
                body = canonical_json(
                    {
                        "truncated": True,
                        "original_bytes": len(body),
                        "limit_bytes": MAX_RESPONSE_BYTES,
                    }
                ).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Principle-Truncated", "1")
                self.end_headers()
                self.wfile.write(body)
                return
            self._send(status, body, "application/json; charset=utf-8")

        def _error(self, status: int, message: str) -> None:
            self._send_json({"error": message, "status": status}, status=status)

        def _method_not_allowed(self) -> None:
            self._send_json({"error": "GET only", "status": 405}, status=405)

        def do_POST(self) -> None:  # noqa: N802
            self._method_not_allowed()

        def do_PUT(self) -> None:  # noqa: N802
            self._method_not_allowed()

        def do_DELETE(self) -> None:  # noqa: N802
            self._method_not_allowed()

        def do_PATCH(self) -> None:  # noqa: N802
            self._method_not_allowed()

        @_locked
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlsplit(self.path)
            path = _safe_path(parsed.path)
            if path is None:
                self._error(403, "path traversal rejected")
                return
            params = parse_qs(parsed.query, keep_blank_values=True)
            try:
                if path == "/":
                    self._send(200, HTML_PAGE.encode("utf-8"), "text/html; charset=utf-8")
                    return
                if path in STATIC_FILES:
                    relative, content_type = STATIC_FILES[path]
                    self._send(200, _read_static(relative).encode("utf-8"), content_type)
                    return
                if path == "/api/stats":
                    self._send_json(engine.stats())
                    return
                if path == "/api/overview":
                    self._send_json(overview_payload(engine))
                    return
                if path == "/api/tree":
                    self._send_json(tree_payload(engine))
                    return
                if path == "/api/search":
                    query = params.get("q", [""])[0]
                    kind = params.get("kind", [None])[0]
                    limit = _query_int(params, "limit", 50, 1, 500)
                    if not query:
                        self._send_json({"query": query, "count": 0, "truncated": False, "symbols": []})
                        return
                    nodes = engine.db.search(query, kind=kind, limit=limit + 1)
                    truncated = len(nodes) > limit
                    rows = [_node_row(node) for node in nodes[:limit]]
                    self._send_json(
                        {
                            "query": query,
                            "kind": kind,
                            "count": len(rows),
                            "truncated": truncated,
                            "symbols": rows,
                        }
                    )
                    return
                if path.startswith("/api/node/"):
                    node_id = unquote(path[len("/api/node/"):])
                    if not node_id:
                        self._error(400, "missing node id")
                        return
                    detail = node_detail(engine, node_id)
                    if detail is None:
                        self._error(404, "node not found")
                        return
                    self._send_json(detail)
                    return
                if path.startswith("/api/symbol/"):
                    node_id = unquote(path[len("/api/symbol/"):])
                    if not node_id:
                        self._error(400, "missing symbol id")
                        return
                    node = engine.db.get_node(node_id)
                    if node is None:
                        self._error(404, "symbol not found")
                        return
                    definition = engine.definition(node_id)
                    references = engine.references(node.qname, limit=100)
                    self._send_json(
                        {
                            "node": node.as_dict(),
                            "definition": definition,
                            "references": references,
                        }
                    )
                    return
                if path.startswith("/api/impact/"):
                    node_id = unquote(path[len("/api/impact/"):])
                    if not node_id:
                        self._error(400, "missing symbol id")
                        return
                    depth = _query_int(params, "depth", 2, 1, 10)
                    self._send_json(engine.impact(node_id, depth=depth))
                    return
                if path == "/api/deps":
                    name = params.get("name", [""])[0]
                    if not name:
                        self._error(400, "missing package name")
                        return
                    reverse = params.get("reverse", ["0"])[0] in {"1", "true", "yes"}
                    depth = _query_int(params, "depth", 3, 1, 10)
                    self._send_json(engine.deps(name, reverse=reverse, depth=depth))
                    return
                if path == "/api/clusters":
                    self._send_json(cluster_payload(engine, params.get("path", [None])[0]))
                    return
                if path == "/api/relations":
                    mode = params.get("mode", ["files"])[0]
                    if mode not in ("files", "symbols", "all"):
                        self._error(400, "mode must be files, symbols or all")
                        return
                    connectors = params.get("connectors", ["0"])[0] in {"1", "true", "yes"}
                    self._send_json(relations_payload(engine, mode, connectors))
                    return
                if path == "/api/graph":
                    limit = _query_int(params, "limit", 200, 1, MAX_GRAPH_NODES)
                    self._send_json(graph_payload(engine, limit))
                    return
                self._error(404, "not found")
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


def make_server(
    engine: QueryEngine, host: str = "127.0.0.1", port: int = 8765
) -> ThreadingHTTPServer:
    """Build (but do not start) an HTTP server bound to ``host:port``."""

    server = ThreadingHTTPServer((host, port), make_handler(engine))
    server.daemon_threads = True
    server.db_lock = threading.Lock()
    return server


def serve(
    engine: QueryEngine,
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    log: Callable[[str], None] | None = None,
) -> int:
    """Serve the read-only viewer until interrupted; returns 0."""

    server = make_server(engine, host, port)
    bound_host, bound_port = server.server_address[:2]
    emit = log or _log
    emit(f"http://{bound_host}:{bound_port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
