# Architecture

Principle is a deterministic context engine for compiled multi-repo codebases.
It consumes build-system facts, stores one normalized graph, and serves the
same graph to humans (LSP, HTML) and AI agents (MCP, CLI).

```
compile_commands.json ─┐
OpenWrt Makefiles ─────┼─> discovery ─> normalizer ─> SQLite + FTS5 ─┬─> CLI
clang AST / -M / ABI ──┘                  stable IDs   nodes/edges    ├─> MCP stdio
                                                                     ├─> LSP stdio
                                                                     └─> HTTP viewer
```

## Pipeline

1. **Discovery** (`principle/discover.py`) resolves explicit `--repo` paths or
   scans a workspace for markers (`CMakeLists.txt`, `compile_commands.json`,
   OpenWrt `rules.mk` + `package/`). Duplicate basenames are renamed with a
   workspace-relative prefix. Each repo node stores a cwd-relative path so the
   graph survives moving the database.
2. **CMake normalization** (`principle/ingest/cmake.py`) reads
   `compile_commands.json`, removes wrappers (`ccache`, `sccache`, `distcc`,
   `icecc`, `env VAR=...`), strips link/output flags, and attributes each
   translation unit to the repo with the longest matching root.
3. **Clang facts** (`principle/ingest/clang_ast.py`,
   `includes.py`, `abi.py`) run clang as a subprocess:
   - `-Xclang -ast-dump=json` for declarations, calls, references,
     inheritance, and template instantiations;
   - `-M` for the include closure;
   - `-Xclang -fdump-record-layouts-complete` for ABI layouts.
   Compile databases produced by GCC are still driven with `clang`/`clang++`;
   clang accepts GCC-compatible flags, while only the clang driver exposes
   these AST/layout dumps. AST output is capped at 256 MB per TU, with a
   90 s timeout.
4. **OpenWrt** (`principle/ingest/openwrt.py`) statically parses package
   Makefiles: `define Package/*`, multi-package files, `DEPENDS` tokens
   (unconditional, `+PACKAGE_x:`, `@TARGET_*` conditions), `PROVIDES`,
   `CONFLICTS`, `VARIANT`, `BuildPackage`, and `Package/x/Default`
   inheritance. No Makefile is executed.
5. **Store** (`principle/db.py`) is SQLite with a normal table plus an FTS5
   index. Node ids are deterministic:
   `kind:sha1(kind|qname|repo|file)[:16]`.
6. **Queries** (`principle/query.py`) implement resolution, definitions,
   references, callers/callees, transitive impact, dependency trees, paths,
   context packing, and graph stats. Context packing selects a seed window
   and neighbor signatures under a token budget; its baseline is a keyword
   file match, so the reduction figure is an estimate, not a semantic score.
7. **Interfaces** expose the same query layer:
   - CLI (`principle/cli.py`) including `init` and standalone `graph --html`;
   - MCP over newline-delimited JSON-RPC 2.0;
   - LSP over `Content-Length` framing with UTF-16 position conversion;
   - read-only HTTP + single-page inline graph viewer (the same page is
     exported with embedded data for `graph --html`).

## Graph model

- **Nodes**: `repo`, `file`, `symbol`, `package`, `target`, `external`.
- **Edges**: `DEFINES`, `CALLS`, `REFERENCES`, `INHERITS`, `INSTANTIATES`,
  `INCLUDES`, `DEPENDS_ON`, `PROVIDES`, `BUILDS`, `GENERATES`.
- ABI layouts are attached to record symbols as `attrs.abi` with size,
  alignment, field offsets/types, and a content fingerprint.

## Determinism

- IDs are content-derived; no timestamps or random values enter artifacts.
- JSON is canonical (sorted keys, fixed separators); output is sorted.
- `graph_hash` hashes the sorted normalized dump.
- Two ingests of the same fixture with the same flags produce the same hash;
  `scripts/verify.sh` checks this.
- Real-repo hashes are stable for a fixed checkout, flags, and workspace
  layout, but not across machines with different absolute paths/flags.

## Safety and limits

- Read-only: no source modification, no workspace edits from LSP.
- No build execution by default; CMake configure is opt-in
  (`--allow-configure`) because it runs project code.
- OpenWrt is parsed statically; no image build and no claim of C/C++ AST
  coverage from Makefiles alone.
- Servers bind localhost by default and escape rendered data.
- Clang failures are isolated per TU and logged under `<db-dir>/logs/`.
- This is a Python stdlib PoC, not a production service: single writer,
  no incremental invalidation, no distributed index.
