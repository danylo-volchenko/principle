# Principle PoC — Plan (approved scope)

Repo: `~/dev/poly/principle` (own git repo)
Test sources: `~/dev/poly/sources/{openwrt,cjson,libuv}` (clones, outside repo)
Workbench: `~/dev/poly/workbench` (generated demo app + build dirs)

## Objective
Deterministic context engine for compiled multi-repo codebases:
ingest build artifacts -> one graph -> MCP server (AI) + LSP server (human/editor) + CLI + HTML viewer.

## Scope decisions
- Python 3.14 stdlib only (no pip; no tree-sitter/MCP SDK).
- Static analysis via clang 23 subprocess: AST JSON, `clang -M`, record layouts.
- Graph store: SQLite + FTS5, stable IDs, deterministic dumps.
- Connectors: CMake compile_commands, clang AST/includes/ABI, OpenWrt Makefiles.
- **Bazel and Bitbake dropped** from this PoC (documented as roadmap only).
- No LLM calls; no cloud; no VS Code packaging (LSP is the human interface).
- No full OpenWrt image build. OpenWrt supplies package/build-config graph;
  C/C++ compile facts come from cJSON + libuv + generated multi-repo app.

## Architecture
build artifacts -> ingest -> normalizer -> SQLite graph -> query layer
  compile_commands.json            stable IDs    nodes/edges   -> CLI
  OpenWrt Makefiles                content hash  FTS5          -> MCP stdio
  clang AST / -M / layouts         manifest      ABI snapshots -> LSP stdio
                                                               -> HTTP + HTML

Node kinds: repo, file, symbol, package, target, external.
Edge kinds: DEFINES, CALLS, REFERENCES, INHERITS, INSTANTIATES, INCLUDES,
DEPENDS_ON, PROVIDES, BUILDS, GENERATES.

## Interfaces
CLI: init, ingest, status, search, def, refs, callers, callees, impact,
deps, path, context, bench, abi snapshot|diff, graph, mcp, lsp, serve.
MCP tools: search_symbols, get_definition, find_references, impact_analysis,
package_dependencies, context_pack, abi_diff, graph_stats.
LSP: definition, references, hover, workspace/symbol (UTF-16 positions).
HTTP: read-only localhost viewer with deterministic SVG graph.

## Iterations
0. Skeleton, bootstrap, shallow clones (OpenWrt, cJSON, libuv), manifests.
1. Graph schema, stable IDs, discovery, CLI skeleton, synthetic fixtures/tests.
2. CMake + compile DB + clang AST + include closure + cross-repo symbols.
3. OpenWrt Makefile ingestion (package graph, DEPENDS, targets), real smoke.
4. Queries: def/refs/impact/deps/path/context, ABI snapshot/diff, token bench.
5. MCP + LSP + HTTP/HTML viewer, protocol tests.
6. Docs, bootstrap/demo/verify, limitations matrix, screenshots, review log.

Each iteration: lab-code implements -> lab-verify runs tests/smoke/diff review
-> cavecrew-reviewer checks critical files -> fixes -> docs/REVIEWS.md entry.
Iteration is done only with command output as evidence.

## Acceptance
1. Cross-repo `app -> core` CALLS edge; `def` resolves into core header/source.
2. Impact returns transitive dependents; ABI diff flags size/offset change.
3. OpenWrt: >=800 package nodes, >=300 DEPENDS_ON edges, <15 s.
4. Two ingests -> identical normalized graph hash.
5. MCP handshake + 8 tools conform.
6. LSP definition/references/workspace-symbol pass headless; Neovim attaches.
7. Token benchmark: graph context vs keyword-file baseline on 3 tasks.
8. `scripts/verify.sh` exits 0; README runnable from empty `~/dev/poly`.

## Self-review corrections (applied)
- No pip -> stdlib only; hand-rolled MCP/LSP with conformance tests.
- Bazel/Bitbake absent/out of scope -> removed from PoC, documented.
- OpenWrt has no compile DB -> no AST claim for OpenWrt.
- CMake configure runs project code -> consume-only default; `--allow-configure` opt-in.
- AST JSON memory -> per-TU cap 64 MB, timeout 90 s, jobs <= 4.
- LSP columns UTF-16 vs clang bytes -> explicit conversion + non-ASCII test.
- Duplicate static symbols -> linkage-aware qname (`file#name`).
- Snapshots machine-dependent -> relative paths, normalized hashing.
- Token metric -> labeled estimate (chars/4) plus bytes/files.
- GPL clones -> outside repo, gitignored; fixtures authored fresh.
- Determinism -> sorted output, no timestamps in artifacts.

## Run (target)
```
cd ~/dev/poly/principle
./scripts/bootstrap.sh
./scripts/demo.sh
./scripts/verify.sh
principle serve --http
principle mcp
principle lsp
```
