"""Deterministic query engine over the graph database (SPEC section 5).

Every method returns plain JSON-serialisable structures with sorted lists and
repository-relative paths only; no timestamps or absolute workspace paths.
"""

from __future__ import annotations

import math
import re
from collections import deque
from pathlib import Path
from typing import Any, Iterable

from .db import GraphDB
from .model import Node

SYMBOL_KINDS = {"symbol"}
HEADER_EXTS = {".h", ".hpp", ".hh", ".hxx", ".inc"}
IMPACT_EDGES = ["CALLS", "REFERENCES", "INHERITS"]
DEP_EDGES = ["DEPENDS_ON"]
CONTEXT_EDGES = {"CALLS", "REFERENCES", "INHERITS", "INCLUDES", "DEFINES"}
WORD_RE = re.compile(r"[A-Za-z0-9_]+")


def estimate_tokens(text: str) -> int:
    """Token estimate mandated by the SPEC: ``ceil(chars / 4)``."""

    return math.ceil(len(text) / 4) if text else 0


def _kind_of(node: Node) -> str:
    return str(node.attrs.get("symbol_kind") or node.kind)


def _is_header(node: Node) -> bool:
    if node.lang == "header":
        return True
    return Path(node.file or "").suffix.lower() in HEADER_EXTS


def _row(node: Node) -> dict[str, Any]:
    """Compact deterministic node summary."""

    return {
        "id": node.id,
        "qname": node.qname,
        "name": node.name,
        "kind": _kind_of(node),
        "file": node.file,
        "line": node.line,
        "col": node.col,
        "signature": node.attrs.get("signature"),
        "repo": node.repo,
    }


def _file_key(repo: str, path: str) -> str:
    return f"{repo}:{path}"


class QueryEngine:
    """Read-only query layer; wrap a connected :class:`GraphDB`."""

    def __init__(
        self,
        db: GraphDB,
        roots: dict[str, str | Path] | None = None,
        workspace: str | Path | None = None,
    ) -> None:
        self.db = db
        self._roots: dict[str, Path] | None = (
            {name: Path(path) for name, path in roots.items()} if roots else None
        )
        self.workspace: Path | None = Path(workspace).resolve() if workspace else None
        self._text_cache: dict[tuple[str, str], str | None] = {}

    # -- resolution --------------------------------------------------------
    def _resolve_nodes(self, text: str, kinds: Iterable[str] | None = None) -> list[Node]:
        return self.db.resolve(text, kinds=kinds)

    def resolve(self, text: str, kinds: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """Resolve user text to compact node rows (deterministic order)."""

        return [_row(node) for node in self._resolve_nodes(text, kinds)]

    def _pick(self, text: str, kinds: Iterable[str] | None = None) -> Node | None:
        direct = self.db.get_node(text)
        if direct is not None:
            return direct
        nodes = self._resolve_nodes(text, kinds=kinds)
        return nodes[0] if nodes else None

    def definition(self, target: str) -> dict[str, Any] | None:
        """Resolve a symbol (or id) to its definition location."""

        direct = self.db.get_node(target)
        candidates: list[Node] = [direct] if direct is not None else []
        if not candidates:
            candidates = self._resolve_nodes(target)
        if not candidates:
            return None

        def rank(node: Node) -> tuple[int, str, str]:
            defines = self.db.edges_to(node.id, ["DEFINES"])
            return (0 if defines else 1, node.qname, node.id)

        node = sorted(candidates, key=rank)[0]
        define_edge = None
        for edge in self.db.edges_to(node.id, ["DEFINES"]):
            define_edge = edge
            break
        file = define_edge.file if define_edge and define_edge.file else node.file
        line = define_edge.line if define_edge and define_edge.line else node.line
        col = define_edge.col if define_edge and define_edge.col else node.col
        result = _row(node)
        result.update(
            {
                "definition_file": file,
                "definition_line": line,
                "definition_col": col,
            }
        )
        return result

    # -- edge listings -----------------------------------------------------
    def _edge_rows(
        self, text: str, direction: str, kinds: list[str], limit: int
    ) -> tuple[list[dict[str, Any]], bool]:
        targets = self._resolve_nodes(text, kinds=SYMBOL_KINDS)
        if not targets:
            return [], False
        rows: list[dict[str, Any]] = []
        for target in targets:
            edges = (
                self.db.edges_to(target.id, kinds)
                if direction == "in"
                else self.db.edges_from(target.id, kinds)
            )
            for edge in edges:
                other_id = edge.src if direction == "in" else edge.dst
                other = self.db.get_node(other_id)
                rows.append(
                    {
                        "edge": edge.as_dict(),
                        "node": other.as_dict() if other else None,
                    }
                )
        rows.sort(
            key=lambda row: (
                row["edge"]["file"] or "",
                row["edge"]["line"] or 0,
                row["edge"]["kind"],
                row["edge"]["src"],
                row["edge"]["dst"],
            )
        )
        return rows[:limit], True

    def references(self, text: str, limit: int = 100) -> list[dict[str, Any]]:
        rows, _ = self._edge_rows(text, "in", ["CALLS", "REFERENCES"], limit)
        return rows

    def callers(self, text: str, limit: int = 100) -> list[dict[str, Any]]:
        rows, _ = self._edge_rows(text, "in", ["CALLS"], limit)
        return rows

    def callees(self, text: str, limit: int = 100) -> list[dict[str, Any]]:
        rows, _ = self._edge_rows(text, "out", ["CALLS"], limit)
        return rows

    # -- traversals --------------------------------------------------------
    def impact(self, text: str, depth: int = 2, limit: int = 200) -> dict[str, Any]:
        """Reverse BFS over CALLS/REFERENCES/INHERITS (+INCLUDES for files)."""

        seeds = self._resolve_nodes(text)
        if not seeds:
            return {"seed": text, "depth": depth, "results": [], "groups": [], "total": 0}
        seed_ids = {node.id for node in seeds}
        file_seed = any(node.kind == "file" for node in seeds)
        edge_kinds = list(IMPACT_EDGES) + (["INCLUDES"] if file_seed else [])

        visited: dict[str, int] = {seed_id: 0 for seed_id in seed_ids}
        via: dict[str, Any] = {}
        frontier = sorted(seed_ids)
        results: list[dict[str, Any]] = []
        distance = 0
        while frontier and distance < depth:
            distance += 1
            next_frontier: list[str] = []
            for node_id in frontier:
                for edge in self.db.edges_to(node_id, edge_kinds):
                    other = edge.src
                    if other in visited:
                        continue
                    visited[other] = distance
                    via[other] = edge
                    next_frontier.append(other)
            next_frontier.sort()
            frontier = next_frontier
            for node_id in frontier:
                node = self.db.get_node(node_id)
                if node is None:
                    continue
                edge = via[node_id]
                results.append(
                    {
                        "distance": distance,
                        "node": node.as_dict(),
                        "via": {
                            "kind": edge.kind,
                            "file": edge.file,
                            "line": edge.line,
                            "src": edge.src,
                            "dst": edge.dst,
                        },
                    }
                )
        results.sort(key=lambda item: (item["distance"], item["node"]["qname"], item["node"]["id"]))
        total = len(results)
        grouped: list[dict[str, Any]] = []
        for item in results[:limit]:
            if not grouped or grouped[-1]["distance"] != item["distance"]:
                grouped.append({"distance": item["distance"], "nodes": []})
            grouped[-1]["nodes"].append(item)
        return {
            "seed": text,
            "depth": depth,
            "results": results[:limit],
            "groups": grouped,
            "total": total,
        }

    def _package_node(self, text: str) -> Node | None:
        node = self._pick(text, kinds=None)
        if node is not None and node.kind == "package":
            return node
        for candidate in self._resolve_nodes(text):
            if candidate.kind == "package":
                return candidate
        for repo in self._repo_names():
            for candidate in self.db.get_nodes_by_qname(f"{repo}:package:{text}"):
                if candidate.kind == "package":
                    return candidate
        for candidate in self.db.get_nodes_by_name(text):
            if candidate.kind == "package":
                return candidate
        return None

    def deps(self, package: str, reverse: bool = False, depth: int = 3) -> dict[str, Any]:
        """BFS over DEPENDS_ON, surfacing edge conditions."""

        seed = self._package_node(package)
        if seed is None:
            return {
                "package": package,
                "reverse": reverse,
                "depth": depth,
                "found": False,
                "results": [],
                "total": 0,
            }
        visited = {seed.id}
        frontier = [seed.id]
        results: list[dict[str, Any]] = []
        distance = 0
        while frontier and distance < depth:
            distance += 1
            next_frontier: list[str] = []
            for node_id in frontier:
                edges = (
                    self.db.edges_to(node_id, DEP_EDGES)
                    if reverse
                    else self.db.edges_from(node_id, DEP_EDGES)
                )
                for edge in edges:
                    other = edge.src if reverse else edge.dst
                    if other in visited:
                        continue
                    visited.add(other)
                    next_frontier.append(other)
                    node = self.db.get_node(other)
                    if node is None:
                        continue
                    conditions = edge.attrs.get("conditions")
                    if not isinstance(conditions, list):
                        single = edge.attrs.get("condition")
                        conditions = [single] if single else []
                    results.append(
                        {
                            "distance": distance,
                            "node": node.as_dict(),
                            "conditions": sorted({str(c) for c in conditions}),
                            "via": {
                                "kind": edge.kind,
                                "file": edge.file,
                                "line": edge.line,
                                "src": edge.src,
                                "dst": edge.dst,
                            },
                        }
                    )
            next_frontier.sort()
            frontier = next_frontier
        results.sort(key=lambda item: (item["distance"], item["node"]["qname"], item["node"]["id"]))
        return {
            "package": package,
            "reverse": reverse,
            "depth": depth,
            "found": True,
            "results": results,
            "total": len(results),
        }

    def path(self, start: str, goal: str) -> dict[str, Any]:
        """Shortest (undirected) path over all edge kinds."""

        first = self._pick(start)
        second = self._pick(goal)
        payload: dict[str, Any] = {
            "from": first.qname if first else start,
            "to": second.qname if second else goal,
            "found": False,
            "nodes": [],
            "edges": [],
        }
        if first is None or second is None:
            return payload
        if first.id == second.id:
            payload.update({"found": True, "nodes": [first.as_dict()]})
            return payload

        prev: dict[str, tuple[str, Any, bool]] = {}
        visited = {first.id}
        queue: deque[str] = deque([first.id])
        while queue:
            current = queue.popleft()
            if current == second.id:
                break
            neighbors: list[tuple[str, Any, bool]] = []
            for edge in self.db.edges_from(current):
                neighbors.append((edge.dst, edge, False))
            for edge in self.db.edges_to(current):
                neighbors.append((edge.src, edge, True))
            neighbors.sort(
                key=lambda item: (
                    item[0],
                    item[1].kind,
                    item[1].file or "",
                    item[1].line or 0,
                )
            )
            for other, edge, backward in neighbors:
                if other in visited:
                    continue
                visited.add(other)
                prev[other] = (current, edge, backward)
                queue.append(other)
        if second.id not in prev:
            return payload

        node_ids: list[str] = [second.id]
        edge_items: list[dict[str, Any]] = []
        cursor = second.id
        while cursor != first.id:
            parent, edge, backward = prev[cursor]
            item = edge.as_dict()
            item["backward"] = backward
            edge_items.append(item)
            node_ids.append(parent)
            cursor = parent
        node_ids.reverse()
        edge_items.reverse()
        nodes = []
        for node_id in node_ids:
            node = self.db.get_node(node_id)
            if node is not None:
                nodes.append(node.as_dict())
        payload.update({"found": True, "nodes": nodes, "edges": edge_items})
        return payload

    # -- context packing ---------------------------------------------------
    def _repo_names(self) -> list[str]:
        assert self.db.conn is not None
        rows = self.db.conn.execute(
            "SELECT DISTINCT repo FROM nodes WHERE kind='repo' ORDER BY repo"
        ).fetchall()
        return [row["repo"] for row in rows]

    def _repo_roots(self) -> dict[str, Path]:
        if self._roots is not None:
            return self._roots
        roots: dict[str, Path] = {}
        base = self.workspace
        if base is None:
            meta_workspace = self.db.get_meta("workspace")
            base = Path(meta_workspace) if meta_workspace else Path.cwd()
        base = Path(base).resolve()
        if not base.is_dir():
            base = Path.cwd().resolve()
        for repo in self._repo_names():
            found: Path | None = None
            for node in self.db.get_nodes_by_name(repo):
                if node.kind != "repo":
                    continue
                attr_path = str(node.attrs.get("path") or repo)
                candidate = (base / attr_path).resolve()
                if candidate.is_dir():
                    found = candidate
                elif not Path(attr_path).is_absolute():
                    candidate = (base / repo).resolve()
                    if candidate.is_dir():
                        found = candidate
                break
            if found is not None:
                roots[repo] = found
        self._roots = roots
        return roots

    def _read_file(self, repo: str, relpath: str) -> str | None:
        key = (repo, relpath)
        if key in self._text_cache:
            return self._text_cache[key]
        root = self._repo_roots().get(repo)
        text: str | None = None
        if root is not None:
            candidate = root / relpath
            try:
                if candidate.is_file():
                    text = candidate.read_text(errors="replace")
            except OSError:
                text = None
        self._text_cache[key] = text
        return text

    def _definition_file(self, node: Node) -> tuple[str, str] | None:
        for edge in self.db.edges_to(node.id, ["DEFINES"]):
            if edge.file:
                return node.repo, edge.file
        if node.file:
            return node.repo, node.file
        return None

    def _distance_map(self, seeds: list[Node], depth: int) -> dict[str, int]:
        distances = {node.id: 0 for node in seeds}
        frontier = sorted(distances)
        distance = 0
        while frontier and distance < depth:
            distance += 1
            next_frontier: list[str] = []
            for node_id in frontier:
                pairs: list[str] = []
                for edge in self.db.edges_from(node_id):
                    if edge.kind in CONTEXT_EDGES:
                        pairs.append(edge.dst)
                for edge in self.db.edges_to(node_id):
                    if edge.kind in CONTEXT_EDGES:
                        pairs.append(edge.src)
                for other in pairs:
                    if other in distances:
                        continue
                    distances[other] = distance
                    next_frontier.append(other)
            next_frontier.sort()
            frontier = next_frontier
        return distances

    def _read_lines(self, repo: str, relpath: str) -> list[str] | None:
        text = self._read_file(repo, relpath)
        if text is None:
            return None
        return text.splitlines()

    def _window_snippets(
        self,
        repo: str,
        relpath: str,
        positions: list[tuple[int, int | None]],
        *,
        radius: int = 3,
        max_lines: int = 60,
    ) -> list[dict[str, Any]]:
        """Definition windows for the seed file(s), capped per file."""

        lines = self._read_lines(repo, relpath)
        if not lines:
            return []
        if not positions:
            positions = [(1, 1 + radius)]
        windows: list[tuple[int, int]] = []
        for line, end_line in positions:
            stop_at = end_line if end_line and end_line >= line else line
            start = max(1, line - radius)
            end = min(len(lines), max(line + radius, stop_at))
            windows.append((start, end))
        windows.sort()
        merged: list[list[int]] = []
        for start, end in windows:
            if merged and start <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        snippets: list[dict[str, Any]] = []
        remaining = max_lines
        for start, end in merged:
            if remaining <= 0:
                break
            end = min(end, start + remaining - 1)
            body = "\n".join(lines[start - 1 : end])
            snippets.append({"file": _file_key(repo, relpath), "line": start, "text": body})
            remaining -= end - start + 1
        return snippets

    def _line_snippet(self, repo: str, relpath: str, line: int) -> dict[str, Any] | None:
        lines = self._read_lines(repo, relpath)
        if not lines or line < 1 or line > len(lines):
            return None
        return {"file": _file_key(repo, relpath), "line": line, "text": lines[line - 1].strip()}

    def _baseline_files(self, terms: list[str], cap: int = 8) -> list[dict[str, Any]]:
        found: set[tuple[str, str]] = set()
        for term in terms:
            for node in self.db.search(term, limit=100):
                if node.kind == "file" and node.file:
                    found.add((node.repo, node.file))
                elif node.file:
                    found.add((node.repo, node.file))
        ordered = sorted(found)[:cap]
        values: list[dict[str, Any]] = []
        for repo, relpath in ordered:
            text = self._read_file(repo, relpath)
            if text is None:
                continue
            values.append(
                {
                    "path": relpath,
                    "repo": repo,
                    "tokens": estimate_tokens(text),
                    "bytes": len(text.encode("utf-8")),
                }
            )
        return values

    def context(
        self,
        symbol: str | None = None,
        task: str | None = None,
        budget: int = 4000,
    ) -> dict[str, Any]:
        """Assemble a compact token-bounded context pack (SPEC section 5).

        Full definition windows are emitted only for seed symbols; neighbours
        contribute one signature line each. Files are ranked by graph distance
        and header/seed-repo preference, and assembly stops before ``budget``.
        """

        seeds: list[Node] = []
        if symbol:
            seeds = self._resolve_nodes(symbol, kinds=SYMBOL_KINDS)
            if not seeds:
                seeds = self._resolve_nodes(symbol)
        if task:
            seen = {node.id for node in seeds}
            for term in WORD_RE.findall(task):
                for node in self.db.search(term, limit=20):
                    if node.id in seen:
                        continue
                    seen.add(node.id)
                    seeds.append(node)

        if not seeds:
            return {
                "seeds": [],
                "files": [],
                "symbols": [],
                "snippets": [],
                "estimated_tokens": 0,
                "baseline_tokens": 0,
                "baseline_files": [],
                "reduction_pct": 0.0,
            }

        seed_repo = seeds[0].repo
        distances = self._distance_map(seeds, depth=2)

        seed_symbols = [node for node in seeds if node.kind == "symbol"]
        seed_symbols.sort(
            key=lambda node: (
                0 if node.attrs.get("is_definition") else 1,
                node.repo,
                node.qname,
                node.id,
            )
        )
        seed_symbols = seed_symbols[:8]
        seed_ids = {node.id for node in seed_symbols}

        seed_order: list[tuple[str, str]] = []
        seed_positions: dict[tuple[str, str], list[tuple[int, int | None]]] = {}
        for node in seed_symbols:
            location = self._definition_file(node)
            if location is None:
                continue
            if location not in seed_positions:
                seed_order.append(location)
                seed_positions[location] = []
            if node.line is not None:
                seed_positions[location].append((node.line, node.end_line))
        for node in seeds:
            if node.kind != "file" or not node.file:
                continue
            location = (node.repo, node.file)
            if location not in seed_positions:
                seed_order.append(location)
                seed_positions[location] = []

        seed_keys = set(seed_positions)
        function_kinds = {"function", "method", "constructor", "destructor", "template_function"}
        neighbours: list[tuple[Node, tuple[str, str]]] = []
        for node_id, distance in distances.items():
            if distance != 1 or node_id in seed_ids:
                continue
            node = self.db.get_node(node_id)
            if node is None or node.kind != "symbol":
                continue
            if node.attrs.get("symbol_kind") not in function_kinds:
                continue
            location = self._definition_file(node)
            if location is None or location in seed_keys or node.line is None:
                continue
            neighbours.append((node, location))
        neighbours.sort(key=lambda item: (0 if item[0].repo == seed_repo else 1, item[0].qname, item[0].id))
        neighbours = neighbours[:6]
        neighbour_by_key: dict[tuple[str, str], list[Node]] = {}
        for node, location in neighbours:
            neighbour_by_key.setdefault(location, []).append(node)

        files: list[dict[str, Any]] = []
        snippets: list[dict[str, Any]] = []
        included_neighbours: list[Node] = []
        file_tokens: dict[tuple[str, str], int] = {}
        file_symbols: dict[tuple[str, str], set[str]] = {}
        seen_snippets: set[tuple[str, int, str]] = set()
        estimated = 0
        exhausted = False

        def add_snippet(location: tuple[str, str], snippet: dict[str, Any]) -> bool:
            nonlocal estimated, exhausted
            dedupe = (snippet["file"], snippet["line"], snippet["text"])
            if dedupe in seen_snippets:
                return True
            cost = estimate_tokens(snippet["text"])
            if estimated + cost > budget:
                if not snippets:
                    allowed = max(0, budget - estimated) * 4
                    trimmed = snippet["text"][:allowed]
                    if not trimmed:
                        exhausted = True
                        return False
                    snippet = dict(snippet)
                    snippet["text"] = trimmed
                    cost = estimate_tokens(trimmed)
                else:
                    exhausted = True
                    return False
            seen_snippets.add(dedupe)
            snippets.append(snippet)
            estimated += cost
            file_tokens[location] = file_tokens.get(location, 0) + cost
            return True

        for location in seed_order:
            positions = seed_positions[location]
            for snippet in self._window_snippets(location[0], location[1], positions):
                if not add_snippet(location, snippet):
                    break
            if exhausted:
                break

        if not exhausted:
            for node, location in neighbours:
                snippet = self._line_snippet(location[0], location[1], node.line or 0)
                if snippet is None:
                    continue
                if not add_snippet(location, snippet):
                    break
                included_neighbours.append(node)

        included_symbols: list[Node] = list(seed_symbols)
        included_symbols.extend(included_neighbours)
        for node in included_symbols:
            location = self._definition_file(node)
            if location is not None:
                file_symbols.setdefault(location, set()).add(node.qname)

        for location in seed_order:
            tokens = file_tokens.get(location, 0)
            if tokens <= 0:
                continue
            files.append(
                {
                    "path": location[1],
                    "repo": location[0],
                    "tokens": tokens,
                    "symbols": sorted(file_symbols.get(location, set())),
                }
            )
        for location in sorted(file_tokens):
            if location in seed_positions or file_tokens[location] <= 0:
                continue
            files.append(
                {
                    "path": location[1],
                    "repo": location[0],
                    "tokens": file_tokens[location],
                    "symbols": sorted(file_symbols.get(location, set())),
                }
            )

        symbol_rows = [
            {**_row(node), "distance": distances.get(node.id, 0)}
            for node in included_symbols
        ]
        symbol_rows.sort(key=lambda row: (row["distance"], row["qname"], row["id"]))

        terms: list[str] = []
        if task:
            terms.extend(WORD_RE.findall(task))
        for node in seed_symbols:
            if node.name:
                terms.append(node.name)
        deduped_terms = sorted({term for term in terms if term})
        baseline = self._baseline_files(deduped_terms)
        baseline_tokens = sum(item["tokens"] for item in baseline)
        reduction = 0.0
        if baseline_tokens:
            reduction = round((baseline_tokens - estimated) / baseline_tokens * 100, 2)

        return {
            "seeds": [_row(node) for node in seeds],
            "files": files,
            "symbols": symbol_rows,
            "snippets": snippets,
            "estimated_tokens": estimated,
            "baseline_tokens": baseline_tokens,
            "baseline_files": baseline,
            "reduction_pct": reduction,
        }

    def stats(self) -> dict[str, Any]:
        return self.db.stats()
