"""SQLite graph store: schema, idempotent upserts, search and deterministic dumps."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .model import Edge, Node, SCHEMA_VERSION, canonical_json


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS nodes(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  qname TEXT NOT NULL,
  repo TEXT NOT NULL,
  file TEXT,
  line INTEGER,
  col INTEGER,
  end_line INTEGER,
  lang TEXT,
  attrs TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS edges(
  src TEXT NOT NULL,
  dst TEXT NOT NULL,
  kind TEXT NOT NULL,
  repo TEXT,
  file TEXT,
  line INTEGER,
  col INTEGER,
  attrs TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(src,dst,kind,file,line,col)
);
CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
  id UNINDEXED, name, qname, file, tokenize='unicode61'
);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
CREATE INDEX IF NOT EXISTS idx_nodes_qname ON nodes(qname);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src,kind);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst,kind);
"""


class GraphDB:
    """Thin deterministic wrapper around a graph SQLite database."""

    def __init__(self, path: str | Path, *, check_same_thread: bool = True) -> None:
        self.path = Path(path)
        self.conn: sqlite3.Connection | None = None
        self._check_same_thread = check_same_thread

    # -- lifecycle ---------------------------------------------------------
    def connect(self) -> "GraphDB":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(
            str(self.path), check_same_thread=self._check_same_thread
        )
        self.conn.row_factory = sqlite3.Row
        return self

    def open(self) -> "GraphDB":
        self.connect()
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        return self

    def reset(self) -> None:
        assert self.conn is not None
        self.conn.executescript(
            """
            DROP TABLE IF EXISTS nodes_fts;
            DROP TABLE IF EXISTS edges;
            DROP TABLE IF EXISTS nodes;
            DROP TABLE IF EXISTS meta;
            """
        )
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> "GraphDB":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- meta --------------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        assert self.conn is not None
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def set_meta_json(self, key: str, value: Any) -> None:
        self.set_meta(key, canonical_json(value))

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        assert self.conn is not None
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def get_meta_json(self, key: str, default: Any = None) -> Any:
        raw = self.get_meta(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    # -- upserts -----------------------------------------------------------
    def upsert_node(self, node: Node) -> None:
        assert self.conn is not None
        self.conn.execute(
            "INSERT INTO nodes(id,kind,name,qname,repo,file,line,col,end_line,lang,attrs) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,name=excluded.name,"
            "qname=excluded.qname,repo=excluded.repo,file=excluded.file,line=excluded.line,"
            "col=excluded.col,end_line=excluded.end_line,lang=excluded.lang,attrs=excluded.attrs",
            (
                node.id,
                node.kind,
                node.name,
                node.qname,
                node.repo,
                node.file,
                node.line,
                node.col,
                node.end_line,
                node.lang,
                node.attrs_json(),
            ),
        )
        self.conn.execute("DELETE FROM nodes_fts WHERE id=?", (node.id,))
        self.conn.execute(
            "INSERT INTO nodes_fts(id,name,qname,file) VALUES(?,?,?,?)",
            (node.id, node.name, node.qname, node.file or ""),
        )

    def upsert_edge(self, edge: Edge) -> None:
        assert self.conn is not None
        # NULLs are distinct in SQLite unique indexes; normalise so the
        # PRIMARY KEY actually deduplicates location-less edges.
        file = edge.file if edge.file is not None else ""
        line = edge.line if edge.line is not None else 0
        col = edge.col if edge.col is not None else 0
        self.conn.execute(
            "INSERT OR REPLACE INTO edges(src,dst,kind,repo,file,line,col,attrs) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (edge.src, edge.dst, edge.kind, edge.repo, file, line, col, edge.attrs_json()),
        )

    def commit(self) -> None:
        assert self.conn is not None
        self.conn.commit()

    # -- reads -------------------------------------------------------------
    @staticmethod
    def _node(row: sqlite3.Row) -> Node:
        return Node(
            id=row["id"],
            kind=row["kind"],
            name=row["name"],
            qname=row["qname"],
            repo=row["repo"],
            file=row["file"],
            line=row["line"],
            col=row["col"],
            end_line=row["end_line"],
            lang=row["lang"],
            attrs=json.loads(row["attrs"] or "{}"),
        )

    @staticmethod
    def _edge(row: sqlite3.Row) -> Edge:
        return Edge(
            src=row["src"],
            dst=row["dst"],
            kind=row["kind"],
            repo=row["repo"] or None,
            file=row["file"] or None,
            line=row["line"] or None,
            col=row["col"] or None,
            attrs=json.loads(row["attrs"] or "{}"),
        )

    def get_node(self, node_id: str) -> Node | None:
        assert self.conn is not None
        row = self.conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        return self._node(row) if row else None

    def get_nodes_by_qname(self, qname: str) -> list[Node]:
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT * FROM nodes WHERE qname=? ORDER BY kind,repo,qname,file,id", (qname,)
        ).fetchall()
        return [self._node(r) for r in rows]

    def get_nodes_by_name(self, name: str) -> list[Node]:
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT * FROM nodes WHERE name=? ORDER BY kind,repo,qname,file,id", (name,)
        ).fetchall()
        return [self._node(r) for r in rows]

    def search(self, query: str, kind: str | None = None, limit: int = 20) -> list[Node]:
        assert self.conn is not None
        tokens = re.findall(r"[A-Za-z0-9_]+", query)

        def keep(node: Node) -> bool:
            return kind is None or node.kind == kind or node.attrs.get("symbol_kind") == kind

        result: list[Node] = []
        if tokens:
            match = " AND ".join(f'"{tok}"*' for tok in tokens)
            try:
                rows = self.conn.execute(
                    "SELECT n.* FROM nodes_fts f JOIN nodes n ON n.id=f.id "
                    "WHERE nodes_fts MATCH ? ORDER BY n.kind,n.repo,n.qname,n.file,n.id LIMIT ?",
                    (match, limit * 5),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
            for row in rows:
                candidate = self._node(row)
                if keep(candidate):
                    result.append(candidate)
        if not result:
            like = f"%{query}%"
            rows = self.conn.execute(
                "SELECT * FROM nodes WHERE name LIKE ? OR qname LIKE ? "
                "ORDER BY kind,repo,qname,file,id LIMIT ?",
                (like, like, limit * 5),
            ).fetchall()
            for row in rows:
                candidate = self._node(row)
                if keep(candidate):
                    result.append(candidate)
        return result[:limit]

    def resolve(self, text: str, kinds: Iterable[str] | None = None) -> list[Node]:
        """Resolve user text per SPEC section 5, deterministically ordered."""

        assert self.conn is not None
        allowed = set(kinds) if kinds else None

        def keep(node: Node) -> bool:
            return allowed is None or node.kind in allowed or node.attrs.get("symbol_kind") in allowed

        node = self.get_node(text)
        if node and keep(node):
            return [node]
        found = [n for n in self.get_nodes_by_qname(text) if keep(n)]
        if found:
            return found
        found = [n for n in self.get_nodes_by_name(text) if keep(n)]
        if found:
            return found
        found = [n for n in self.search(text, limit=200) if keep(n)]
        if found:
            return found
        # Substring fallback: filter each page before the global limit so a
        # narrow ``kinds`` filter cannot be starved by unrelated rows.
        like = f"%{text}%"
        page = 200
        offset = 0
        collected: list[Node] = []
        while len(collected) < 200:
            rows = self.conn.execute(
                "SELECT * FROM nodes WHERE name LIKE ? OR qname LIKE ? "
                "ORDER BY kind,repo,qname,file,id LIMIT ? OFFSET ?",
                (like, like, page, offset),
            ).fetchall()
            if not rows:
                break
            for row in rows:
                candidate = self._node(row)
                if keep(candidate):
                    collected.append(candidate)
                    if len(collected) >= 200:
                        break
            offset += len(rows)
        return collected

    def edges_from(self, node_id: str, kinds: Iterable[str] | None = None) -> list[Edge]:
        assert self.conn is not None
        sql = "SELECT * FROM edges WHERE src=?"
        params: list[Any] = [node_id]
        if kinds:
            marks = ",".join("?" for _ in kinds)
            sql += f" AND kind IN ({marks})"
            params.extend(kinds)
        sql += " ORDER BY kind,file,line,col,dst"
        return [self._edge(r) for r in self.conn.execute(sql, params).fetchall()]

    def edges_to(self, node_id: str, kinds: Iterable[str] | None = None) -> list[Edge]:
        assert self.conn is not None
        sql = "SELECT * FROM edges WHERE dst=?"
        params: list[Any] = [node_id]
        if kinds:
            marks = ",".join("?" for _ in kinds)
            sql += f" AND kind IN ({marks})"
            params.extend(kinds)
        sql += " ORDER BY kind,file,line,col,src"
        return [self._edge(r) for r in self.conn.execute(sql, params).fetchall()]

    def all_nodes(self) -> list[Node]:
        assert self.conn is not None
        rows = self.conn.execute("SELECT * FROM nodes ORDER BY id").fetchall()
        return [self._node(r) for r in rows]

    def all_edges(self) -> list[Edge]:
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT * FROM edges ORDER BY src,dst,kind,file,line,col"
        ).fetchall()
        return [self._edge(r) for r in rows]

    # -- deterministic dump ------------------------------------------------
    def norm_dump(self) -> str:
        lines: list[str] = []
        for node in self.all_nodes():
            lines.append(canonical_json(node.as_dict()))
        for edge in self.all_edges():
            lines.append(canonical_json(edge.as_dict()))
        return "\n".join(lines) + ("\n" if lines else "")

    def graph_hash(self) -> str:
        return hashlib.sha256(self.norm_dump().encode("utf-8")).hexdigest()

    def stats(self) -> dict[str, Any]:
        assert self.conn is not None
        kinds: dict[str, int] = {}
        for row in self.conn.execute("SELECT kind,COUNT(*) c FROM nodes GROUP BY kind ORDER BY kind"):
            kinds[row["kind"]] = row["c"]
        edge_kinds: dict[str, int] = {}
        for row in self.conn.execute("SELECT kind,COUNT(*) c FROM edges GROUP BY kind ORDER BY kind"):
            edge_kinds[row["kind"]] = row["c"]
        repos: dict[str, int] = {}
        for row in self.conn.execute(
            "SELECT repo,COUNT(*) c FROM nodes WHERE kind='file' GROUP BY repo ORDER BY repo"
        ):
            repos[row["repo"]] = row["c"]
        total_nodes = self.conn.execute("SELECT COUNT(*) c FROM nodes").fetchone()["c"]
        total_edges = self.conn.execute("SELECT COUNT(*) c FROM edges").fetchone()["c"]
        return {
            "schema_version": SCHEMA_VERSION,
            "nodes": total_nodes,
            "edges": total_edges,
            "kinds": kinds,
            "edge_kinds": edge_kinds,
            "files_by_repo": repos,
            "graph_hash": self.graph_hash(),
        }

    def merge_symbols_by_qname(self) -> int:
        """Collapse external-linkage declarations onto their definition.

        Clang emits one node per declaration; a prototype in a header and the
        definition in a .cpp share a qname but differ by file. For external
        linkage we keep one canonical node (definition preferred, then the
        lexicographically smallest file) and rewrite edges. Internal-linkage
        symbols already carry ``#file`` in the qname and are untouched.
        """

        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT id,qname,repo,file,attrs FROM nodes WHERE kind='symbol' ORDER BY id"
        ).fetchall()
        groups: dict[tuple[str, str], list[sqlite3.Row]] = {}
        for row in rows:
            attrs = json.loads(row["attrs"] or "{}")
            if attrs.get("linkage") == "internal":
                continue
            groups.setdefault((row["repo"], row["qname"]), []).append(row)

        remapped = 0
        for key in sorted(groups):
            members = groups[key]
            if len(members) < 2:
                continue

            def rank(row: sqlite3.Row) -> tuple[int, str, str]:
                attrs = json.loads(row["attrs"] or "{}")
                return (0 if attrs.get("is_definition") else 1, row["file"] or "", row["id"])

            members.sort(key=rank)
            canonical = members[0]["id"]
            for row in members[1:]:
                old = row["id"]
                # ``UPDATE OR REPLACE`` resolves PRIMARY KEY collisions that
                # occur when several declarations' edges collapse onto the
                # same canonical endpoint; the conflicting duplicate is
                # replaced instead of aborting the merge.
                self.conn.execute("UPDATE OR REPLACE edges SET src=? WHERE src=?", (canonical, old))
                self.conn.execute("UPDATE OR REPLACE edges SET dst=? WHERE dst=?", (canonical, old))
                self.conn.execute("DELETE FROM nodes WHERE id=?", (old,))
                self.conn.execute("DELETE FROM nodes_fts WHERE id=?", (old,))
                remapped += 1
        # Rewriting src/dst can create duplicate edges; the PK ignores NULLs
        # so normalise before deduplicating.
        self.conn.execute(
            "DELETE FROM edges WHERE rowid NOT IN "
            "(SELECT MIN(rowid) FROM edges GROUP BY src,dst,kind,file,line,col)"
        )
        # Drop any edge left pointing at a removed declaration.
        self.conn.execute(
            "DELETE FROM edges WHERE src NOT IN (SELECT id FROM nodes) "
            "OR dst NOT IN (SELECT id FROM nodes)"
        )
        return remapped
