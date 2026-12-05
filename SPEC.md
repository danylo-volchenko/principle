# Principle PoC — implementation spec v1

Authoritative build contract. Read `docs/POC-PLAN.md` first.
Repo root: `~/dev/poly/principle`. Python 3.14 stdlib only. No pip installs.
Available: clang/clang++ 23, cmake 4.5, ninja, sqlite3 (FTS5), git.
Test sources are outside this repo: `~/dev/poly/sources/{openwrt,cjson,libuv}`.
Bazel and Bitbake are OUT OF SCOPE for this PoC. Do not implement them.

## 1. Layout

```
principle/
  pyproject.toml            # project metadata, console script, no deps
  README.md
  SPEC.md
  docs/POC-PLAN.md
  docs/ARCHITECTURE.md
  docs/LIMITATIONS.md
  docs/REVIEWS.md
  docs/DEMO.md
  .gitignore                # .principle/, build/, __pycache__, sources, workbench
  principle/
    __init__.py
    __main__.py             # python -m principle
    model.py               # Node, Edge, stable_id, canonical json helpers
    db.py                  # GraphDB: schema, upsert, get, search, dump, hash
    discover.py            # repo discovery + repo/file node seeding
    query.py               # def/refs/callers/callees/impact/deps/path/context/stats
    bench.py               # token/byte/file baseline vs graph context
    abi.py                 # ABI snapshot/diff helpers over db attrs
    cli.py                 # argparse entrypoint
    ingest/__init__.py
    ingest/cmake.py        # compile_commands discovery + normalize + TU list
    ingest/clang_ast.py    # AST JSON -> symbols/calls/inherits
    ingest/includes.py     # clang -M -> INCLUDES edges
    ingest/abi.py          # -fdump-record-layouts-complete -> layout attrs
    ingest/openwrt.py      # static Makefile parser -> package/target graph
    mcp_server.py          # JSON-RPC 2.0 stdio, MCP tools
    lsp_server.py          # JSON-RPC stdio, LSP subset, UTF-16 positions
    http_server.py         # read-only HTTP API + HTML graph viewer
    render.py              # deterministic SVG/HTML rendering helpers
  tests/
    fixtures/cmake_ws/{core,gen,app}/...
    tests/fixtures/openwrt_mini/...
    test_db.py test_clang.py test_openwrt.py test_query.py
    test_determinism.py test_mcp.py test_lsp.py test_http.py test_cli.py
  scripts/
    bootstrap.sh demo.sh verify.sh real_smoke.sh
    mcp_smoke.py lsp_smoke.py
  editors/
    neovim.lua
```

Console script: `principle = principle.cli:main`. Also `python -m principle`.

## 2. Graph schema (SQLite)

```sql
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE nodes(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  qname TEXT NOT NULL,
  repo TEXT NOT NULL,
  file TEXT,
  line INTEGER,
  col INTEGER,
  end_line INTEGER,
  lang TEXT,
  attrs TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE edges(
  src TEXT NOT NULL,
  dst TEXT NOT NULL,
  kind TEXT NOT NULL,
  repo TEXT,
  file TEXT,
  line INTEGER,
  col INTEGER,
  attrs TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(src,dst,kind,file,line,col)
);
CREATE VIRTUAL TABLE nodes_fts USING fts5(
  id UNINDEXED, name, qname, file, tokenize='unicode61'
);
CREATE INDEX idx_nodes_kind ON nodes(kind);
CREATE INDEX idx_nodes_qname ON nodes(qname);
CREATE INDEX idx_edges_src ON edges(src,kind);
CREATE INDEX idx_edges_dst ON edges(dst,kind);
```

Rules:
- `id = kind + ":" + sha1(f"{kind}|{qname}|{repo}|{file or ''}").hexdigest()[:16]`
- `attrs` canonical JSON (`sort_keys=True`, separators `(",",":")`).
- Paths stored relative to repo root where possible; generated build files keep
  the build-root-relative path with `generated=true`.
- All list output sorted deterministically.
- `norm_dump()` emits sorted node/edge JSON lines; `graph_hash()` = sha256 of it.

Node kinds / qnames:
- repo: `repo:<name>`; name=repo dir name, attrs `{path, vcs, commit}`.
- file: `name=<relpath>`, `qname=<repo>:<relpath>`, attrs `{generated:bool, lang, sha256}`.
- symbol: qname `<repo>:<name>` at global scope, `<repo>:<scope>::<name>` when scoped, e.g. `core:Config`, `core:core_add`.
  Internal linkage: append `#<relpath>`. attrs include signature, kind_detail,
  linkage, is_definition, includes `abi` when computed.
- package: qname `openwrt:package:<name>`.
- target: qname `openwrt:target:<name>`.
- external: unresolved dependency placeholder, attrs `{unresolved:true}`.

## 3. CLI contract

Global: `--db PATH` (default `./.principle/graph.db`), `--json` (machine output),
`--quiet`.

Commands:
```
principle init [--workspace DIR]
principle ingest --repo PATH [--repo PATH ...] [--workspace DIR]
                 [--compile-db PATH] [--allow-configure] [--abi]
                 [--jobs N] [--reset]
principle status
principle search QUERY [--kind KIND] [--limit N]
principle def SYMBOL
principle refs SYMBOL [--limit N]
principle callers SYMBOL [--limit N]
principle callees SYMBOL [--limit N]
principle impact SYMBOL [--depth N] [--limit N]
principle deps PACKAGE [--reverse] [--depth N]
principle path FROM TO
principle context --symbol SYMBOL | --task TEXT [--budget TOKENS]
principle bench --task TEXT [--budget TOKENS]
principle abi snapshot --out FILE [--repo NAME]
principle abi diff --baseline FILE [--repo NAME]
principle graph --html --out FILE [--limit N]
principle mcp
principle lsp
principle serve --http [--host 127.0.0.1] [--port 8765]
```
Human output: `file:line: symbol  (kind, repo)`. `--json`: JSON object.
Exit 1 on unresolved symbol, 2 on usage error.

## 4. Ingestion

### discover
- Input repos explicit and/or workspace scan (depth <= 3 for markers).
- Markers: `compile_commands.json`, `CMakeLists.txt`, OpenWrt `rules.mk` +
  `package/` dir.
- Seed repo nodes, file nodes for source files (`.c,.cc,.cpp,.cxx,.h,.hpp,.hh,
  .hxx,.inc`), skip `.git`, `.principle`, build output, files > 8 MB.
- Record `meta` keys: `schema_version`, `clang_version`, `created_by`,
  `repos` (canonical JSON of repo name->commit), `workspace`.

### cmake
- Find existing `compile_commands.json` under repo/build dirs (depth <= 4).
- `--compile-db PATH` overrides.
- `--allow-configure`: run
  `cmake -S <repo> -B <repo>/.principle/build -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON`
  with timeout 300 s, cwd repo. Document that this executes project code.
- Normalize each entry: `directory`, `file` absolute, `arguments` (or
  `shlex.split(command)`), `output`.
- Attribute TU to the repo whose root is the longest prefix of `file`.
  Also attribute external source paths under any provided repo root.
- Dedupe by resolved file. Expose `TranslationUnit(path, directory, args, repo)`.

### clang_ast
- Run per TU with exact args, cwd `directory`, plus:
  `-fsyntax-only -Xclang -ast-dump=json -Wno-everything`.
- Strip flags: `-c`, `-o X`, `-MF X`, `-MT X`, `-MQ X`, `-MJ X`, `-MD`, `-MMD`,
  `-MP`, `-M`, `-MM`, `-fsyntax-only`, existing `-Xclang -ast-dump*`.
- Timeout 90 s, stdout cap 64 MB, stderr captured to `.principle/logs/`.
  Jobs = min(4, cpu), stable order. Skip TU on failure, record in meta stats.
- Parse JSON recursively. Skip `isImplicit`, nodes without resolvable file,
  files outside repo roots (unless generated under a repo's build root).
- Decl kinds -> symbol kinds:
  FunctionDecl=function, CXXMethodDecl=method, CXXConstructorDecl=constructor,
  CXXDestructorDecl=destructor, CXXRecordDecl=class|struct|union,
  RecordDecl=struct, EnumDecl=enum, EnumConstantDecl=enum_member,
  VarDecl=variable, FieldDecl=field, NamespaceDecl=namespace,
  FunctionTemplateDecl=template_function, ClassTemplateDecl=template_class,
  TypedefDecl=typedef.
- Location: use `loc`; for macro `spellingLoc`/`expansionLoc`, use expansionLoc
  for the symbol/usage position and keep spellingLoc in attrs.
- Linkage: `storageClass=="static"` or anonymous namespace -> internal.
- Calls: `CallExpr` / `CXXMemberCallExpr` / `CXXConstructExpr`; find
  `DeclRefExpr`/`MemberExpr` with `referencedDecl`, or `ctorDecl`; add `CALLS`
  edge with call-site file/line. Native AST ids are per-TU -> map to graph ids.
- Inheritance: `CXXRecordDecl.bases[*].type.qualType` -> `INHERITS` by name.
- File `DEFINES` symbol edge for each definition.
- Type/ABI-relevant: store `type` (qualType), `signature` (function param types),
  `access`, `virtual`, `pure`, `is_definition`.
- Never modify source files.

### includes
- Run `clang -M` with TU args (strip output flags), cwd directory.
- Parse make-style continuation, first target ignored, deps = resolved headers.
- Add file->file `INCLUDES` edges (dedupe). Mark generated when under build root.
- If `-M` fails, fall back to regex `#include "..."` resolved against repo roots
  and TU include dirs; record fallback in attrs.

### abi
- With `--abi`, per TU run `-Xclang -fdump-record-layouts-complete`.
- Parse blocks: record name, each `offset | [type] field`, trailing
  `[sizeof=N, dsize=N, align=N, nvsize=N, nvalign=N]`.
- Attach to matching record symbol from that TU (by name; if ambiguous, use
  qname scoped by definition file). attrs.abi =
  `{sizeof, align, fields:[{name,offset,type}], fingerprint}`.
- `abi snapshot` writes canonical JSON `{schema, repos, records:{qname:{...}}}`.
- `abi diff` compares records: added, removed, size/align change, field
  offset/type change -> `breaking` for size/align/offset removal, `compatible`
  for additions. Output sorted; exit 0 even with diffs; `--json` supported.

### openwrt
- Locate repos containing `rules.mk` + `package/`.
- Walk `package/**/Makefile` (depth unlimited), parse statically. NO shell,
  NO make execution, NO variable function evaluation beyond `$(...)` stripping.
- Handle continuation `\`, comments, `define NAME` ... `endef` blocks.
- Global vars: PKG_NAME, PKG_VERSION, PKG_RELEASE, PKG_SOURCE, PKG_SOURCE_URL,
  PKG_HASH, PKG_LICENSE, PKG_MAINTAINER, PKG_BUILD_DIR, PKG_CONFIG_DEPENDS.
- Package blocks `define Package/<name>`; per-block vars override globals:
  TITLE, SECTION, CATEGORY, SUBMENU, DEPENDS, PROVIDES, CONFLICTS,
  EXTRA_DEPENDS, URL, VARIANT.
- Multiple `define Package/*` in one Makefile -> multiple package nodes.
- DEPENDS token parsing:
  - `+libfoo` -> dep `libfoo`
  - `+PACKAGE_bar:libbaz` -> dep `libbaz`, condition `PACKAGE_bar`
  - `libfoo` -> dep `libfoo`
  - `@TARGET_x`, `@!LINUX_...`, `@(TARGET_x||TARGET_y)` -> condition only
  - `+@FOO` -> condition only
  - strip quotes; split on whitespace.
- `$(eval $(call BuildPackage,foo))` -> target node `openwrt:target:foo`
  with `BUILDS` edge to package foo.
- Resolve dep names to package nodes; missing -> external node
  `openwrt:package:<dep>` attrs `{unresolved:true}`.
- Store source Makefile path/line on both nodes and edges.
- Stats in meta: `openwrt.packages`, `openwrt.dep_edges`, `openwrt.files`.

## 5. Queries

- `resolve(text)`: id exact -> qname exact -> name exact -> FTS prefix ->
  substring; deterministic ordering (kind, repo, qname). Ambiguous => list.
- `def`: symbol node + `DEFINES` source file location; JSON includes
  `{id,qname,kind,file,line,col,signature,repo}`.
- `refs`: incoming `CALLS|REFERENCES`; include edge file/line, caller.
- `impact(depth)`: reverse BFS over `CALLS|REFERENCES|INHERITS|INCLUDES`
  (INCLUDES only for file seeds) from seed; result grouped by distance with
  `via` edge; cap limit.
- `deps(package, reverse, depth)`: BFS over `DEPENDS_ON`, include conditions.
- `path(a,b)`: BFS over all edges, return node/edge path.
- `context`: seeds from symbol or task keyword search; expand graph distance
  <= 2, prefer definitions/headers in seed repo; collect source snippets
  (definition +- 3 lines, max 60 lines/file); dedupe; stop at budget tokens
  (estimate = ceil(chars/4)); output files, symbols, snippets, estimated
  tokens, `baseline_tokens` (all keyword-matching files full text).
- `stats`: counts by kind/edge/repo; DB hash.

## 6. MCP server

- stdio, newline-delimited JSON-RPC 2.0. Logs to stderr only.
- `initialize` -> `{protocolVersion:"2024-11-05", capabilities:{tools:{}},
  serverInfo:{name:"principle",version}}`; accept client protocol version.
- `notifications/initialized` -> no response. `ping` -> `{}`.
- `tools/list` with JSON Schema for each tool.
- `tools/call` -> `{content:[{type:"text",text":<json>}],isError:false}`.
- Tools: search_symbols, get_definition, find_references, impact_analysis,
  package_dependencies, context_pack, abi_diff, graph_stats.
- Errors: -32700 parse, -32600 invalid request, -32601 unknown method,
  -32602 invalid params. Max response 1 MB; truncate with `truncated:true`.

## 7. LSP server

- stdio with `Content-Length: N\r\n\r\n<json>` framing.
- `initialize` capabilities: definitionProvider, referencesProvider,
  hoverProvider, workspaceSymbolProvider; serverInfo name `principle`.
- `textDocument/definition`: resolve symbol containing (file,line,character)
  or word at position; return Location(s) for definition.
- `textDocument/references`: include declaration if `context.includeDeclaration`.
- `workspace/symbol`: FTS query.
- `textDocument/hover`: markdown with signature, kind, repo, calls count.
- Positions: LSP is UTF-16; clang cols are bytes. Convert using file text.
- `shutdown` -> null; `exit` -> terminate.
- Read-only; never sends workspace edits.

## 8. HTTP viewer

- stdlib `http.server`, bind 127.0.0.1 default; `GET` only.
- `/api/stats`, `/api/search?q=`, `/api/symbol/<id>`,
  `/api/impact/<id>?depth=`, `/api/deps?name=`, `/api/graph?limit=`.
- `/` single HTML page, inline CSS/JS, no CDN: search, repo/kind filters,
  Three-tab viewer: vis-network graph (pan/zoom/drag, repo/kind clustering),
  d3 collapsible hierarchy tree, mermaid call-flow; libs vendored offline.
- Escape all HTML. Reject `..` paths. Response size cap.

## 9. Tests (stdlib unittest)

Fixtures authored fresh (no copied upstream code):
- `tests/fixtures/cmake_ws/core`: header struct `Config {int a; double b;}`,
  `core_add(Config)`, static helper duplicated in two files, macro-generated
  accessor, template function.
- `tests/fixtures/cmake_ws/gen`: CMake `add_custom_command` generates
  `generated.h/.cpp`; core/app consume it.
- `tests/fixtures/cmake_ws/app`: CMake consumes core+gen, `main.cpp` calls
  cross-dir symbols; compile DB has absolute core/gen paths.
- `tests/fixtures/openwrt_mini`: synthetic `rules.mk`, 3-4 package Makefiles
  with multi-package define, `+lib`, `+PACKAGE_x:lib`, `@TARGET_*`,
  `BuildPackage` eval.
- ABI variant: `core` uses `#ifdef ABI_V2` to change field type; two compile
  DBs -> snapshot diff detects breaking change.

Required tests:
- db: stable ids, upsert idempotent, FTS, normalized dump hash.
- clang: cross-repo CALLS edge, def location, internal linkage disambiguation,
  macro expansion location, include edge.
- openwrt: package count, dependency conditions, multi-package file,
  unresolved placeholder, BuildPackage target.
- query: refs, impact transitive, deps reverse, path, context budget.
- determinism: ingest twice -> same `graph_hash`.
- abi: breaking layout diff.
- mcp: spawn `python -m principle mcp`, initialize, tools/list, call all tools.
- lsp: spawn server, initialize, definition from app main -> core symbol,
  references >= 2, workspace/symbol non-empty. Include non-ASCII position test.
- http: start on ephemeral port, GET /api/stats, /api/search, /.
- cli: `--help`, ingest fixture, def --json exit codes.

`scripts/verify.sh`: run unittest discover + real smoke if sources exist +
determinism check; print PASS/FAIL; exit non-zero on failure.

## 10. Real smoke (`scripts/real_smoke.sh`)

- Requires `~/dev/poly/sources/{openwrt,cjson,libuv}`.
- Ingest OpenWrt (packages only) -> assert >= 800 packages, >= 300 dep edges,
  < 15 s, `busybox`/`base-files`/`libubox` present.
- Build `workbench/app` CMake against cJSON+libuv (cloned), ingest with
  compile DB -> assert cross-repo symbol edges and definition lookup.
- Print counts + timings as evidence.

## 11. Determinism, security, quality

- No timestamps, absolute workspace paths, or hash-map iteration order in
  artifacts. Sort everything.
- Never execute Makefiles/.bb. CMake configure only with explicit flag.
- Read-only servers; localhost default; caps on output/file size.
- No network at runtime.
- Type hints, docstrings, no third-party imports.
- README: prerequisites, exact bootstrap/demo/verify commands, MCP config
  (Cursor/Copilot), Neovim LSP config, limitations matrix, evidence outputs.
