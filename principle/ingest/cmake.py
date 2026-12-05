"""compile_commands.json discovery, normalisation and repo attribution."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..discover import RepoInfo, attribute_path


CXX_EXTS = {".cc", ".cpp", ".cxx", ".c++", ".C"}
PAIR_FLAGS = {"-o", "-MF", "-MT", "-MQ", "-MJ"}
DROP_FLAGS = {"-c", "-MD", "-MMD", "-MP", "-M", "-MM", "-fsyntax-only"}
WRAPPERS = {"ccache", "sccache", "distcc", "icecc"}
# GCC-only flags the clang driver hard-rejects as "unknown argument" when it
# parses a GCC-produced compile database. clang has no "ignore unknown
# argument" escape hatch, so these must be dropped before the AST run. The
# Linux kernel (and other GCC-built embedded trees) add most of them. Extend
# as new toolchains/arches surface more.
GCC_ONLY_FLAGS = (
    "-fconserve-stack",
    "-fdiagnostics-show-context",
    "-fmin-function-alignment",
    "-fno-allow-store-data-races",
    "-fno-code-hoisting",
    "-fzero-init-padding-bits",
    "-mindirect-branch-register",
    "-mindirect-branch",
    "-mpreferred-stack-boundary",
)
COMPILER_RE = re.compile(r"^(clang\+\+|clang|g\+\+|gcc|cc|c\+\+)(-[0-9][A-Za-z0-9._-]*)?$")


@dataclass
class TranslationUnit:
    """One normalised compile-database entry."""

    path: str
    directory: str
    args: list[str] = field(default_factory=list)
    repo: str = ""

    def clang_argv(self, *extra: str) -> list[str]:
        """Use the clang driver even when the compile DB came from GCC.

        Clang can parse GCC-compatible C/C++, but only the clang driver accepts
        ``-Xclang``/``-ast-dump``. Keep all original flags after the driver.
        """

        driver = _compiler_for(self.path)
        return [driver, *self.args[1:], *extra]


def _compiler_for(path: str) -> str:
    return "clang++" if Path(path).suffix.lower() in CXX_EXTS or Path(path).suffix == ".C" else "clang"


def _is_compiler(token: str) -> bool:
    return bool(COMPILER_RE.match(Path(token).name))


def resolve_compiler_args(args: list[str], source: str) -> list[str]:
    """Return ``args`` with wrappers removed and the real compiler first.

    Handles ``ccache``/``sccache``/``distcc``/``icecc`` and ``env VAR=value``
    prefixes. If no known compiler token is found, falls back to the compiler
    implied by the source extension and keeps every remaining argument.
    """

    if not args:
        return [_compiler_for(source)]
    tokens = list(args)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        base = Path(token).name
        if base in WRAPPERS:
            index += 1
            continue
        if base == "env":
            index += 1
            while index < len(tokens):
                candidate = tokens[index]
                if candidate.startswith("-"):
                    index += 1
                    continue
                if "=" in candidate:
                    index += 1
                    continue
                break
            continue
        break
    if index < len(tokens) and _is_compiler(tokens[index]):
        return [tokens[index], *tokens[index + 1 :]]
    return [_compiler_for(source), *tokens[1:]]


def strip_output_args(args: list[str]) -> list[str]:
    """Remove compile/link output flags that interfere with AST/-M runs."""

    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in DROP_FLAGS:
            i += 1
            continue
        if arg in PAIR_FLAGS:
            i += 2
            continue
        if arg == "-Xclang":
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if nxt.startswith("-ast-dump"):
                i += 2
                continue
            out.append(arg)
            if nxt:
                out.append(nxt)
            i += 2
            continue
        out.append(arg)
        i += 1
    return out


def strip_gcc_only_flags(args: list[str]) -> list[str]:
    """Drop GCC-only flags the clang driver hard-rejects as unknown."""

    out: list[str] = []
    for arg in args:
        if any(arg == base or arg.startswith(base + "=") for base in GCC_ONLY_FLAGS):
            continue
        out.append(arg)
    return out


def normalize_entry(entry: dict, directory: str) -> dict | None:
    raw_file = entry.get("file")
    if not raw_file:
        return None
    file_path = Path(raw_file)
    if not file_path.is_absolute():
        file_path = Path(directory) / file_path
    file_path = file_path.resolve()
    args = entry.get("arguments")
    if args is None:
        command = entry.get("command")
        if not command:
            return None
        args = shlex.split(command)
    args = list(args)
    args = resolve_compiler_args(args, str(file_path))
    return {
        "directory": str(Path(directory).resolve()),
        "file": str(file_path),
        "arguments": args,
        "output": entry.get("output"),
    }


def load_compile_db(path: str | Path) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    entries: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        directory = entry.get("directory") or "."
        normalised = normalize_entry(entry, directory)
        if normalised is not None:
            entries.append(normalised)
    return entries


def find_compile_db(repo: RepoInfo, max_depth: int = 4) -> Path | None:
    """Find an existing ``compile_commands.json`` in a repo (depth <= 4)."""

    direct = repo.path / "compile_commands.json"
    if direct.is_file():
        return direct
    base_depth = len(repo.path.parts)
    candidates: list[Path] = []
    for root, dirs, files in os.walk(repo.path):
        root_path = Path(root)
        depth = len(root_path.parts) - base_depth
        dirs[:] = sorted(d for d in dirs if d not in {".git", ".principle", "__pycache__"})
        if depth > max_depth:
            dirs[:] = []
            continue
        if "compile_commands.json" in files:
            candidates.append(root_path / "compile_commands.json")
    if not candidates:
        return None
    candidates.sort(key=lambda p: (len(p.parts), str(p)))
    return candidates[0]


def configure_repo(repo: RepoInfo, timeout: int = 300) -> Path | None:
    """Run CMake configure with ``--allow-configure`` opt-in."""

    if not (repo.path / "CMakeLists.txt").is_file():
        return None
    build_dir = repo.path / ".principle" / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "cmake",
        "-S",
        str(repo.path),
        "-B",
        str(build_dir),
        "-G",
        "Ninja",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        "-DCMAKE_C_COMPILER=clang",
        "-DCMAKE_CXX_COMPILER=clang++",
    ]
    try:
        subprocess.run(
            cmd,
            cwd=str(repo.path),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    candidate = build_dir / "compile_commands.json"
    return candidate if candidate.is_file() else None


def build_translation_units(
    repos: list[RepoInfo],
    *,
    compile_db: str | Path | None = None,
    allow_configure: bool = False,
) -> tuple[list[TranslationUnit], dict[str, int]]:
    """Collect, dedupe and attribute translation units."""

    dbs: list[Path] = []
    stats = {"compile_dbs": 0, "entries": 0, "skipped": 0}
    if compile_db:
        path = Path(compile_db)
        if path.is_file():
            dbs.append(path)
    else:
        for repo in sorted(repos, key=lambda r: r.name):
            found = find_compile_db(repo)
            if found is None and allow_configure:
                found = configure_repo(repo)
            if found is not None:
                dbs.append(found)

    seen: set[str] = set()
    units: list[TranslationUnit] = []
    for db_path in sorted(set(dbs)):
        stats["compile_dbs"] += 1
        entries = load_compile_db(db_path)
        entries.sort(key=lambda e: (e["file"], e["directory"], " ".join(e["arguments"])))
        for entry in entries:
            stats["entries"] += 1
            resolved = str(Path(entry["file"]).resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            attributed = attribute_path(repos, resolved)
            if attributed is None:
                stats["skipped"] += 1
                continue
            repo, _rel = attributed
            units.append(
                TranslationUnit(
                    path=resolved,
                    directory=entry["directory"],
                    args=strip_gcc_only_flags(strip_output_args(entry["arguments"])),
                    repo=repo.name,
                )
            )
    units.sort(key=lambda u: (u.repo, u.path, u.directory))
    return units, stats
