# Limitations

These are deliberate PoC boundaries, not hidden behavior.

## Scope

- **C/C++ only.** No Rust, Go, Java, or Python symbol graphs. The pitch's
  Rust/Cargo and Bitbake/Bazel roadmap is not implemented.
- **No Bazel.** Starlark aspects and Bazel action graphs are absent.
- **OpenWrt is package-level.** Makefiles yield packages, dependencies,
  targets, and build metadata. There is no OpenWrt compile database, so no
  AST/ABI claim is made for OpenWrt packages.
- **CMake only for C/C++.** Other build systems need a new connector that
  produces `TranslationUnit` records.
- **No incremental rebuild.** Each ingest rebuilds the graph. Large repos are
  limited by clang AST time and memory, not by the store.

## Static analysis

- Clang AST JSON is compiler-version-sensitive. The PoC targets clang 23;
  other versions may omit or rename fields.
- Macros and generated code are represented only when clang exposes a
  source location. Heavily generated TUs can exceed the AST cap or timeout.
- GCC compile databases are replayed through clang. GCC-specific extensions
  that clang rejects cause that TU to be skipped and logged; they are not
  silently approximated.
- ABI layouts are per-TU record layouts. Cross-TU ODR conflicts are not
  diagnosed, and ABI compatibility rules cover size/alignment/field layout,
  not calling-convention or symbol-version changes.
- `INSTANTIATES` is best-effort because clang 23 JSON does not expose every
  template instantiation as an addressable node.
- Includes use `clang -M` with a regex fallback; conditional includes are
  resolved for the flags in the compile database only.

## Context and benchmark

- Token counts are estimates: `ceil(characters / 4)`. They are useful for
  relative comparisons, not billing.
- The baseline is a keyword match over file text. It can be smaller than
  graph context when the graph adds cross-repo callee signatures that the
  keyword baseline misses. A negative reduction on such a task means the
  graph supplied more information, not that it is worse; the benchmark is
  not a semantic quality metric.
- Context packing is heuristic: seed window plus neighbor signatures, capped
  by budget. It does not rank by runtime frequency or test coverage.

## Interfaces

- MCP targets the 2024-11-05 tool protocol and stdio transport. HTTP/SSE MCP
  transport, auth, and multi-client sessions are out of scope.
- LSP implements definition, references, hover, and workspace symbols. It is
  read-only; no rename, completion, diagnostics, or code actions.
- The HTTP viewer is a local diagnostic tool with no authentication. Do not
  expose it on a public interface.
- No packaged VS Code extension, no Cursor-specific bundle. Editors consume
  the LSP/MCP endpoints directly.

## Determinism

- Fixture ingests are hash-stable. Real-repo hashes depend on checkout commit,
  flags, compiler version, and the relative workspace layout.
- Repo roots are stored relative to the current directory at ingest time.
  Moving the database without preserving that layout breaks source snippet
  reads (graph queries that do not need source still work).

## Operations

- Single-process SQLite, no concurrent writer coordination.
- No retention policy, schema migrations, or index compaction.
- No telemetry, cloud calls, or LLM calls.
- Tested on Linux with clang/cmake/ninja; macOS and Windows are untested.
