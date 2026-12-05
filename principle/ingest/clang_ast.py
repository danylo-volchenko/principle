"""Clang JSON AST ingestion: symbols, calls, references, inheritance.

The AST is parsed per translation unit. Native clang node ids are only unique
within a TU, so they are mapped to graph symbol ids immediately; edges store
graph ids only.
"""

from __future__ import annotations

import bisect
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..db import GraphDB
from ..discover import LANG_BY_EXT, RepoInfo, attribute_path, make_file_node
from ..model import Edge, Node, make_edge, make_symbol, stable_id
from .ast_stream import iter_ast_roots
from .cmake import TranslationUnit

AST_TIMEOUT = 90
AST_STDOUT_CAP = 256 * 1024 * 1024
MAX_JOBS = 4


def _ast_tmp_dir() -> Path:
    """Directory for transient clang AST dumps.

    Kernel AST dumps are ~1 GB each; under ``jobs=4`` that is ~4 GB of transient
    files at once. The system temp dir is often a small RAM tmpfs, so default to
    the user cache dir (disk-backed) and allow an override via ``PRINCIPLE_TMPDIR``.
    """

    override = os.environ.get("PRINCIPLE_TMPDIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CACHE_HOME")
    d = Path(base) if base else (Path.home() / ".cache")
    d = d / "principle" / "ast"
    d.mkdir(parents=True, exist_ok=True)
    return d

FUNCTION_KINDS = {
    "FunctionDecl": "function",
    "CXXMethodDecl": "method",
    "CXXConstructorDecl": "constructor",
    "CXXDestructorDecl": "destructor",
    "CXXConversionDecl": "method",
}
RECORD_KINDS = {"CXXRecordDecl", "RecordDecl"}
TYPE_LIKE = {"class", "struct", "union", "enum", "enum_member", "typedef", "namespace", "template_class"}
CALL_KINDS = {"CallExpr", "CXXMemberCallExpr", "CXXOperatorCallExpr", "CXXConstructExpr", "CXXNewExpr"}
WRAPPER_KINDS = {"ImplicitCastExpr", "ParenExpr", "CXXBindTemporaryExpr", "ExprWithCleanups", "MaterializeTemporaryExpr"}


def _position(loc: Any, cur_file: str | None) -> tuple[str | None, str | None, int | None, int | None, int | None, dict | None]:
    """Resolve a clang location-ish dict.

    Clang omits ``file``/``line`` when they match the most recently emitted
    location, so callers must feed the running file back in. Returns
    ``(file, explicit_file, line, col, offset, spelling)``.
    """

    if not isinstance(loc, dict):
        return cur_file, None, None, None, None, None
    expansion = loc.get("expansionLoc")
    spelling = loc.get("spellingLoc")
    source = expansion if isinstance(expansion, dict) else loc
    explicit = source.get("file")
    file = explicit or cur_file
    line = source.get("line")
    col = source.get("col")
    offset = source.get("offset")
    spelling_attr = None
    if isinstance(spelling, dict):
        spelling_attr = {
            "file": spelling.get("file") or cur_file,
            "line": spelling.get("line"),
            "col": spelling.get("col"),
        }
    return file, explicit, line, col, offset, spelling_attr


def _is_true(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.lower() == "true"
    return bool(value)


def _end_line(node: dict) -> int | None:
    rng = node.get("range")
    if isinstance(rng, dict):
        end = rng.get("end")
        if isinstance(end, dict):
            return end.get("line")
    return None


@dataclass
class _UnitResult:
    path: str
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: dict[tuple, Edge] = field(default_factory=dict)
    files: dict[str, tuple[str, str, str, bool]] = field(default_factory=dict)  # id -> (repo, rel, abs, gen)
    layouts: dict[str, dict] = field(default_factory=dict)
    ok: bool = True
    error: str | None = None


class _Parser:
    """Single-TU recursive AST walker."""

    def __init__(self, unit: TranslationUnit, repos: list[RepoInfo]) -> None:
        self.unit = unit
        self.repos = repos
        self.result = _UnitResult(path=unit.path)
        self.decl_ids: dict[str, str] = {}
        self.templates: dict[str, str] = {}
        self.current_file: str | None = unit.path
        self._line_cache: dict[str, list[int]] = {}

    # -- helpers -----------------------------------------------------------
    def _abspath(self, path: str) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = Path(self.unit.directory) / candidate
        return candidate.resolve()

    def _resolve(self, path: str | None) -> tuple[RepoInfo, str, bool] | None:
        if not path:
            return None
        attributed = attribute_path(self.repos, self._abspath(path))
        if attributed is None:
            return None
        repo, rel = attributed
        return repo, rel, repo.is_generated(rel)

    def _display_path(self, path: str | None) -> str | None:
        """Return a repo-relative (or otherwise non-absolute) display path."""

        if not path:
            return None
        resolved = self._resolve(path)
        if resolved is not None:
            return resolved[1]
        candidate = Path(path)
        if not candidate.is_absolute():
            return candidate.as_posix()
        try:
            return candidate.resolve().relative_to(Path(self.unit.directory).resolve()).as_posix()
        except ValueError:
            return candidate.name

    def _sanitize_spelling(self, spelling: dict | None) -> dict | None:
        if not spelling:
            return spelling
        cleaned = dict(spelling)
        cleaned["file"] = self._display_path(spelling.get("file"))
        return cleaned

    def _line_for(self, path: str | None, offset: int | None) -> int | None:
        if not path or offset is None:
            return None
        abspath = str(self._abspath(path))
        starts = self._line_cache.get(abspath)
        if starts is None:
            try:
                data = Path(abspath).read_bytes()
            except OSError:
                return None
            starts = [0]
            starts.extend(i + 1 for i, byte in enumerate(data) if byte == 10)
            self._line_cache[abspath] = starts
        if offset < 0 or offset > starts[-1] + 1000000:
            return None
        return bisect.bisect_right(starts, offset)

    def _register_file(self, repo: RepoInfo, rel: str, abspath: str, generated: bool) -> str:
        node_id = stable_id("file", f"{repo.name}:{rel}", repo.name, rel)
        self.result.files[node_id] = (repo.name, rel, abspath, generated)
        return node_id

    def _file_id(self, repo: RepoInfo, rel: str, abspath: str, generated: bool) -> str:
        return self._register_file(repo, rel, abspath, generated)

    def _add_node(self, node: Node) -> None:
        self.result.nodes.setdefault(node.id, node)

    def _add_edge(self, edge: Edge) -> None:
        key = (edge.src, edge.dst, edge.kind, edge.file or "", edge.line or 0, edge.col or 0)
        self.result.edges.setdefault(key, edge)

    def _qname(
        self,
        repo: str,
        scope: list[str],
        name: str,
        symbol_kind: str,
        internal: bool,
        rel: str,
    ) -> str:
        scope_text = "::".join(scope)
        if scope_text:
            qname = f"{repo}:{scope_text}::{name}"
        else:
            qname = f"{repo}:{name}"
        if internal:
            qname = f"{qname}#{rel}"
        return qname

    def _add_symbol(
        self,
        clang_node: dict,
        symbol_kind: str,
        name: str,
        scope: list[str],
        file: str | None,
        line: int | None,
        col: int | None,
        spelling: dict | None,
        in_anon: bool,
    ) -> str | None:
        resolved = self._resolve(file)
        if resolved is None:
            return None
        repo, rel, generated = resolved
        internal = in_anon or clang_node.get("storageClass") == "static"
        qname = self._qname(repo.name, scope, name, symbol_kind, internal, rel)
        node_id = stable_id("symbol", qname, repo.name, rel)
        attrs: dict[str, Any] = {
            "symbol_kind": symbol_kind,
            "kind_detail": clang_node.get("kind"),
            "linkage": "internal" if internal else "external",
            "is_definition": self._is_definition(clang_node, symbol_kind),
        }
        type_info = clang_node.get("type")
        if isinstance(type_info, dict) and type_info.get("qualType"):
            attrs["type"] = type_info["qualType"]
            attrs["signature"] = type_info["qualType"]
        for key in ("access", "virtual", "pure"):
            if key in clang_node:
                attrs[key] = clang_node[key]
        if spelling:
            attrs["spelling_loc"] = self._sanitize_spelling(spelling)
        lang = LANG_BY_EXT.get(Path(rel).suffix.lower(), "unknown")
        node = make_symbol(
            repo.name,
            qname,
            name,
            rel,
            line=line,
            col=col,
            end_line=_end_line(clang_node),
            lang=lang,
            attrs=attrs,
        )
        self._add_node(node)
        file_id = self._file_id(repo, rel, file or "", generated)
        if attrs["is_definition"] and line is not None:
            self._add_edge(
                make_edge(
                    file_id,
                    node_id,
                    "DEFINES",
                    repo=repo.name,
                    file=rel,
                    line=line,
                    col=col,
                )
            )
        clang_id = clang_node.get("id")
        if clang_id:
            self.decl_ids[clang_id] = node_id
        if symbol_kind in {"template_function", "template_class"}:
            self.templates[name] = node_id
        return node_id

    @staticmethod
    def _is_definition(node: dict, symbol_kind: str) -> bool:
        if _is_true(node.get("isThisDeclarationADefinition")):
            return True
        if symbol_kind in {"class", "struct", "union", "template_class"}:
            return _is_true(node.get("completeDefinition"))
        inner = node.get("inner")
        if isinstance(inner, list):
            return any(isinstance(c, dict) and c.get("kind") == "CompoundStmt" for c in inner)
        return False

    def _record_symbol_kind(self, node: dict) -> str:
        tag = node.get("tagUsed")
        if tag in {"class", "union"}:
            return tag
        if node.get("kind") == "RecordDecl":
            return "struct"
        return "struct"

    # -- walk --------------------------------------------------------------
    def parse(self, root: dict) -> _UnitResult:
        self.walk(root, {"file": self.unit.path, "scope": [], "in_anon": False, "fn": None, "fn_name": None})
        return self.result

    def _node_position(self, node: dict) -> tuple[str | None, int | None, int | None, dict | None]:
        file, explicit, line, col, offset, spelling = _position(node.get("loc"), self.current_file)
        if explicit:
            self.current_file = explicit
        if line is None or col is None or offset is None:
            begin = (node.get("range") or {}).get("begin") if isinstance(node.get("range"), dict) else None
            bfile, bexplicit, bline, bcol, boffset, bspelling = _position(begin, self.current_file)
            if bexplicit:
                self.current_file = bexplicit
            file = bfile or file
            line = bline if bline is not None else line
            col = bcol if bcol is not None else col
            offset = boffset if boffset is not None else offset
            spelling = spelling or bspelling
        if line is None:
            line = self._line_for(file, offset)
        if file:
            self.current_file = file
        return file, line, col, spelling

    def walk(self, node: Any, ctx: dict) -> None:
        if not isinstance(node, dict):
            return
        kind = node.get("kind", "")
        # Consume the location before the implicit check: clang omits fields
        # when they repeat the previously emitted location, so skipping this
        # for implicit nodes would leave the running file stale.
        file, line, col, spelling = self._node_position(node)
        if node.get("isImplicit") is True:
            return
        cur_ctx = dict(ctx)
        if file:
            cur_ctx["file"] = file
        else:
            file = ctx.get("file")

        if kind == "NamespaceDecl":
            self._walk_namespace(node, cur_ctx, file, line, col)
            return
        if kind == "ClassTemplateDecl":
            self._walk_class_template(node, cur_ctx, file, line, col)
            return
        if kind in RECORD_KINDS:
            self._walk_record(node, cur_ctx, file, line, col, spelling)
            return
        if kind == "FunctionTemplateDecl":
            self._walk_function_template(node, cur_ctx, file, line, col, spelling)
            return
        if kind in FUNCTION_KINDS:
            self._walk_function(node, cur_ctx, file, line, col, spelling, force_kind=None)
            return
        if kind == "EnumDecl":
            name = node.get("name") or ""
            if name:
                self._add_symbol(node, "enum", name, cur_ctx["scope"], file, line, col, spelling, cur_ctx["in_anon"])
                cur_ctx = dict(cur_ctx)
                cur_ctx["scope"] = cur_ctx["scope"] + [name]
            self._walk_children(node, cur_ctx)
            return
        if kind == "EnumConstantDecl":
            # Pruned (variant D): enum constants are per-TU noise (~4k/TU on the
            # kernel) and carry no dependency signal.
            return
        if kind == "FieldDecl":
            # Pruned (variant D): struct/class fields are per-TU noise (~7k/TU
            # on the kernel); record layout is already captured by abi.py.
            return
        if kind == "VarDecl":
            self._walk_var(node, cur_ctx, file, line, col, spelling)
            return
        if kind in {"TypedefDecl", "TypeAliasDecl"}:
            name = node.get("name") or ""
            if name:
                self._add_symbol(node, "typedef", name, cur_ctx["scope"], file, line, col, spelling, cur_ctx["in_anon"])
            self._walk_children(node, cur_ctx)
            return

        if kind in CALL_KINDS:
            self._handle_call(node, cur_ctx, file, line, col)
        if kind in {"DeclRefExpr", "MemberExpr"}:
            self._handle_reference(node, cur_ctx, file, line, col)
        if kind in {"ClassTemplateSpecializationDecl", "ClassTemplatePartialSpecializationDecl"}:
            self._handle_specialization(node, cur_ctx, file, line, col)

        self._walk_children(node, cur_ctx)

    def _walk_children(self, node: dict, ctx: dict) -> None:
        inner = node.get("inner")
        if isinstance(inner, list):
            for child in inner:
                self.walk(child, ctx)
        else:
            for key in ("inner",):
                child = node.get(key)
                if isinstance(child, dict):
                    self.walk(child, ctx)

    def _walk_namespace(self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None) -> None:
        name = node.get("name") or ""
        anon = not name or _is_true(node.get("isAnonymous"))
        display = name or "(anonymous)"
        self._add_symbol(node, "namespace", display, ctx["scope"], file, line, col, None, ctx["in_anon"])
        child_ctx = dict(ctx)
        child_ctx["scope"] = ctx["scope"] + [display]
        child_ctx["in_anon"] = ctx["in_anon"] or anon
        self._walk_children(node, child_ctx)

    def _walk_class_template(self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None) -> None:
        inner_record = self._first_inner(node, RECORD_KINDS)
        name = (inner_record or {}).get("name") or node.get("name") or ""
        if not name:
            return
        symbol_id = self._add_symbol(node, "template_class", name, ctx["scope"], file, line, col, None, ctx["in_anon"])
        child_ctx = dict(ctx)
        child_ctx["scope"] = ctx["scope"] + [name]
        if isinstance(inner_record, dict):
            if symbol_id:
                cid = inner_record.get("id")
                if cid:
                    self.decl_ids[cid] = symbol_id
            self._walk_children(inner_record, child_ctx)
        self._walk_children_except(node, child_ctx, inner_record)

    def _walk_record(
        self,
        node: dict,
        ctx: dict,
        file: str | None,
        line: int | None,
        col: int | None,
        spelling: dict | None,
    ) -> None:
        name = node.get("name") or ""
        symbol_kind = self._record_symbol_kind(node)
        if not self._is_definition(node, symbol_kind):
            # Pruned (variant D): forward declarations carry no members and add
            # noise; keep only complete record definitions.
            return
        child_ctx = dict(ctx)
        if name:
            self._add_symbol(node, symbol_kind, name, ctx["scope"], file, line, col, spelling, ctx["in_anon"])
            child_ctx["scope"] = ctx["scope"] + [name]
        self._walk_children(node, child_ctx)

    def _walk_function_template(
        self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None, spelling: dict | None
    ) -> None:
        inner_fn = self._first_inner(node, FUNCTION_KINDS)
        name = (inner_fn or {}).get("name") or node.get("name") or ""
        if not name:
            return
        symbol_id = self._add_symbol(node, "template_function", name, ctx["scope"], file, line, col, spelling, ctx["in_anon"])
        child_ctx = dict(ctx)
        child_ctx["fn"] = symbol_id
        child_ctx["fn_name"] = name
        if symbol_id:
            for child in node.get("inner") or []:
                if isinstance(child, dict) and child.get("kind") in FUNCTION_KINDS:
                    cid = child.get("id")
                    if cid:
                        self.decl_ids[cid] = symbol_id
        if isinstance(inner_fn, dict):
            self._walk_function(inner_fn, child_ctx, file, line, col, spelling, force_kind="template_function", create=False)
        for child in node.get("inner") or []:
            if child is inner_fn:
                continue
            if isinstance(child, dict) and child.get("kind") in FUNCTION_KINDS:
                continue
            self.walk(child, child_ctx)

    def _walk_function(
        self,
        node: dict,
        ctx: dict,
        file: str | None,
        line: int | None,
        col: int | None,
        spelling: dict | None,
        *,
        force_kind: str | None = None,
        create: bool = True,
    ) -> None:
        kind = node.get("kind", "")
        symbol_kind = force_kind or FUNCTION_KINDS.get(kind, "function")
        name = node.get("name") or ""
        child_ctx = dict(ctx)
        if create and name:
            symbol_id = self._add_symbol(node, symbol_kind, name, ctx["scope"], file, line, col, spelling, ctx["in_anon"])
            child_ctx["fn"] = symbol_id
            child_ctx["fn_name"] = name
        self._walk_children(node, child_ctx)

    def _walk_var(
        self,
        node: dict,
        ctx: dict,
        file: str | None,
        line: int | None,
        col: int | None,
        spelling: dict | None,
    ) -> None:
        name = node.get("name") or ""
        static = node.get("storageClass") == "static"
        in_function = ctx.get("fn") is not None
        if name and (not in_function or static):
            scope = list(ctx["scope"])
            if static and in_function and ctx.get("fn_name"):
                scope = scope + [ctx["fn_name"]]
            self._add_symbol(node, "variable", name, scope, file, line, col, spelling, ctx["in_anon"])
        self._walk_children(node, ctx)

    # -- edges -------------------------------------------------------------
    def _decl_id(self, declaration: Any) -> str | None:
        if not isinstance(declaration, dict):
            return None
        clang_id = declaration.get("id")
        if clang_id and clang_id in self.decl_ids:
            return self.decl_ids[clang_id]
        return None

    def _find_callee(self, node: dict) -> dict | None:
        ctor = node.get("ctorDecl")
        if isinstance(ctor, dict):
            return ctor
        for child in node.get("inner") or []:
            found = self._find_callee_nested(child)
            if found is not None:
                return found
        return None

    def _find_callee_nested(self, node: Any) -> dict | None:
        if not isinstance(node, dict):
            return None
        kind = node.get("kind")
        if kind in {"DeclRefExpr", "MemberExpr"} and isinstance(node.get("referencedDecl"), dict):
            return node["referencedDecl"]
        if kind in WRAPPER_KINDS or kind in {"UnaryOperator"}:
            for child in node.get("inner") or []:
                found = self._find_callee_nested(child)
                if found is not None:
                    return found
        return None

    def _handle_call(
        self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None
    ) -> None:
        caller = ctx.get("fn")
        if not caller:
            return
        callee = self._decl_id(self._find_callee(node))
        if callee is None:
            return
        resolved = self._resolve(file)
        rel = resolved[1] if resolved else None
        repo = resolved[0].name if resolved else None
        if resolved:
            self._file_id(resolved[0], resolved[1], file or "", resolved[2])
        self._add_edge(
            make_edge(
                caller,
                callee,
                "CALLS",
                repo=repo,
                file=rel,
                line=line,
                col=col,
            )
        )

    def _handle_reference(
        self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None
    ) -> None:
        caller = ctx.get("fn")
        if not caller:
            return
        referenced = node.get("referencedDecl")
        target = self._decl_id(referenced)
        if target is None or target == caller:
            return
        resolved = self._resolve(file)
        rel = resolved[1] if resolved else None
        repo = resolved[0].name if resolved else None
        self._add_edge(
            make_edge(
                caller,
                target,
                "REFERENCES",
                repo=repo,
                file=rel,
                line=line,
                col=col,
            )
        )
        self._maybe_instantiates(referenced, caller, repo, rel, line, col)

    def _maybe_instantiates(
        self,
        referenced: Any,
        caller: str,
        repo: str | None,
        rel: str | None,
        line: int | None,
        col: int | None,
    ) -> None:
        if not isinstance(referenced, dict):
            return
        name = referenced.get("name")
        template_id = self.templates.get(name) if name else None
        if template_id and template_id != caller:
            self._add_edge(
                make_edge(caller, template_id, "INSTANTIATES", repo=repo, file=rel, line=line, col=col)
            )

    def _handle_specialization(
        self, node: dict, ctx: dict, file: str | None, line: int | None, col: int | None
    ) -> None:
        name = node.get("name") or ""
        template_id = self.templates.get(name) if name else None
        caller = ctx.get("fn")
        if template_id and caller and template_id != caller:
            resolved = self._resolve(file)
            rel = resolved[1] if resolved else None
            repo = resolved[0].name if resolved else None
            self._add_edge(
                make_edge(caller, template_id, "INSTANTIATES", repo=repo, file=rel, line=line, col=col)
            )

    # -- misc --------------------------------------------------------------
    @staticmethod
    def _first_inner(node: dict, kinds: set[str]) -> dict | None:
        for child in node.get("inner") or []:
            if isinstance(child, dict) and child.get("kind") in kinds:
                return child
        return None

    def _walk_children_except(self, node: dict, ctx: dict, skip: Any) -> None:
        for child in node.get("inner") or []:
            if child is skip:
                continue
            self.walk(child, ctx)


def _run_ast(unit: TranslationUnit, log_dir: Path) -> tuple[str | None, str]:
    """Run clang ``-ast-dump=json`` to a temp file; return ``(temp_path, error)``.

    The caller streams the file and is responsible for unlinking it.
    """

    argv = unit.clang_argv("-fsyntax-only", "-Xclang", "-ast-dump=json", "-Wno-everything")
    handle_fd, temp_name = tempfile.mkstemp(prefix="principle-ast-", suffix=".json", dir=_ast_tmp_dir())

    def _cleanup() -> None:
        try:
            os.unlink(temp_name)
        except OSError:
            pass

    try:
        with os.fdopen(handle_fd, "wb") as handle:
            try:
                proc = subprocess.run(
                    argv,
                    cwd=unit.directory,
                    stdout=handle,
                    stderr=subprocess.PIPE,
                    timeout=AST_TIMEOUT,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                _cleanup()
                return None, str(exc)
        size = os.path.getsize(temp_name)
        if size == 0:
            _cleanup()
            if proc.returncode != 0:
                _write_log(log_dir, unit, proc.stderr)
                return None, f"clang exited {proc.returncode}"
            return None, "empty ast output"
        if proc.returncode != 0:
            _write_log(log_dir, unit, proc.stderr)
        return temp_name, ""
    except BaseException:
        _cleanup()
        raise


def _write_log(log_dir: Path, unit: TranslationUnit, stderr: bytes) -> None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        rel = Path(unit.path).name
        (log_dir / f"{unit.repo}__{rel}.log").write_bytes(stderr[: 1024 * 1024])
    except OSError:
        pass


def _process_unit(
    unit: TranslationUnit, repos: list[RepoInfo], log_dir: Path, abi: bool = False
) -> _UnitResult:
    temp_name, error = _run_ast(unit, log_dir)
    if temp_name is None:
        return _UnitResult(path=unit.path, ok=False, error=error)
    parser = _Parser(unit, repos)
    ctx = {"file": unit.path, "scope": [], "in_anon": False, "fn": None, "fn_name": None}
    try:
        with open(temp_name, "rb") as handle:
            for element in iter_ast_roots(handle):
                parser.walk(element, ctx)
        result = parser.result
    except RecursionError as exc:  # pragma: no cover - defensive
        return _UnitResult(path=unit.path, ok=False, error=f"recursion: {exc}")
    except ValueError as exc:
        _write_log(log_dir, unit, str(exc).encode("utf-8", errors="replace"))
        return _UnitResult(path=unit.path, ok=False, error=f"bad json: {exc}")
    finally:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
    if abi:
        try:
            from .abi import record_layouts

            result.layouts = record_layouts(unit)
        except Exception:  # pragma: no cover - layout dump is best-effort
            result.layouts = {}
    return result


def _attach_abi(nodes: dict[str, Node], layouts: dict[str, dict]) -> int:
    """Attach ``attrs["abi"]`` to record symbols matched within one TU."""

    if not layouts:
        return 0
    by_suffix: dict[str, list[Node]] = {}
    by_name: dict[str, list[Node]] = {}
    for node in nodes.values():
        if node.attrs.get("symbol_kind") not in {"class", "struct", "union", "template_class"}:
            continue
        suffix = node.qname.split(":", 1)[1] if ":" in node.qname else node.qname
        by_suffix.setdefault(suffix, []).append(node)
        by_name.setdefault(node.name, []).append(node)

    attached = 0
    for key in sorted(layouts):
        layout = layouts[key]
        candidates = by_suffix.get(layout["name"])
        target: Node | None = None
        if candidates:
            target = sorted(candidates, key=lambda n: (n.file or "", n.id))[0]
        else:
            matches = by_name.get(layout["base"], [])
            if len(matches) == 1:
                target = matches[0]
        if target is None:
            continue
        target.attrs["abi"] = {
            "sizeof": layout["sizeof"],
            "dsize": layout["dsize"],
            "align": layout["align"],
            "nvsize": layout["nvsize"],
            "nvalign": layout["nvalign"],
            "fields": layout["fields"],
            "fingerprint": layout["fingerprint"],
            "source_file": target.file,
        }
        attached += 1
    return attached


def _merge_node(nodes: dict[str, Node], node: Node) -> None:
    """Merge a node, preferring a definition over a declaration."""

    existing = nodes.get(node.id)
    if existing is None:
        nodes[node.id] = node
        return
    existing_def = bool(existing.attrs.get("is_definition"))
    incoming_def = bool(node.attrs.get("is_definition"))
    if incoming_def and not existing_def:
        nodes[node.id] = node


def ingest_ast(
    db: GraphDB,
    units: list[TranslationUnit],
    repos: list[RepoInfo],
    log_dir: str | Path,
    jobs: int = 0,
    abi: bool = False,
) -> dict[str, int]:
    """Run clang over every TU, then merge results deterministically."""

    log_path = Path(log_dir)
    if jobs <= 0:
        jobs = min(MAX_JOBS, os.cpu_count() or 1)
    jobs = max(1, min(MAX_JOBS, jobs))

    results: list[_UnitResult] = []
    if jobs == 1:
        for unit in units:
            results.append(_process_unit(unit, repos, log_path, abi=abi))
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(_process_unit, unit, repos, log_path, abi) for unit in units]
            for future in futures:
                results.append(future.result())

    nodes: dict[str, Node] = {}
    edges: dict[tuple, Edge] = {}
    files: dict[str, tuple[str, str, str, bool]] = {}
    ok = failed = abi_attached = 0
    for result in sorted(results, key=lambda r: r.path):
        if result.ok:
            ok += 1
        else:
            failed += 1
        if abi:
            abi_attached += _attach_abi(result.nodes, result.layouts)
        for node_id in sorted(result.nodes):
            _merge_node(nodes, result.nodes[node_id])
        edges.update(result.edges)
        files.update(result.files)

    for node_id in sorted(files):
        repo_name, rel, abspath, generated = files[node_id]
        existing = db.get_node(node_id)
        if existing is not None and not generated:
            continue
        repo = next((r for r in repos if r.name == repo_name), None)
        if repo is None:
            continue
        path = Path(abspath) if abspath else repo.path / rel
        if path.is_file():
            db.upsert_node(make_file_node(repo, rel, path, generated=generated))

    for node_id in sorted(nodes):
        db.upsert_node(nodes[node_id])
    edge_keys = sorted(edges, key=lambda k: (k[0], k[1], k[2], k[3], k[4], k[5]))
    for key in edge_keys:
        db.upsert_edge(edges[key])
    db.commit()

    return {
        "tus": len(units),
        "tus_ok": ok,
        "tus_failed": failed,
        "symbols": len(nodes),
        "edges": len(edges),
        "abi_records": abi_attached,
    }


def clang_version() -> str:
    try:
        proc = subprocess.run(["clang", "--version"], capture_output=True, text=True, timeout=10, check=False)
        return proc.stdout.splitlines()[0] if proc.stdout else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
