"""Static OpenWrt Makefile parser producing package and target nodes.

Implements SPEC section 4 ``openwrt``.  Nothing here executes ``make`` or a
shell; every value comes from a line-based static parse.  ``define Package``
blocks become package nodes, ``define KernelPackage`` blocks become ``kmod-``
prefixed package nodes (their real OpenWrt package name), and top-level
``$(eval $(call BuildPackage,...))`` / ``KernelPackage`` calls become targets.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from ..model import Edge, Node, canonical_json, make_edge, make_node


SKIP_DIRS = {".git", ".principle", "__pycache__"}
MAKEFILE_NAME = "Makefile"
MAKEFILE_SUFFIX = ".mk"

_DEFINE = re.compile(r"^[ \t]*define[ \t]+(.+?)[ \t]*$")
_ENDEF = re.compile(r"^[ \t]*endef\b")
_ASSIGN = re.compile(
    r"^[ \t]*(?:export[ \t]+)?([A-Za-z0-9_.+\-]+)[ \t]*(\+=|:=|\?=|=)[ \t]*(.*)$"
)
_PACKAGE_DEFINE = re.compile(r"^(Kernel)?Package/([^/\s]+)$")
_BUILD_PACKAGE = re.compile(
    r"\$\(\s*eval\s+\$\(\s*call\s+BuildPackage\s*,\s*([^,()]+?)\s*\)\s*\)"
)
_BUILD_KERNEL_PACKAGE = re.compile(
    r"\$\(\s*eval\s+\$\(\s*call\s+KernelPackage\s*,\s*([^,()]+?)\s*\)\s*\)"
)
_DEP_NAME = re.compile(r"^[A-Za-z0-9_.+\-]+$")
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class OpenWrtResult:
    """Nodes, edges and counters produced by one OpenWrt parse."""

    nodes: list[Node]
    edges: list[Edge]
    stats: dict[str, int]


@dataclass
class _Block:
    """One ``define`` ... ``endef`` block."""

    name: str
    line: int
    end_line: int = 0
    body: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class _PackageRecord:
    """Intermediate package definition before nodes/edges are materialised."""

    name: str
    file: str
    line: int
    end_line: int
    attrs: dict[str, object]
    deps: list[tuple[str, str | None, str]] = field(default_factory=list)
    conditions: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    dep_line: int = 0
    provides_line: int = 0


# -- low level text helpers ------------------------------------------------


def _strip_comment(line: str) -> str:
    """Remove an unescaped ``#`` comment, ignoring macro bodies."""

    out: list[str] = []
    i = 0
    depth = 0
    n = len(line)
    while i < n:
        if line[i] == "\\" and i + 1 < n:
            out.append(line[i : i + 2])
            i += 2
            continue
        if line.startswith("$(", i) or line.startswith("${", i):
            depth += 1
            out.append(line[i : i + 2])
            i += 2
            continue
        ch = line[i]
        if depth and ch in ")}":
            depth -= 1
        if ch == "#" and depth == 0:
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _ends_with_continuation(line: str) -> bool:
    match = re.search(r"\\+$", line)
    return bool(match) and len(match.group(0)) % 2 == 1


def _logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Yield ``(first_physical_line, joined_text)`` for logical make lines."""

    physical = text.splitlines()
    i = 0
    while i < len(physical):
        start = i + 1
        parts: list[str] = []
        current = physical[i]
        while True:
            stripped = _strip_comment(current).rstrip()
            continued = _ends_with_continuation(stripped)
            if continued:
                stripped = stripped[:-1].rstrip()
            parts.append(stripped)
            i += 1
            if not continued or i >= len(physical):
                break
            current = physical[i]
        yield start, " ".join(part for part in parts if part)


def _strip_macros(text: str) -> str:
    """Drop ``$(...)`` / ``${...}`` bodies, returning a plain string."""

    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("$(", i) or text.startswith("${", i):
            depth = 0
            j = i + 1
            while j < n:
                ch = text[j]
                if ch in "({":
                    depth += 1
                elif ch in ")}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            i = j
            out.append(" ")
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _clean(value: str) -> str:
    """Collapse whitespace and strip macros/quotes from a metadata value."""

    cleaned = _WHITESPACE.sub(" ", _strip_macros(value)).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in "\"'":
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _words(value: str) -> list[str]:
    """Split a make value into quote-stripped, macro-free words."""

    words: list[str] = []
    for raw in value.split():
        token = _strip_macros(raw.strip().strip("\"'")).strip().strip("\"'")
        if token:
            words.append(token)
    return words


# -- structure parsing -----------------------------------------------------


def _parse_assignments(
    lines: list[tuple[int, str]],
) -> tuple[dict[str, str], dict[str, int]]:
    """Parse make variable assignments, honouring ``= := += ?=``."""

    values: dict[str, str] = {}
    locations: dict[str, int] = {}
    for lineno, line in lines:
        match = _ASSIGN.match(line)
        if not match:
            continue
        name, op, raw = match.groups()
        value = raw.strip()
        locations.setdefault(name, lineno)
        if op == "?=":
            values.setdefault(name, value)
        elif op == "+=":
            values[name] = (values.get(name, "") + " " + value).strip()
        else:
            values[name] = value
    return values, locations


def _split_blocks(
    logical: list[tuple[int, str]],
) -> tuple[list[_Block], list[tuple[int, str]]]:
    """Separate top-level ``define`` blocks from top-level statements."""

    blocks: list[_Block] = []
    top: list[tuple[int, str]] = []
    stack: list[_Block] = []
    for lineno, line in logical:
        define = _DEFINE.match(line)
        if define:
            stack.append(_Block(name=define.group(1).strip(), line=lineno))
            continue
        if _ENDEF.match(line):
            if stack:
                block = stack.pop()
                block.end_line = lineno
                if not stack:
                    blocks.append(block)
            continue
        if stack:
            stack[-1].body.append((lineno, line))
        else:
            top.append((lineno, line))
    # Close any unbalanced define at EOF deterministically.
    while stack:
        block = stack.pop()
        block.end_line = block.end_line or block.line
        if not stack:
            blocks.append(block)
    return blocks, top


def _parse_dep_tokens(
    value: str,
) -> tuple[list[tuple[str, str | None, str]], list[str]]:
    """Tokenise a DEPENDS value per SPEC section 4.

    Returns ``(dependencies, conditions)`` where a dependency is
    ``(name, condition_or_None, original_token)``.
    """

    deps: list[tuple[str, str | None, str]] = []
    conditions: list[str] = []
    for raw in value.split():
        token = _strip_macros(raw.strip().strip("\"'")).strip().strip("\"'")
        if not token:
            continue
        body = token[1:].strip() if token.startswith("+") else token
        if not body:
            continue
        condition: str | None = None
        dep: str | None = None
        if body.startswith("@"):
            condition = body[1:].strip()
        elif ":" in body:
            left, right = body.split(":", 1)
            condition = left.strip().lstrip("@").strip()
            dep = right.strip()
        else:
            dep = body
        if condition is not None:
            condition = condition.strip().strip("\"'").strip() or None
        if dep is not None:
            dep = dep.strip().strip("\"'").strip() or None
        if dep and _DEP_NAME.match(dep):
            deps.append((dep, condition, token))
        elif condition:
            conditions.append(condition)
    return deps, conditions


def _parse_names(value: str) -> list[str]:
    """Parse PROVIDES/CONFLICTS style name lists."""

    names: list[str] = []
    for word in _words(value):
        name = word.lstrip("@+").split("=", 1)[0].strip()
        if name and _DEP_NAME.match(name):
            names.append(name)
    return sorted(set(names))


def _package_record(
    block: _Block,
    file_rel: str,
    globals_: dict[str, str],
    global_lines: dict[str, int],
) -> _PackageRecord | None:
    """Turn one ``define Package/*`` block into a record (or ``None``)."""

    match = _PACKAGE_DEFINE.match(block.name)
    if match is None:
        return None
    kernel, raw_name = match.group(1), match.group(2)
    if not raw_name or any(ch in raw_name for ch in "$({}):
        return None
    name = raw_name if not kernel or raw_name.startswith("kmod-") else f"kmod-{raw_name}"

    local, local_lines = _parse_assignments(block.body)

    def pick(key: str, fallback_key: str = "") -> str:
        if key in local:
            return _clean(local[key])
        return _clean(globals_.get(fallback_key or key, ""))

    deps, conditions = _parse_dep_tokens(local.get("DEPENDS", ""))
    attrs: dict[str, object] = {
        "title": _clean(local.get("TITLE", "")),
        "section": _clean(local.get("SECTION", "")),
        "category": _clean(local.get("CATEGORY", "")),
        "submenu": _clean(local.get("SUBMENU", "")),
        "version": pick("VERSION", "PKG_VERSION"),
        "release": pick("RELEASE", "PKG_RELEASE"),
        "license": _clean(globals_.get("PKG_LICENSE", "")),
        "maintainer": pick("MAINTAINER", "PKG_MAINTAINER"),
        "src": _clean(globals_.get("PKG_SOURCE", "")),
        "url": pick("URL", "PKG_SOURCE_URL"),
        "provides": _parse_names(local.get("PROVIDES", "")),
        "conflicts": _parse_names(local.get("CONFLICTS", "")),
        "variant": _clean(local.get("VARIANT", "")),
        "conditions": sorted(set(conditions)),
    }
    return _PackageRecord(
        name=name,
        file=file_rel,
        line=block.line,
        end_line=block.end_line or block.line,
        attrs=attrs,
        deps=deps,
        conditions=sorted(set(conditions)),
        provides=list(attrs["provides"]),  # type: ignore[arg-type]
        dep_line=local_lines.get("DEPENDS", global_lines.get("DEPENDS", block.line)),
        provides_line=local_lines.get("PROVIDES", block.line),
    )


def _candidate_files(root: Path) -> list[Path]:
    """Return sorted ``package/**/Makefile`` and ``package/**/*.mk`` files."""

    package = root / "package"
    if not package.is_dir():
        return []
    found: list[Path] = []
    for current, dirs, files in os.walk(package):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for filename in sorted(files):
            if filename == MAKEFILE_NAME or filename.endswith(MAKEFILE_SUFFIX):
                found.append(Path(current) / filename)
    found.sort(key=lambda path: path.relative_to(root).as_posix())
    return found


# -- public API ------------------------------------------------------------


def is_openwrt_repo(root: Path) -> bool:
    """Return True when ``root`` looks like an OpenWrt source tree."""

    root = Path(root)
    return (root / "rules.mk").is_file() and (root / "package").is_dir()


def parse_openwrt_repo(root: Path, repo: str = "openwrt") -> OpenWrtResult:
    """Statically parse an OpenWrt tree into package/target graph data."""

    root = Path(root)
    records: list[_PackageRecord] = []
    targets: dict[str, tuple[str, int]] = {}
    files_scanned = 0

    for path in _candidate_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files_scanned += 1
        if text.startswith("\ufeff"):
            text = text[1:]
        file_rel = path.relative_to(root).as_posix()
        logical = list(_logical_lines(text))
        blocks, top = _split_blocks(logical)
        globals_, global_lines = _parse_assignments(top)

        for block in blocks:
            record = _package_record(block, file_rel, globals_, global_lines)
            if record is not None:
                records.append(record)

        for lineno, line in top:
            for match in _BUILD_PACKAGE.finditer(line):
                name = _clean(match.group(1))
                if name and _DEP_NAME.match(name):
                    targets.setdefault(name, (file_rel, lineno))
            for match in _BUILD_KERNEL_PACKAGE.finditer(line):
                name = _clean(match.group(1))
                if name and _DEP_NAME.match(name):
                    target = name if name.startswith("kmod-") else f"kmod-{name}"
                    targets.setdefault(target, (file_rel, lineno))

    records.sort(key=lambda record: (record.file, record.line, record.name))

    package_nodes: dict[str, Node] = {}
    for record in records:
        if record.name in package_nodes:
            continue
        package_nodes[record.name] = make_node(
            "package",
            record.name,
            f"{repo}:package:{record.name}",
            repo,
            file=record.file,
            line=record.line,
            end_line=record.end_line,
            lang="make",
            attrs=record.attrs,
        )

    virtual_nodes: dict[str, Node] = {}
    for record in records:
        if record.name not in package_nodes:
            continue
        for provide in record.provides:
            if provide in package_nodes or provide in virtual_nodes:
                continue
            virtual_nodes[provide] = make_node(
                "package",
                provide,
                f"{repo}:package:{provide}",
                repo,
                file=None,
                line=None,
                lang="make",
                attrs={"virtual": True},
            )

    external_nodes: dict[str, Node] = {}

    def external(dep: str) -> Node:
        node = external_nodes.get(dep)
        if node is None:
            node = make_node(
                "package",
                dep,
                f"{repo}:package:{dep}",
                "external",
                file=None,
                line=None,
                lang="make",
                attrs={"unresolved": True},
            )
            external_nodes[dep] = node
        return node

    target_nodes: dict[str, Node] = {}
    for name in sorted(targets):
        file_rel, lineno = targets[name]
        target_nodes[name] = make_node(
            "target",
            name,
            f"{repo}:target:{name}",
            repo,
            file=file_rel,
            line=lineno,
            lang="make",
            attrs={},
        )

    edges: list[Edge] = []
    edge_index: dict[tuple[str, str, str, str, int], Edge] = {}

    def add_edge(edge: Edge) -> None:
        key = (edge.src, edge.dst, edge.kind, edge.file or "", edge.line or 0)
        existing = edge_index.get(key)
        if existing is None:
            edge_index[key] = edge
            edges.append(edge)
            return
        condition = edge.attrs.get("condition")
        if condition:
            merged = existing.attrs.setdefault("conditions", [])
            if isinstance(merged, list) and condition not in merged:
                merged.append(condition)
                merged.sort()
            existing.attrs.setdefault("condition", condition)

    for record in records:
        node = package_nodes.get(record.name)
        if node is None:
            continue
        for dep, condition, token in record.deps:
            dst = package_nodes.get(dep) or virtual_nodes.get(dep) or external(dep)
            attrs: dict[str, object] = {"token": token, "conditions": []}
            if condition:
                attrs["condition"] = condition
                attrs["conditions"] = [condition]
            add_edge(
                make_edge(
                    node.id,
                    dst.id,
                    "DEPENDS_ON",
                    repo=repo,
                    file=record.file,
                    line=record.dep_line,
                    attrs=attrs,
                )
            )
        for provide in record.provides:
            dst = package_nodes.get(provide) or virtual_nodes.get(provide)
            if dst is None:
                continue
            add_edge(
                make_edge(
                    node.id,
                    dst.id,
                    "PROVIDES",
                    repo=repo,
                    file=record.file,
                    line=record.provides_line,
                    attrs={"virtual": provide in virtual_nodes},
                )
            )

    for name, target in target_nodes.items():
        package = package_nodes.get(name)
        if package is None:
            continue
        file_rel, lineno = targets[name]
        add_edge(
            make_edge(
                target.id,
                package.id,
                "BUILDS",
                repo=repo,
                file=file_rel,
                line=lineno,
                attrs={},
            )
        )

    all_nodes = [
        *package_nodes.values(),
        *target_nodes.values(),
        *virtual_nodes.values(),
        *external_nodes.values(),
    ]
    all_nodes.sort(
        key=lambda node: (node.kind, node.qname, node.file or "", node.line or 0)
    )
    edges.sort(
        key=lambda edge: (
            edge.src,
            edge.dst,
            edge.kind,
            edge.file or "",
            edge.line or 0,
        )
    )

    stats = {
        "files_scanned": files_scanned,
        "packages": len(package_nodes),
        "targets": len(target_nodes),
        "dep_edges": sum(1 for edge in edges if edge.kind == "DEPENDS_ON"),
        "unresolved_deps": len(external_nodes),
        "provides_edges": sum(1 for edge in edges if edge.kind == "PROVIDES"),
    }
    return OpenWrtResult(nodes=all_nodes, edges=edges, stats=stats)


def ingest_openwrt(db: object, root: Path, repo: str = "openwrt") -> dict[str, int]:
    """Parse ``root`` and push the result through a DB-like adapter."""

    result = parse_openwrt_repo(root, repo)
    try:
        upsert_nodes = db.upsert_nodes  # type: ignore[attr-defined]
        upsert_edges = db.upsert_edges  # type: ignore[attr-defined]
    except AttributeError as exc:
        raise AttributeError(
            "db must provide upsert_nodes(iterable) and upsert_edges(iterable)"
        ) from exc
    upsert_nodes(result.nodes)
    upsert_edges(result.edges)
    set_meta = getattr(db, "set_meta_json", None)
    if callable(set_meta):
        set_meta("openwrt.packages", result.stats["packages"])
        set_meta("openwrt.dep_edges", result.stats["dep_edges"])
        set_meta("openwrt.files", result.stats["files_scanned"])
        set_meta("openwrt.stats", result.stats)
    commit = getattr(db, "commit", None)
    if callable(commit):
        commit()
    return result.stats
