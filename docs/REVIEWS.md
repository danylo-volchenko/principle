# Review log

Each iteration ends with tests plus a diff review. Findings below are the
issues that changed behavior; formatting nits are omitted.

## Iteration 1–2: graph, CMake, clang

| Finding | Fix | Evidence |
|---|---|---|
| Static symbols from different files shared one qname/id | internal-linkage qnames use `file#name`; ids include file | `tests/test_clang.py` internal linkage case |
| Clang JSON omits repeated file/line fields | location cache + byte-offset line reconstruction | cross-repo CALLS/def locations |
| Declaration and definition produced competing nodes | merge by `(repo, qname)`, prefer definition, rewrite edges | `merge_symbols_by_qname`; 82 tests |
| Wrapper commands corrupted the compiler argv | resolve `ccache`/`sccache`/`distcc`/`icecc`/`env` prefixes | `tests/test_cmake.py` |
| Missing DB/compile DB returned success | exit code 2 with stderr | CLI tests |
| AST output unbounded in memory | streamed temp file, size cap, per-TU timeout | ingest survives libuv/cJSON headers |

## Iteration 3: OpenWrt

| Finding | Fix | Evidence |
|---|---|---|
| Multi-package files and one-line `Package/x = $(call ...)` missed | recursive `define Package/*` parser + Default inheritance | `tests/test_ingest_openwrt.py` |
| Conditional deps treated as hard deps | conditions stored on edges; `@TARGET_*` parsed | `deps` output shows conditions |
| Unresolved dependencies dropped | external placeholder node | 24 unresolved on real OpenWrt |

## Iteration 4: queries, ABI, benchmark

| Finding | Fix | Evidence |
|---|---|---|
| `UPDATE` of merged symbols hit a primary-key collision | `UPDATE OR REPLACE` + orphan cleanup | full suite |
| Duplicate repo basenames collided | workspace-relative unique names | discovery tests |
| GCC compile DB made every AST/ABI call fail | force clang driver by source extension, keep flags | real ingest 41/41 TUs |
| 97 MB app AST exceeded 64 MB cap | cap raised to 256 MB, jobs <= 4 | 41/41 TUs |
| C layouts lack `dsize`/`nvsize` | accept short summary; default fields | 2,212 ABI records |
| Explicit `--repo` stored basename only | store cwd-relative repo path | real context reads 3 files |

## Real-data evidence

```
OpenWrt:   2,240 packages, 2,094 targets, 3,355 DEPENDS_ON edges, 24 unresolved
Workbench: 41/41 TUs, 2,211 symbols, 2,695 nodes, 6,371 edges, 2,212 ABI records
ABI:       app:DemoConfig sizeof=24 align=8 (include/bridge.h)
Cross-repo: def cJSON_CreateObject -> cjson:cJSON_CreateObject (cJSON.c:2609)
            refs demo_describe -> app:main (CALLS, src/main.cpp:10)
Context:   uv_tcp_connect 615 vs 6,450 tokens (90.47% reduction)
```

Known metric caveat: `demo_describe` context is larger than its keyword
baseline because it adds five cJSON callee signatures from another repo; the
baseline lacks that information. See `docs/LIMITATIONS.md`.

## Iteration 5: MCP, LSP, HTTP

| Finding | Fix | Evidence |
|---|---|---|
| Servers were absent from the CLI | added `mcp`, `lsp`, `serve`, plus `init` and `graph --html` | CLI tests |
| LSP positions are UTF-16; clang columns are bytes | conversion helpers driven by file text | non-ASCII LSP test |
| `workspace/symbol` with an empty query returned nothing | list first 100 symbols when query is blank | LSP test |
| Static graph export still called the HTTP API | embedded graph data; local details/impact | `graph --html` test, viewer screenshot |
| `/api/graph` duplicated export logic | shared `graph_payload()` | HTTP tests |
| MCP responses could be unbounded | 1 MB cap, `isError` for tool failures | MCP tests |

## Iteration 5 review hardening

| Finding | Fix | Evidence |
|---|---|---|
| Single-threaded HTTP server + keep-alive blocked the viewer | `ThreadingHTTPServer`, response lock, and `check_same_thread=False` on the read-only connection | concurrent HTTP tests |
| LSP trusted an unbounded `Content-Length` | 4 MiB message cap + 64 KiB header cap; malformed frames return `-32700` | large-length test |
| LSP had no shutdown state and exited 0 without `shutdown` | post-shutdown requests return `-32600`; `exit` without `shutdown` exits 1 | lifecycle tests |
| LSP handler errors escaped the loop | broad handler catch emits `-32603` and keeps serving | 115-test suite |
| Multi-line symbol containment used only the first line | containment now uses `end_line` | LSP source review |
| MCP `abi_diff` read any unbounded path | regular-file check + 10 MiB baseline cap | runtime-error test |
| MCP >1 MB responses replaced all data | content is truncated in place with a marker | truncation unit test |
| MCP runtime `ValueError` was reported as `-32602` | runtime failures return `isError:true`; only argument validation is `-32602` | runtime-error test |
| MCP unknown arguments were accepted | reject keys absent from the tool schema | error-code test |
| `init` silently rewrote an existing graph's workspace | refuse when nodes exist unless `--force` | CLI test |
| `/api/deps` was untested | endpoint test covers reverse/depth clamping | HTTP test |

Final interface evidence:

```
python3 -m unittest discover -s tests -> Ran 115 tests ... OK
MCP:  initialize, notifications/initialized, ping, tools/list, all 8 tools,
      -32601/-32602/-32700 error codes, runtime isError, 1 MB truncation
LSP:  definition app main -> core, references + declaration, hover,
      workspace symbols (including empty query), shutdown/exit, post-shutdown
      -32600, malformed -32700, oversized frame rejection, UTF-16
HTTP: ephemeral port, /, /api/stats, /api/search, /api/symbol, /api/impact,
      /api/deps, /api/graph limit, traversal 403, POST 405
CLI:  init (with --force), ingest, status, def, search, callers, graph --html,
      exit codes
```

`scripts/verify.sh` full run (unit + determinism + real smoke): PASS.
`docs/screenshots/viewer.png` is a headless Chromium capture of the exported
viewer on the real workbench graph.

## Viewer usability pass

The first viewer rendered every visible node on a ring and printed every
label. At a few hundred nodes the labels overlapped into an unreadable band of
text, and the ring carried no structure.

| Finding | Fix | Evidence |
|---|---|---|
| Radial ring gave no grouping | deterministic force layout, grouped by repo when several source repos exist, otherwise by node kind | workbench and OpenWrt screenshots |
| Every label was drawn at once | labels only for selected, hovered, impact and top-degree nodes; collision check against labels and node circles | viewer screenshots |
| Opening the viewer loaded hundreds of nodes by default | default top 80 by degree; search/repo/kind filters and `show all` expose the rest | hint text and viewer tests |
| Details panel was raw JSON | compact node summary with repo, qname, file:line, degree, neighbors and live definition/reference counts | manual viewer check |

The standalone export and the live HTTP viewer use the same layout code, so
`graph --html` and `serve` stay consistent.

## Viewer v2 (graphify-aligned)

User feedback on the first two viewer passes: the graph was "absolutely
unreadable", files/functions/packages sat on the same level, clicking a
function showed internal fields instead of insight, and there was no
drag/zoom/pan. The v2 viewer borrows the interaction model of
[graphify](https://github.com/safishamsi/graphify) (vis-network graph + d3 tree
+ mermaid callflow) and vendors the three libraries for offline use.

| Finding | Fix | Evidence |
|---|---|---|
| No pan/zoom/drag | `vis-network` canvas (forceAtlas2 physics, focus/select/hover) | `viewer.png` |
| Files/functions/packages flat | repo/kind clustering + legend toggles; collapsible `repo → dir → file → symbol` tree | `viewer.png`, `viewer-tree.png` |
| Click gave no insight | detail panel leads with clickable callers/callees, then signature, `file:line`, ABI, degree | `/api/node/<id>` + panel |
| No call trace | `mermaid` call-flow of callers/callees for a picked symbol | `viewer-callflow.png` |
| JS inlined in a Python string (escaping bugs) | viewer JS moved to `principle/static/viewer.js`, syntax-checked with `node --check` in tests | `ViewerAssetTest` |

New endpoints: `/api/tree` (full hierarchy), `/api/node/<id>` (rich detail).
Static assets served from `/static/*` and `/vendor/*`; the `graph --html`
export inlines all of them into one file.

## Open items

- Real ingest is not incremental; each run takes ~90 s for 41 TUs on this
  machine.
- Cross-machine graph hashes are not expected to match.
- The keyword baseline can be smaller than graph context for cross-repo
  symbols; see `docs/LIMITATIONS.md`.
