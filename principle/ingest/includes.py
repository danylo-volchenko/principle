"""Include closure via ``clang -M`` with a conservative regex fallback."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..db import GraphDB
from ..discover import RepoInfo, attribute_path, make_file_node
from ..model import Edge, make_edge, stable_id
from .cmake import TranslationUnit

INCLUDE_TIMEOUT = 30
INCLUDE_RE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.MULTILINE)


def _include_dirs(unit: TranslationUnit) -> list[Path]:
    dirs: list[Path] = [Path(unit.directory)]
    args = unit.args
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in {"-I", "-isystem", "-iquote", "-idirafter"} and i + 1 < len(args):
            dirs.append(Path(args[i + 1]))
            i += 2
            continue
        for prefix in ("-I", "-isystem", "-iquote"):
            if arg.startswith(prefix) and len(arg) > len(prefix):
                dirs.append(Path(arg[len(prefix) :]))
                break
        i += 1
    return dirs


def _run_M(unit: TranslationUnit) -> str | None:
    argv = [*unit.args, "-M"]
    try:
        proc = subprocess.run(
            argv,
            cwd=unit.directory,
            capture_output=True,
            timeout=INCLUDE_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def _parse_make_deps(output: str, directory: Path) -> list[str]:
    text = output.replace("\\\r\n", " ").replace("\\\n", " ")
    lines = text.splitlines()
    deps: list[str] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            _target, rest = line.split(":", 1)
        else:
            rest = line
        for token in rest.split():
            token = token.replace("\\ ", " ")
            if not token or token == "\\":
                continue
            path = Path(token)
            if not path.is_absolute():
                path = directory / path
            deps.append(str(path.resolve()))
    return deps


def _regex_deps(unit: TranslationUnit, repo: RepoInfo) -> list[str]:
    source = Path(unit.path)
    try:
        text = source.read_text(errors="replace")
    except OSError:
        return []
    search_dirs = _include_dirs(unit)
    search_dirs.append(repo.path)
    found: list[str] = []
    for match in INCLUDE_RE.finditer(text):
        name = match.group(1)
        for base in search_dirs:
            candidate = (base / name).resolve()
            if candidate.is_file():
                found.append(str(candidate))
                break
    return found


def _file_edge(
    db: GraphDB,
    repos: list[RepoInfo],
    src_path: str,
    dst_path: str,
    directory: Path,
    *,
    attrs: dict | None = None,
) -> Edge | None:
    src_attr = attribute_path(repos, src_path)
    dst_attr = attribute_path(repos, dst_path)
    if src_attr is None or dst_attr is None:
        return None
    src_repo, src_rel = src_attr
    dst_repo, dst_rel = dst_attr
    src_abs = Path(src_path)
    dst_abs = Path(dst_path)
    if not dst_abs.is_file():
        return None
    src_generated = src_repo.is_generated(src_rel)
    dst_generated = dst_repo.is_generated(dst_rel)
    db.upsert_node(make_file_node(src_repo, src_rel, src_abs, generated=src_generated))
    db.upsert_node(make_file_node(dst_repo, dst_rel, dst_abs, generated=dst_generated))
    src_id = stable_id("file", f"{src_repo.name}:{src_rel}", src_repo.name, src_rel)
    dst_id = stable_id("file", f"{dst_repo.name}:{dst_rel}", dst_repo.name, dst_rel)
    return make_edge(src_id, dst_id, "INCLUDES", repo=dst_repo.name, file=dst_rel, attrs=attrs or {})


def ingest_includes(
    db: GraphDB,
    units: list[TranslationUnit],
    repos: list[RepoInfo],
) -> dict[str, int]:
    """Add file->file INCLUDES edges for every translation unit."""

    edges: dict[tuple, Edge] = {}
    fallback_units = 0
    for unit in sorted(units, key=lambda u: (u.repo, u.path)):
        source_attr = attribute_path(repos, unit.path)
        if source_attr is None:
            continue
        source_repo = source_attr[0]
        output = _run_M(unit)
        fallback = output is None
        if fallback:
            deps = _regex_deps(unit, source_repo)
            fallback_units += 1
        else:
            deps = _parse_make_deps(output, Path(unit.directory))
        for dep in sorted(set(deps)):
            if str(Path(dep).resolve()) == str(Path(unit.path).resolve()):
                continue
            edge = _file_edge(
                db,
                repos,
                unit.path,
                dep,
                Path(unit.directory),
                attrs={"fallback": "regex"} if fallback else {},
            )
            if edge is not None:
                key = (edge.src, edge.dst, edge.kind, edge.file or "", edge.line or 0, edge.col or 0)
                edges.setdefault(key, edge)
    for key in sorted(edges, key=lambda k: (k[0], k[1], k[2], k[3], k[4], k[5])):
        db.upsert_edge(edges[key])
    db.commit()
    return {"include_edges": len(edges), "fallback_units": fallback_units}
