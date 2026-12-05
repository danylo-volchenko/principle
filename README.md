# Principle — deterministic context engine (PoC)

Principle ingests build-system facts from a compiled multi-repo C/C++ codebase,
builds one deterministic graph, and serves that graph to:

- **AI agents** over an MCP stdio server;
- **editors** over an LSP stdio server;
- **humans** over a CLI and a read-only localhost HTML viewer.

The PoC is Python 3.11+ (tested on 3.14) **stdlib only**: no pip packages, no
LLM calls, no cloud. Static facts come from clang; OpenWrt is parsed at the
package/build level.

## What is implemented

- CMake `compile_commands.json` discovery and normalization.
- Clang AST ingestion: symbols, definitions, calls, references, inheritance,
  template instantiations, include closure.
- ABI record layouts via clang, with snapshot/diff (breaking size/align/offset
  and field-type changes).
- OpenWrt package graph: packages, targets, `DEPENDS`, conditions, `PROVIDES`,
  `CONFLICTS`, `BuildPackage`, `Package/x/Default`.
- Deterministic SQLite + FTS5 graph (`graph_hash`, stable ids, no timestamps).
- Queries: definition, references, callers/callees, impact, dependency tree,
  path, context packing, stats, token benchmark.
- MCP, LSP, and HTTP interfaces over the same query layer.

Bazel and Bitbake are **not** in this PoC. See `docs/LIMITATIONS.md`.

## Quick start

```bash
cd ~/dev/poly/principle
./scripts/bootstrap.sh      # tools, shallow clones, workbench build, tests
./scripts/demo.sh           # fixture queries
./scripts/demo.sh --real    # multi-repo workbench ingest + cross-repo queries
./scripts/verify.sh         # tests + determinism + real smoke
```

`bootstrap.sh` clones into `~/dev/poly/sources/{cjson,libuv,openwrt}` and
copies the demo workbench to `~/dev/poly/workbench/app`. Override the root
with `POLY_ROOT=/path`.

The PoC repository stays separate from those clones.

## Ingest

```bash
# CMake multi-repo + clang AST + ABI
python3 -m principle --db /tmp/poly.db ingest \
  --repo ~/dev/poly/workbench/app \
  --repo ~/dev/poly/sources/cjson \
  --repo ~/dev/poly/sources/libuv \
  --compile-db ~/dev/poly/workbench/app/build/compile_commands.json \
  --abi --jobs 4

# OpenWrt package graph (static, no build)
python3 -m principle --db /tmp/openwrt.db ingest \
  --repo ~/dev/poly/sources/openwrt --jobs 4

python3 -m principle --db /tmp/poly.db status
```

Ingest is read-only with respect to source trees. CMake configure is not run
unless you pass `--allow-configure`; an existing compile database is preferred.

## CLI

```bash
DB=/tmp/poly.db
python3 -m principle --db $DB def cJSON_CreateObject
python3 -m principle --db $DB refs demo_describe
python3 -m principle --db $DB impact demo_describe --depth 2
python3 -m principle --db $DB context --symbol demo_describe --budget 2000
python3 -m principle --db $DB bench --task uv_tcp_connect --budget 4000
python3 -m principle --db $DB abi snapshot --out abi.json
python3 -m principle --db $DB abi diff --baseline abi.json
```

Add `--json` for machine-readable output, `--quiet` to suppress prose.
Missing databases or compile databases exit with code 2.

## MCP (Cursor / Copilot / any MCP client)

```bash
python3 -m principle --db /abs/path/poly.db mcp
```

Example client configuration:

```json
{
  "mcpServers": {
    "principle": {
      "command": "python3",
      "args": ["-m", "principle", "--db", "/abs/path/poly.db", "mcp"]
    }
  }
}
```

Tools: `search_symbols`, `get_definition`, `find_references`,
`impact_analysis`, `package_dependencies`, `context_pack`, `abi_diff`,
`graph_stats`. Transport is newline-delimited JSON-RPC 2.0 on stdio; logs go
to stderr. Cursor reads `mcpServers`; VS Code Copilot's `.vscode/mcp.json`
uses the same object under `"servers"`.

## LSP (Neovim)

```bash
python3 -m principle --db /abs/path/poly.db lsp
```

Minimal Neovim setup:

```lua
local db = "/abs/path/poly.db"
vim.lsp.start({
  name = "principle",
  cmd = { "python3", "-m", "principle", "--db", db, "lsp" },
  root_dir = vim.fn.getcwd(),
  capabilities = vim.lsp.protocol.make_client_capabilities(),
})
```

Use `gd` for definition, `gr`/`grr` for references, `K` for hover, and
`:lua vim.lsp.buf.workspace_symbol("")` for workspace symbols. See
`editors/neovim.lua`.

## HTTP viewer

```bash
python3 -m principle --db /tmp/poly.db serve --port 8765
# open http://127.0.0.1:8765/
```

The page has three tabs:

- **Graph** — pan (drag), zoom (scroll/pinch), drag nodes, hover tooltips, and
  click-to-inspect, via vendored `vis-network`. Nodes are clustered and coloured
  by repo (or by kind), sized by degree, with a legend to show/hide each group.
- **Tree** — a collapsible `repo → directory → file → symbol` hierarchy (or
  `package → target` for OpenWrt) via vendored `d3`.
- **Call flow** — a `flowchart` of a picked symbol's callers/callees via
  vendored `mermaid`.

Clicking a node opens a detail panel that leads with **clickable callers and
callees**, then signature, `file:line`, ABI layout (structs) and degree. All JS
is vendored under `principle/static/`, so the viewer works with no network. The
server is GET-only, binds localhost by default, and has no authentication — do
not expose it publicly.

![viewer](docs/screenshots/viewer.png)

Tree and call flow:

![tree](docs/screenshots/viewer-tree.png)
![callflow](docs/screenshots/viewer-callflow.png)

Export the same view as a standalone file (embedded data + libs, no server):

```bash
python3 -m principle --db /tmp/poly.db graph --html --out graph.html --limit 200
```

## Real-data evidence

On the author's machine (clang 23.1.5, 12 cores):

```
OpenWrt:   2,200+ packages, 3,355 DEPENDS_ON edges, 24 unresolved, ~2 s
Workbench: 41/41 TUs, 2,211 symbols, 2,695 nodes, 6,371 edges, 2,212 ABI records
ABI:       app:DemoConfig sizeof=24 align=8
Cross-repo: def cJSON_CreateObject -> cjson:cJSON_CreateObject (cJSON.c:2609)
            refs demo_describe -> app:main (CALLS, src/main.cpp:10)
Benchmark: uv_tcp_connect 615 vs 6,450 tokens (90.47% reduction)
```

Tests: `python3 -m unittest discover -s tests`. See `docs/REVIEWS.md` for the
review findings and `docs/DEVIATIONS.md` for exact behavior differences.

## Layout

```
principle/            CLI, graph, queries, servers
principle/ingest/     CMake, clang AST/includes/ABI, OpenWrt
tests/                stdlib unittest + authored fixtures
scripts/              bootstrap, demo, verify, real_smoke
examples/workbench/   demo multi-repo app copied by bootstrap
docs/                 architecture, limitations, deviations, review log
SPEC.md               authoritative build contract
```

## Limitations

This is a PoC, not a production indexer. No incremental rebuild, no Bazel, no
Bitbake, no Rust/Go, no OpenWrt AST, no packaged VS Code extension. Read
`docs/LIMITATIONS.md` before quoting the benchmark or deploying a server.
