"""Core graph types and stable identifier helpers.

Everything emitted by this module is deterministic: identifiers come from
sha1 of a fixed field order and JSON is serialised with sorted keys.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


SCHEMA_VERSION = "1"


def canonical_json(value: Any) -> str:
    """Serialise ``value`` as canonical JSON (sorted keys, no spaces)."""

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def stable_id(kind: str, qname: str, repo: str, file: str | None) -> str:
    """Return the SPEC section 2 identifier for a node.

    ``id = kind + ":" + sha1(f"{kind}|{qname}|{repo}|{file or ''}")[:16]``
    """

    digest = hashlib.sha1(f"{kind}|{qname}|{repo}|{file or ''}".encode("utf-8")).hexdigest()
    return f"{kind}:{digest[:16]}"


@dataclass
class Node:
    """A graph node mirroring one ``nodes`` row."""

    id: str
    kind: str
    name: str
    qname: str
    repo: str
    file: str | None = None
    line: int | None = None
    col: int | None = None
    end_line: int | None = None
    lang: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)

    def attrs_json(self) -> str:
        return canonical_json(self.attrs)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "qname": self.qname,
            "repo": self.repo,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "end_line": self.end_line,
            "lang": self.lang,
            "attrs": self.attrs,
        }


@dataclass
class Edge:
    """A graph edge mirroring one ``edges`` row."""

    src: str
    dst: str
    kind: str
    repo: str | None = None
    file: str | None = None
    line: int | None = None
    col: int | None = None
    attrs: dict[str, Any] = field(default_factory=dict)

    def attrs_json(self) -> str:
        return canonical_json(self.attrs)

    def as_dict(self) -> dict[str, Any]:
        return {
            "src": self.src,
            "dst": self.dst,
            "kind": self.kind,
            "repo": self.repo,
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "attrs": self.attrs,
        }


def make_node(
    kind: str,
    name: str,
    qname: str,
    repo: str,
    *,
    file: str | None = None,
    line: int | None = None,
    col: int | None = None,
    end_line: int | None = None,
    lang: str | None = None,
    attrs: dict[str, Any] | None = None,
) -> Node:
    """Build a node, deriving its stable identifier from the SPEC formula."""

    return Node(
        id=stable_id(kind, qname, repo, file),
        kind=kind,
        name=name,
        qname=qname,
        repo=repo,
        file=file,
        line=line,
        col=col,
        end_line=end_line,
        lang=lang,
        attrs=attrs or {},
    )


def make_symbol(
    repo: str,
    qname: str,
    name: str,
    file: str,
    *,
    line: int | None = None,
    col: int | None = None,
    end_line: int | None = None,
    lang: str | None = None,
    attrs: dict[str, Any] | None = None,
) -> Node:
    """Build a symbol node (``kind='symbol'``) with a stable id."""

    return make_node(
        "symbol",
        name,
        qname,
        repo,
        file=file,
        line=line,
        col=col,
        end_line=end_line,
        lang=lang,
        attrs=attrs,
    )


def make_edge(
    src: str,
    dst: str,
    kind: str,
    *,
    repo: str | None = None,
    file: str | None = None,
    line: int | None = None,
    col: int | None = None,
    attrs: dict[str, Any] | None = None,
) -> Edge:
    return Edge(
        src=src,
        dst=dst,
        kind=kind,
        repo=repo,
        file=file,
        line=line,
        col=col,
        attrs=attrs or {},
    )
