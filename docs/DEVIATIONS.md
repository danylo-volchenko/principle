# Deviations and caveats

Iterations 1-2 (graph core, CMake discovery, Clang AST, includes, CLI subset).
`docs/POC-PLAN.md` was not present in the repository at implementation time;
`SPEC.md` was treated as the sole authoritative contract.

1. **Global-scope qname spelling.** Global-scope symbols use `<repo>:<name>`
   (e.g. `core:Config`, `core:core_add`); scoped symbols use
   `<repo>:<scope>::<name>`. Earlier iterations emitted `<repo>:::<name>` for
   global-scope non-type symbols as a literal application of the
   `<repo>:<scope>::<name>` formula with an empty scope; that spelling was
   corrected so every global-scope symbol reads `<repo>:<name>`.
2. **Declaration/definition merging.** Clang emits one node per declaration,
   while the id formula includes the file. For external-linkage symbols the
   ingester keeps one canonical node per `(repo, qname)` (definition preferred,
   then smallest file) and rewrites edges to it. Internal-linkage symbols are
   already unique because `#<relpath>` is part of the qname. Stored node ids
   still follow the SPEC formula.
3. **Location reconstruction.** Clang JSON omits `file`/`line` when they match
   the previously emitted location, and expression nodes usually have a null
   `loc`. The ingester tracks the running file and derives missing line numbers
   from `range.begin.offset` against the file bytes.
4. **INSTANTIATES is best-effort.** Explicit template instantiations are not
   consistently exposed as addressable nodes in clang 23 JSON. Edges are added
   when a referenced/specialised declaration name matches a template symbol
   parsed in the same TU; no separate instantiation nodes are created.
5. **Generated-file detection.** Files under a path component equal to
   `.principle` or starting with `build` are marked `generated=true`. The
   fixture deliberately places the generated library build dir under the `gen`
   repo root so repo attribution (not the app build root) owns generated.cpp/h.
   Iterations 1-4 cover graph core, CMake/clang ingestion, OpenWrt, queries,
   ABI and the token benchmark; MCP/LSP/HTTP are iteration 5.

## Iteration 4 (queries, impact, context pack, ABI snapshot/diff, token benchmark)

1. **Context/bench repo-root resolution.** File nodes store only
   repository-relative paths, so `QueryEngine` resolves a repo root from the
   repo node's `path` attribute against the current directory and the database
   directory, or from an explicit `roots` mapping passed by tests. Artifacts
   still contain no absolute paths.
2. **ABI variant fixture shape.** `tests/fixtures/abi_v1` and `abi_v2` each
   wrap the minimal CMake project in a repo directory named `abi`, so both
   ingests produce the same qname `abi:Config` and can be diffed directly.
3. **ABI layout parsing.** Top-level fields are recognised by their exact
   three-space dump indent; nested/anonymous records are emitted as their own
   layouts. Bitfield byte offsets are kept (with the raw `bits` span), template
   spellings such as `Box<int>` match symbols by their base name inside one TU.
4. **Removed records are breaking.** The SPEC lists size/align/field rules;
   `abi diff` additionally reports a removed record under `breaking` and in the
   `removed` list, and a record addition under `compatible` and `added`.
5. **Duplicate layout keys.** Within one translation unit, a repeated record
   name is keyed with a deterministic `#N` suffix so every layout is retained;
   matching to symbols still uses the original short/qname suffix.

## Iteration 4 fixes from real-data smoke

1. **GCC compile databases.** Real CMake selected `/usr/sbin/c++` (GCC). AST
   and record-layout dumps require the clang driver, so every TU failed with
   `unrecognized command-line option '-Xclang'`. `TranslationUnit.clang_argv`
   now replaces the driver with `clang`/`clang++` by source extension and
   keeps the original flags. Include closure still uses the original compiler
   because `-M` is portable.
2. **AST size cap.** The app TUs produce ~97 MB of AST JSON because they pull
   in libuv and cJSON headers; the 64 MB cap rejected both. The cap is 256 MB
   per TU with jobs <= 4, timeout 90 s.
3. **C record layouts.** C dumps summarize records as
   `[sizeof=64, align=8]` without `dsize`/`nvsize` fields. The parser accepts
   the short form and defaults `dsize=sizeof`, `nvalign=align`; the previous
   full-form-only regex silently produced zero ABI records for cJSON.
4. **Explicit repo roots.** Repo nodes stored only the basename when `--repo`
   was used without `--workspace`, so context packing could not find source
   files. Repo attrs now store `os.path.relpath(repo, workspace-or-cwd)`
   (e.g. `../sources/libuv`). Fixture hashes are unchanged because their paths
   are under cwd; real-repo hashes change once at this fix.
5. **Context baseline.** Real cross-repo context can exceed a keyword-only
   baseline because the graph adds callee signatures from another repo. The
   metric is documented as a token estimate, not a quality score; see
   `docs/LIMITATIONS.md`.

## Iteration 5 (MCP, LSP, HTTP, CLI gaps)

1. **MCP transport.** Newline-delimited JSON-RPC 2.0 on stdio (one object per
   line), not Content-Length framing. `initialize` echoes the client's
   requested protocol version when present, otherwise `2024-11-05`.
   Responses are capped at 1 MB; a tool failure is a normal `tools/call`
   result with `isError: true`, while malformed requests use JSON-RPC errors.
2. **LSP.** Content-Length framing, read-only, capabilities limited to
   definition/references/hover/workspace symbols. UTF-16 conversions use the
   on-disk file text; clang byte columns are converted at response time.
3. **HTTP port.** `serve` defaults to `127.0.0.1:8765` per SPEC. `--http` is
   accepted as a no-op; the server is always HTTP. All responses are GET-only.
4. **Static graph export.** `graph --html` embeds the graph JSON in the same
   single-page viewer; click details and two-level impact are computed locally
   so the file works from `file://`. `--limit` caps nodes (default 400).
5. **`init`.** Creates the schema and records schema/creator/workspace only;
   it does not discover or ingest. Ingest remains the operation that populates
   the graph.
6. **Missing `graph`/`init` in earlier iterations.** These SPEC §3 commands
   were only added in iteration 5 after a contract check; no prior behavior
   depended on their absence.

## Iteration 5 review fixes

1. **HTTP concurrency.** The viewer uses `ThreadingHTTPServer` so an idle
   keep-alive connection cannot block other requests. SQLite connections are
   created with `check_same_thread=False` for `serve` and every request takes
   a server-wide lock; the graph is read-only, so this only serializes access
   to the shared connection.
2. **LSP framing limits.** `Content-Length` is capped at 4 MiB and headers at
   64 KiB. Malformed JSON/headers return `-32700`; fatal framing errors end
   the loop, while a bad body keeps the server alive.
3. **LSP lifecycle and errors.** After `shutdown`, further requests return
   `-32600`; `exit` without `shutdown` exits 1. Handler exceptions are logged
   to stderr and returned as `-32603` instead of aborting.
4. **MCP safety.** `abi_diff` accepts regular files only and caps baselines at
   10 MiB. Oversized tool results keep their prefix plus a truncation marker.
   Unknown tool arguments are rejected, and runtime failures use
   `isError:true` rather than `-32602`.
5. **`init` safety.** A non-empty database is not repointed unless `--force`
   is passed, preventing an existing graph from silently losing its workspace
   roots.
6. **HTTP graph query.** `/api/graph` selects only the requested node page in
   SQL before filtering edges; truncation responses carry the same no-store
   and nosniff headers as normal responses.
7. **Viewer layout.** The original radial ring placed every label on a circle
   and became unreadable above a few dozen nodes. The viewer is now a three-tab
   frontend: a `vis-network` graph (pan/zoom/drag, clustered and coloured by repo
   or kind, sized by degree, legend to show/hide groups), a `d3` collapsible
   `repo → dir → file → symbol` tree (`package → target` for OpenWrt), and a
   `mermaid` call-flow of a symbol's callers/callees. The detail panel leads
   with clickable callers/callees, then signature, `file:line`, ABI and degree.
   The three libraries are vendored under `principle/static/vendor/` so the
   viewer needs no network; the single-file `graph --html` export inlines them.
