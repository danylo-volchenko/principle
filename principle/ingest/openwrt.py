"""Static OpenWrt Makefile parser producing package and target nodes.

Implements SPEC section 4 ``openwrt``.  Nothing here executes ``make`` or a
shell; every value comes from a line-based static parse.  ``define Package``
blocks become package nodes, ``define KernelPackage`` blocks become ``kmod-``
prefixed package nodes (their real OpenWrt package name), and top-level
``$(eval $(call BuildPackage,...))`` / ``KernelPackage`` calls become targets.
``$(call Package/<name>/Default)`` (and any other known ``define`` block) is
inlined recursively with a cycle guard, and one-line
``Package/<name> = $(call ...)`` definitions are materialised too.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from ..model import Edge, Node, make_edge, make_node


SKIP_DIRS = {".git", ".principle", "__pycache__"}
MAKEFILE_NAME = "Makefile"
MAKEFILE_SUFFIX = ".mk"

_DEFINE = re.compile(r"^[ \t]*define[ \t]+(.+?)[ \t]*$")
_ENDEF = re.compile(r"^[ \t]*endef\b")
_ASSIGN = re.compile(
    r"^[ \t]*(?:export[ \t]+)?([A-Za-z0-9_.\-]+)[ \t]*(\+=|:=|\?=|=)[ \t]*(.*)$"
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
_CALL_NAME = re.compile(r"\$\(\s*call\s+([^,()\s]+)")
_ONE_LINE_PACKAGE = re.compile(
    r"^[ \t]*(Kernel)?Package/([^/\s]+)[ \t]*(?::=|\?=|\+=|=)[ \t]*(\$\(.*)$"
)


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
    provides: list[str] = field(default_factory=list)
    dep_line: int = 0
    provides_line: int = 0


@dataclass
class _ParsedFile:
    """One candidate Makefile after logical-line splitting."""

    rel: str
    blocks: list[_Block]
    top: list[tuple[int, str]]
    globals: dict[str, str]
    called: set[str] = field(default_factory=set)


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


def _call_end(text: str, start: int = 0) -> int | None:
    """Return the index of the ``)`` closing the macro opening at ``start``."""

    if not text.startswith("$(", start):
        return None
    depth = 0
    i = start + 1
    while i < len(text):
        if text.startswith("$(", i) or text.startswith("${", i):
            depth += 1
            i += 2
            continue
        ch = text[i]
        if ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _split_call_args(text: str) -> list[str]:
    """Split a ``$(call ...)`` argument list on top-level commas."""

    parts: list[str] = []
    current: list[str] = []
    depth = 0
    i = 0
    while i < len(text):
        if text.startswith("$(", i) or text.startswith("${", i):
            depth += 1
            current.append(text[i : i + 2])
            i += 2
            continue
        ch = text[i]
        if ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    parts.append("".join(current).strip())
    return parts


def _parse_call(text: str) -> tuple[str, list[str]] | None:
    """Parse a whole-line ``$(call NAME,args...)`` expression."""

    stripped = text.strip()
    if not stripped.startswith("$("):
        return None
    end = _call_end(stripped)
    if end is None or end != len(stripped) - 1:
        return None
    inner = stripped[2:end].strip()
    if not inner.startswith("call"):
        return None
    rest = inner[4:]
    if rest and not rest[0].isspace():
        return None
    rest = rest.strip()
    if not rest:
        return None
    depth = 0
    i = 0
    name_chars: list[str] = []
    while i < len(rest):
        if rest.startswith("$(", i) or rest.startswith("${", i):
            depth += 1
            name_chars.append(rest[i : i + 2])
            i += 2
            continue
        ch = rest[i]
        if ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
        if ch == "," and depth == 0:
            break
        name_chars.append(ch)
        i += 1
    name = "".join(name_chars).strip()
    if not name:
        return None
    args: list[str] = []
    if i < len(rest) and rest[i] == ",":
        args = _split_call_args(rest[i + 1 :])
    return name, args


def _subst_args(text: str, args: list[str]) -> str:
    """Replace ``$(N)`` / ``${N}`` positional references with ``args``."""

    def replace(match: re.Match[str]) -> str:
        index = int(match.group(1))
        if index == 0:
            return ""
        return args[index - 1] if index - 1 < len(args) else ""

    return re.sub(r"\$[({](\d+)[)}]", replace, text)


def _expand_block(
    block: _Block,
    registry: dict[str, _Block],
    args: list[str] | None = None,
    seen: set[str] | None = None,
    out: list[tuple[int, str]] | None = None,
) -> list[tuple[int, str]]:
    """Flatten a block, recursively inlining known ``$(call ...)`` blocks."""

    args = args or []
    seen = seen if seen is not None else set()
    out = out if out is not None else []
    if block.name in seen:
        return out
    seen.add(block.name)
    for lineno, line in block.body:
        expanded = _subst_args(line, args)
        call = _parse_call(expanded)
        if call is not None:
            target = registry.get(call[0])
            if target is not None:
                _expand_block(target, registry, call[1], seen, out)
            continue
        out.append((lineno, expanded))
    seen.discard(block.name)
    return out


def _build_record(
    name: str,
    file_rel: str,
    line: int,
    end_line: int,
    local: dict[str, str],
    local_lines: dict[str, int],
    globals_: dict[str, str],
    dep_line: int | None = None,
    provides_line: int | None = None,
) -> _PackageRecord:
    """Materialise a package record from merged assignments."""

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
        line=line,
        end_line=end_line or line,
        attrs=attrs,
        deps=deps,
        provides=list(attrs["provides"]),  # type: ignore[arg-type]
        dep_line=dep_line if dep_line is not None else local_lines.get("DEPENDS", line),
        provides_line=(
            provides_line
            if provides_line is not None
            else local_lines.get("PROVIDES", line)
        ),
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
    parsed: list[_ParsedFile] = []

    for path in _candidate_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if text.startswith("\ufeff"):
            text = text[1:]
        file_rel = path.relative_to(root).as_posix()
        logical = list(_logical_lines(text))
        blocks, top = _split_blocks(logical)
        globals_, _ = _parse_assignments(top)
        parsed.append(
            _ParsedFile(
                rel=file_rel,
                blocks=blocks,
                top=top,
                globals=globals_,
                called={match.group(1) for match in _CALL_NAME.finditer(text)},
            )
        )
    files_scanned = len(parsed)

    # Cross-file registry so a template defined in one Makefile (for example
    # ``Package/firmware-default``) can be resolved from an included ``.mk``.
    registry: dict[str, _Block] = {}
    for parsed_file in parsed:
        for block in parsed_file.blocks:
            registry.setdefault(block.name, block)

    called_names: set[str] = set()
    targets: dict[str, tuple[str, int]] = {}
    for parsed_file in parsed:
        called_names.update(parsed_file.called)
        for _lineno, line in parsed_file.top:
            for match in _BUILD_PACKAGE.finditer(line):
                name = _clean(match.group(1))
                if name and _DEP_NAME.match(name):
                    targets.setdefault(name, (parsed_file.rel, _lineno))
            for match in _BUILD_KERNEL_PACKAGE.finditer(line):
                name = _clean(match.group(1))
                if name and _DEP_NAME.match(name):
                    target = name if name.startswith("kmod-") else f"kmod-{name}"
                    targets.setdefault(target, (parsed_file.rel, _lineno))

    # A ``define Package/<name>`` block that is only ever invoked as a
    # template (and has no matching BuildPackage) is not an installable
    # package.  Real packages that are also used as templates stay.
    templates: set[tuple[str, str]] = set()
    for called in called_names:
        if called.startswith("Package/"):
            short = called[len("Package/") :]
            if short and "/" not in short and short not in targets:
                templates.add(("Package", short))
        elif called.startswith("KernelPackage/"):
            short = called[len("KernelPackage/") :]
            if short and "/" not in short:
                target = short if short.startswith("kmod-") else f"kmod-{short}"
                if target not in targets:
                    templates.add(("KernelPackage", short))

    records: list[_PackageRecord] = []
    for parsed_file in parsed:
        for block in parsed_file.blocks:
            match = _PACKAGE_DEFINE.match(block.name)
            if match is None:
                continue
            kernel, raw_name = match.group(1), match.group(2)
            if not raw_name or any(ch in raw_name for ch in "$({}"):
                continue
            if (("KernelPackage" if kernel else "Package"), raw_name) in templates:
                continue
            name = (
                raw_name
                if not kernel or raw_name.startswith("kmod-")
                else f"kmod-{raw_name}"
            )
            expanded = _expand_block(block, registry)
            local, local_lines = _parse_assignments(expanded)
            records.append(
                _build_record(
                    name,
                    parsed_file.rel,
                    block.line,
                    block.end_line or block.line,
                    local,
                    local_lines,
                    parsed_file.globals,
                )
            )

        for lineno, line in parsed_file.top:
            match = _ONE_LINE_PACKAGE.match(line)
            if match is None:
                continue
            kernel, raw_name, value = match.group(1), match.group(2), match.group(3)
            if not raw_name or any(ch in raw_name for ch in "$({}"):
                continue
            if (("KernelPackage" if kernel else "Package"), raw_name) in templates:
                continue
            name = (
                raw_name
                if not kernel or raw_name.startswith("kmod-")
                else f"kmod-{raw_name}"
            )
            call = _parse_call(value)
            if call is None:
                continue
            target_block = registry.get(call[0])
            if target_block is None:
                continue
            expanded = _expand_block(target_block, registry, call[1])
            local, local_lines = _parse_assignments(expanded)
            records.append(
                _build_record(
                    name,
                    parsed_file.rel,
                    lineno,
                    lineno,
                    local,
                    local_lines,
                    parsed_file.globals,
                    dep_line=lineno,
                    provides_line=lineno,
                )
            )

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
                "external",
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
    bulk_nodes = getattr(db, "upsert_nodes", None)
    bulk_edges = getattr(db, "upsert_edges", None)
    if callable(bulk_nodes) and callable(bulk_edges):
        bulk_nodes(result.nodes)
        bulk_edges(result.edges)
    else:
        upsert_node = getattr(db, "upsert_node", None)
        upsert_edge = getattr(db, "upsert_edge", None)
        if not callable(upsert_node) or not callable(upsert_edge):
            raise AttributeError(
                "db must provide upsert_nodes(iterable)/upsert_edges(iterable) "
                "or upsert_node(node)/upsert_edge(edge)"
            )
        for node in result.nodes:
            upsert_node(node)
        for edge in result.edges:
            upsert_edge(edge)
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
