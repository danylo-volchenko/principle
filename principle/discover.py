"""Repository discovery and repo/file node seeding (SPEC section 4)."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .db import GraphDB
from .model import make_node


SOURCE_EXTS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".hxx", ".inc"}
LANG_BY_EXT = {
    ".c": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".h": "header",
    ".hpp": "header",
    ".hh": "header",
    ".hxx": "header",
    ".inc": "header",
}
SKIP_DIRS = {".git", ".principle", "__pycache__"}
GENERATED_DIRS = {"build", ".principle", "out", ".cache"}
MAX_FILE_BYTES = 8 * 1024 * 1024


def is_generated_dir(name: str) -> bool:
    """Return True for exact build-output directory names.

    Matches ``build``, ``build-*``, ``build_*``, ``cmake-build-*``,
    ``.principle``, ``out`` and ``.cache``. It deliberately does not match
    source directories such as ``buildtools``.
    """

    return (
        name in GENERATED_DIRS
        or name.startswith("build-")
        or name.startswith("build_")
        or name.startswith("cmake-build-")
    )


@dataclass
class RepoInfo:
    """A discovered repository root."""

    name: str
    path: Path
    vcs: str = "none"
    commit: str | None = None
    markers: list[str] = field(default_factory=list)

    def relpath(self, file: Path | str) -> str | None:
        """Return ``file`` relative to this repo root, or None if outside."""

        try:
            return Path(file).resolve().relative_to(self.path).as_posix()
        except (ValueError, OSError):
            return None

    def contains(self, file: Path | str) -> bool:
        return self.relpath(file) is not None

    def is_generated(self, relpath: str) -> bool:
        parts = relpath.split("/")
        return any(is_generated_dir(part) for part in parts[:-1])


def _vcs_info(path: Path) -> tuple[str, str | None]:
    if (path / ".git").exists():
        try:
            out = subprocess.run(
                ["git", "-C", str(path), "rev-parse", "--short=12", "HEAD"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if out.returncode == 0 and out.stdout.strip():
                return "git", out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        return "git", None
    return "none", None


def _markers(path: Path) -> list[str]:
    found: list[str] = []
    if (path / "compile_commands.json").exists():
        found.append("compile_commands.json")
    if (path / "CMakeLists.txt").exists():
        found.append("CMakeLists.txt")
    if (path / "rules.mk").exists() and (path / "package").is_dir():
        found.append("openwrt")
    return found


def _make_repo(path: Path, workspace: Path | None) -> RepoInfo:
    vcs, commit = _vcs_info(path)
    name = path.name
    return RepoInfo(name=name, path=path.resolve(), vcs=vcs, commit=commit, markers=_markers(path))


def _sanitize_name(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return cleaned or "repo"


def _derived_repo_name(repo: "RepoInfo", common_root: Path) -> str:
    try:
        rel = repo.path.relative_to(common_root)
        parts = [part for part in rel.parts if part not in ("", ".")]
    except ValueError:
        parts = []
    if parts:
        return _sanitize_name("_".join(parts))
    parent = repo.path.parent.name or "repo"
    return _sanitize_name(f"{parent}_{repo.name}")


def _unique_repo_names(repos: list["RepoInfo"], workspace: Path | None) -> None:
    """Give colliding repo basenames deterministic workspace-relative names."""

    if not repos:
        return
    by_name: dict[str, list[RepoInfo]] = {}
    for repo in repos:
        by_name.setdefault(repo.name, []).append(repo)

    desired: dict[str, str] = {str(repo.path): repo.name for repo in repos}
    for name in sorted(by_name):
        group = by_name[name]
        if len(group) < 2:
            continue
        if workspace is not None:
            common_root = workspace
        else:
            common_root = Path(os.path.commonpath([str(repo.path) for repo in group]))
        for repo in sorted(group, key=lambda item: str(item.path)):
            desired[str(repo.path)] = _derived_repo_name(repo, common_root)

    used: dict[str, str] = {}
    for repo in sorted(repos, key=lambda item: str(item.path)):
        candidate = desired[str(repo.path)]
        final = candidate
        counter = 2
        while final in used and used[final] != str(repo.path):
            final = f"{candidate}_{counter}"
            counter += 1
        used[final] = str(repo.path)
        repo.name = final


def discover_repos(
    explicit: list[str] | None = None,
    workspace: str | Path | None = None,
    max_depth: int = 3,
) -> tuple[list[RepoInfo], Path | None]:
    """Resolve explicit repos and/or scan a workspace for markers."""

    repos: dict[str, RepoInfo] = {}
    ws_path = Path(workspace).resolve() if workspace else None

    for raw in explicit or []:
        path = Path(raw).resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"repo not found: {raw}")
        repo = _make_repo(path, ws_path)
        repos[str(repo.path)] = repo

    if ws_path is not None:
        if not ws_path.is_dir():
            raise FileNotFoundError(f"workspace not found: {workspace}")
        base_depth = len(ws_path.parts)
        for root, dirs, _files in os.walk(ws_path):
            root_path = Path(root)
            depth = len(root_path.parts) - base_depth
            dirs[:] = sorted(
                d for d in dirs if d not in SKIP_DIRS and not is_generated_dir(d)
            )
            if depth > max_depth:
                dirs[:] = []
                continue
            if _markers(root_path):
                repo = _make_repo(root_path, ws_path)
                repos.setdefault(str(repo.path), repo)

    repo_list = list(repos.values())
    _unique_repo_names(repo_list, ws_path)
    ordered = sorted(repo_list, key=lambda repo: str(repo.path))
    return ordered, ws_path


def attribute_path(repos: list[RepoInfo], path: str | Path) -> tuple[RepoInfo, str] | None:
    """Attribute an absolute path to the repo with the longest matching root."""

    target = Path(path).resolve()
    best: tuple[RepoInfo, str] | None = None
    best_len = -1
    for repo in repos:
        rel = repo.relpath(target)
        if rel is None:
            continue
        length = len(str(repo.path))
        if length > best_len:
            best = (repo, rel)
            best_len = length
    return best


def repo_attr_path(repo: RepoInfo, workspace: Path | None) -> str:
    """Repo path attribute, relative to the workspace when possible."""

    base = Path(workspace).resolve() if workspace is not None else Path.cwd().resolve()
    try:
        return Path(os.path.relpath(repo.path, base)).as_posix()
    except ValueError:
        return repo.name


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def make_file_node(repo: RepoInfo, relpath: str, abspath: Path, *, generated: bool = False):
    ext = Path(relpath).suffix.lower()
    lang = LANG_BY_EXT.get(ext, "unknown")
    try:
        sha = sha256_file(abspath)
    except OSError:
        sha = ""
    return make_node(
        "file",
        relpath,
        f"{repo.name}:{relpath}",
        repo.name,
        file=relpath,
        lang=lang,
        attrs={"generated": generated, "lang": lang, "sha256": sha},
    )


def seed_graph(db: GraphDB, repos: list[RepoInfo], workspace: Path | None = None) -> dict[str, int]:
    """Create repo and file nodes for every discovered repository."""

    file_count = 0
    for repo in sorted(repos, key=lambda r: r.name):
        repo_node = make_node(
            "repo",
            repo.name,
            f"repo:{repo.name}",
            repo.name,
            attrs={
                "path": repo_attr_path(repo, workspace),
                "vcs": repo.vcs,
                "commit": repo.commit,
            },
        )
        db.upsert_node(repo_node)

        for root, dirs, files in os.walk(repo.path):
            dirs[:] = sorted(
                d for d in dirs if d not in SKIP_DIRS and not is_generated_dir(d)
            )
            for filename in sorted(files):
                abspath = Path(root) / filename
                if abspath.suffix.lower() not in SOURCE_EXTS:
                    continue
                try:
                    if abspath.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                relpath = repo.relpath(abspath)
                if relpath is None:
                    continue
                db.upsert_node(make_file_node(repo, relpath, abspath, generated=False))
                file_count += 1
    db.commit()
    return {"repos": len(repos), "files": file_count}
