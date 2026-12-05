# Graph Hierarchy Plan

Goal: make the Graph tab legible on first open by replacing the flat 2695-node
force graph with a zoomable cluster hierarchy that mirrors the directory tree.

## Decisions (confirmed with user)
- **Default = hierarchical overview** (3 repo bubbles + bold aggregate edges).
- **libuv sub-divided by directory** (src / include / test / docs).
- **Integration edges aggregate + count** (one bold edge per pair, labeled).

## Data reality (real4.db)
- repos: libuv 2427 · cjson 258 · app 10.
- cross-repo edges: 23 total — app→cjson 15, app→libuv 8, cjson↔libuv 0.
- node.file = repo-relative path (`src/unix/core.c`); dir = path components.
- libuv dirs: src 1204 · include 967 · test 221 · docs 34.
- cjson mostly flat: cJSON.c 146 · tests 91 · fuzzing 3. app: src 4 · include 5.

## Hierarchy
- Level 0 (root): repo bubbles (`app` / `cJSON` / `libuv`), size ∝ √symbols,
  edges = cross-repo aggregate with count.
- Level 1+: repo → dir → … → file → symbols (leaf = existing type-colored
  symbol graph, detail panel / search / showImpact preserved).

## Phases
1. **Server** (`http_server.py`): `cluster_payload(engine, path)` returns one
   level (`{path,parent,label,leaf,clusters:[{id,name,type,count,path}],edges:[{src,dst,count}]}`);
   `/api/clusters?path=` route; `clusters_all()` inlined into `export_html`.
2. **Client** (`viewer.js`): `getClusters`, `renderClusterLevel` (bubbles +
   aggregate edges), `renderSymbolLeaf` (scoped `renderGraph`), `drillCluster`,
   `backCluster`, breadcrumb; `focusNode` drills to the symbol's file.
3. **CSS** (`viewer.css`): breadcrumb bar, cluster-bubble/label/edge styles,
   gbar shown only at leaf.
4. **Verify**: unittest + `node --check` + `visual_check.sh` + regenerate
   screenshots.

## Status: COMPLETE

### Hierarchical graph (repo → dir → file → symbol)
- Server: `cluster_payload` / `clusters_all` / `/api/clusters` + inline export.
- Client: `renderClusterLevel` (bubbles + aggregate edges), `drillCluster`,
  `backCluster`, breadcrumb. Repo bubbles now `shape: "dot"` (box ignored size).

### Levels switcher (Repos · Files · Symbols · All)
Follow-up after user wanted connection detail. `state.graphMode` +
`setGraphMode` + `#level-switch` segmented control in the cluster bar.
- **Repos**: hierarchical default (drill-in bubbles).
- **Files**: 481 file nodes, edges = include (amber) / call (mint) / use (violet).
- **Symbols**: type-colored symbol graph, connectors-first (771 cross-file
  bridge symbols) with "show all" toggle (2211).
- **All**: symbols clustered by file → repo via vis clustering; click to expand.
  Edge colors: call `#34d3a6`, use `#8f9bf0`, include `#e0b15a`, define `#56c7d8`.
- Server: `relations_payload` + `/api/relations?mode=files|symbols|all`.
- Deep-link: `?tab=graph&level=repos|files|symbols|all`.

### Verified
123 tests OK · `node --check` OK · `visual_check.sh` PASS (all 4 tabs).
Screenshots: `viewer-levels-{repos,files,symbols,all}.png` + tab shots.
