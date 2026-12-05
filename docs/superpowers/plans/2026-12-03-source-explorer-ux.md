# Source Explorer UX Implementation Plan

> **For agentic workers:** Implement this plan task-by-task with `superpowers:executing-plans`. Subagent-driven implementation requires explicit user authorization.

**Goal:** Replace the separate Graph, Tree, and Call flow experiences with a list-first Explore workspace for finding code and inspecting direct relationships, while keeping Overview.

**Architecture:** Keep the existing Python HTTP server, vanilla JavaScript, CSS, and vendored visualization libraries. Extend tree payloads so file rows have stable identity; build Explore from the existing tree, search, and node-detail data; make the selected symbol’s local map optional. Preserve both API-served and standalone-export modes, and clearly qualify relationship data that the standalone export cannot provide.

**Tech Stack:** Python 3.11+, `unittest`, existing HTTP API, vanilla JavaScript/CSS, vendored vis-network for the optional local map.

**Spec:** `docs/superpowers/specs/2026-12-03-source-explorer-ux-design.md`

## Global Constraints

- Keep Overview; replace Graph, Tree, and Call flow tabs with Overview and Explore.
- Keep symbol/file search and the compact hierarchy as primary Explore navigation.
- Show same-named results as distinct candidates; never silently select the first.
- Show callers and callees separately, with relationship type and file/line only when available.
- Keep the local map opt-in and limited to the selected item’s available neighbors.
- Do not add a visualization dependency or change indexing/relationship extraction.
- Do not imply that missing or truncated relationship data proves no dependency exists.
- Preserve standalone HTML export as well as the API-served viewer.
- Avoid source snippets or editor links unless current APIs substantiate them.
- Do not modify unrelated existing work or stage/commit files.

## Review Focus

- **Duplicate symbol names:** candidate buttons must retain distinct file/qualified identity; test `helper` search results and manually confirm no automatic selection.
- **Empty and zero-result searches:** retain a useful browse/search empty state and explain no matches; verify both states in the browser.
- **Partial relationship evidence:** rows without a source location must remain usable without fabricated file/line; test available edge provenance and manually inspect a missing-location case if fixture supports one.
- **Standalone export limits:** absent neighbors must not be presented as proof of no dependency; test exported markup and manually inspect a symbol omitted from the capped graph.
- **Keyboard and narrow screens:** search, hierarchy, results, relationship rows, and map controls must remain usable without mouse and without a fixed empty sidebar; manually verify keyboard flow and a 375px viewport.

---

## File Map

- Modify `principle/http_server.py`: add stable file identity to tree rows; replace tab/panel markup in both `HTML_PAGE` and `export_html()`.
- Modify `principle/static/viewer.js`: implement Explore shell/bootstrap, search, hierarchy selection, direct-relationship lists, empty/error states, deep-link mapping, embedded-mode behavior, and optional local map.
- Modify `principle/static/viewer.css`: style list-first Explore and responsive hierarchy/details layout.
- Modify `tests/test_http.py`: assert API identity/provenance, page/export structure, and existing viewer syntax.

No new runtime dependencies or source files planned.

## Interfaces

- `tree_payload(engine)` continues returning `{"roots": [...]}`; selectable file rows add `id` and `type: "file"` while remaining hierarchy branches when they contain symbols.
- `/api/search?q=...&limit=...` remains the served-mode search interface. Results remain candidates with `_node_row` fields (`id`, `kind`, `name`, `qname`, `repo`, `file`, `line`, etc.).
- `/api/node/<id>` remains the served-mode detail interface: `{"node", "definition", "callers", "callees"}`. Relationship entries retain `{edge, node}` shape; read `edge.kind`, `edge.file`, and `edge.line` when present.
- In standalone mode, search traverses embedded tree data; details/local map use only relationships present in the embedded graph. Communicate that export data may be limited rather than claiming there are no relationships.
- `viewer.js` Explore functions:
  - `searchExplore(query)` gets served or embedded candidates.
  - `renderExploreResults(items)` renders explicit candidate choices.
  - `renderExploreTree(roots)` renders the compact hierarchy.
  - `selectExploreItem(item)` updates selection and fetches/derives details.
  - `renderExploreDetail(detail)` renders identity, location, and relationship lists.
  - `renderRelationshipRows(rows, direction)` creates caller/callee rows.
  - `renderLocalMap(detail)` renders the optional selected-item neighborhood only.

## Tasks

### Task 1: Make tree files selectable and pin data contracts

**Files:**
- Modify: `principle/http_server.py:_file_tree`
- Test: `tests/test_http.py`

**Interfaces:**
- Consumes: existing file `Node.id`, `Node.file`, and tree path grouping.
- Produces: file tree rows with stable `id` and `type: "file"`; callers/callees continue exposing source provenance through each `edge`.

- [ ] **Step 1: Write failing API contract tests**

Add `test_tree_file_nodes_have_selectable_identity`: recursively traverse `/api/tree` and assert at least one file row, each file row has a non-empty `id` and `type == "file"`, and file rows can still contain symbol children.

Add `test_search_preserves_duplicate_helper_candidates`: request `/api/search?q=helper`, filter results with `name == "helper"`, assert at least two results with distinct non-empty `file` values. The CMake fixture defines same-named static `helper` functions in multiple files.

Add `test_node_endpoint_relationship_rows_include_edge_provenance`: select `core_add` as `test_node_endpoint` does, require a callee row, and assert its `edge` exposes non-empty `file` and `line`.

- [ ] **Step 2: Run focused tests and verify expected failures**

Run: `python -m unittest tests.test_http.HTTPTest.test_tree_file_nodes_have_selectable_identity tests.test_http.HTTPTest.test_search_preserves_duplicate_helper_candidates tests.test_http.HTTPTest.test_node_endpoint_relationship_rows_include_edge_provenance -v`

Expected: file identity assertion fails; duplicate candidate and provenance tests pass if current API already supplies those contracts. If either latter test fails, fix only the missing backend contract in the owning existing helper/serializer before proceeding.

- [ ] **Step 3: Add identity to file rows**

In `_file_tree(repo, members)`, associate each emitted file path with its existing file `Node`; add that node’s `id` and `type: "file"` to the file row. Preserve nested directory/file structure and symbol children.

- [ ] **Step 4: Run focused and HTTP tests**

Run: `python -m unittest tests.test_http.HTTPTest.test_tree_file_nodes_have_selectable_identity tests.test_http.HTTPTest.test_search_preserves_duplicate_helper_candidates tests.test_http.HTTPTest.test_node_endpoint_relationship_rows_include_edge_provenance -v`

Expected: PASS.

### Task 2: Replace view tabs with Overview and Explore shell

**Files:**
- Modify: `principle/http_server.py:HTML_PAGE`, `export_html()`
- Modify: `principle/static/viewer.js`
- Modify: `principle/static/viewer.css`
- Test: `tests/test_http.py`

**Interfaces:**
- Consumes: Task 1 tree contract.
- Produces: matching server/export markup with `data-tab="overview"` and `data-tab="explore"`; Explore has labeled search, results, hierarchy, main content/empty state, caller/callee regions, and a hidden local-map region.
- Stable Explore IDs: `#explore-search`, `#explore-results`, `#explore-tree`, `#explore-main`, `#explore-empty`, `#explore-callers`, `#explore-callees`, `#explore-map-toggle`, and `#explore-map`.

- [ ] **Step 1: Write failing markup and export tests**

Update `test_index_page` to assert Overview and Explore tabs, assert old Graph/Tree/Call flow tab buttons are absent, and assert every stable Explore ID listed in Task 2's Interfaces.

Add `test_standalone_export_contains_explore_shell`: create `QueryEngine` over `self.open_db()`, call `export_html(engine)`, close the DB in `finally`, and assert the same two tabs and Explore control IDs appear in the exported document.

- [ ] **Step 2: Run tests and verify expected failures**

Run: `python -m unittest tests.test_http.HTTPTest.test_index_page tests.test_http.HTTPTest.test_standalone_export_contains_explore_shell -v`

Expected: FAIL because old tab/panel markup remains.

- [ ] **Step 3: Implement shared Explore shell in both HTML builders**

Update `HTML_PAGE` and the page template returned by `export_html()` to expose the same Explore IDs and semantic structure. Keep Overview markup/data intact. Remove permanent empty detail `<aside>`; place pre-selection guidance in Explore main content. Replace tab bootstrap so it binds Overview/Explore only, still renders Overview, and activates Explore’s empty shell without querying removed legacy controls or eagerly loading the global graph. Map legacy `tab=graph|tree|callflow` values to Explore so existing links do not target missing panels.

- [ ] **Step 4: Style list-first and responsive layout**

Style a compact hierarchy beside selected-item content; keep relationship rows readable and map hidden by default. At narrow widths, stack or collapse hierarchy so details do not share space with a fixed-width empty panel. Use visible focus states and labeled controls.

- [ ] **Step 5: Run markup tests**

Run: `python -m unittest tests.test_http.HTTPTest.test_index_page tests.test_http.HTTPTest.test_standalone_export_contains_explore_shell tests.test_http.ViewerAssetTest.test_viewer_js_syntax -v`

Expected: PASS for served/export markup and JS syntax.

- [ ] **Step 6: Browser-smoke the transitional shell**

Serve a fixture-backed DB and open both `/` and `/?tab=graph` in Chromium. Confirm Overview renders, Explore opens its guided empty state, no console error occurs from removed controls, and the legacy URL lands on Explore.

Expected: page remains usable between shell migration and Task 3 interactions.

### Task 3: Implement search, hierarchy, selection, and relationship lists

**Files:**
- Modify: `principle/static/viewer.js`
- Modify: `principle/static/viewer.css`
- Test: `tests/test_http.py`

**Interfaces:**
- Consumes: Task 1 tree rows and existing `/api/search` and `/api/node/<id>` contracts.
- Produces: explicit candidate selection, browseable hierarchy, selected-item details, separate caller/callee rows, and keyboard-operable controls.

- [ ] **Step 1: Add page-level behavior assertions**

Add/extend `test_index_page` assertions for `role="tablist"`/`role="tab"`, a labeled `#explore-search` input, and distinct results/hierarchy/relationship containers. Keep the existing no-CDN assertion.

- [ ] **Step 2: Implement Explore behavior in `viewer.js`**

Implement the interfaces listed above. In served mode, load `/api/tree`, call `/api/search` for non-empty queries, and load `/api/node/<id>` after an explicit selection. Do not select the first search result automatically. In embedded mode, search the embedded hierarchy and derive details only from included graph data.

Render candidate identity using qualified name and file path where available. Render files and symbols as selectable hierarchy entries; make expansion and selection separately operable. Use native buttons/links with clear accessible names, visible focus, and an announced result count. Relationship rows must separate callers from callees, include relationship kind, include `file:line` only when available, and select the target item when activated. Show distinct no-query, no-match, no-selection, loading, and request-error states.

When standalone graph data omits a selected symbol or its edges, say relationship data is unavailable/limited in this export; do not state that no callers or dependencies exist.

- [ ] **Step 3: Add/retain JavaScript syntax verification**

Run: `python -m unittest tests.test_http.ViewerAssetTest.test_viewer_js_syntax -v`

Expected: PASS (`node --check` returns 0).

- [ ] **Step 4: Browser-smoke search and navigation**

Run: `python -m unittest tests.test_http -v`. For live Chromium smoke, create a fixture DB with `python -c 'from tests.support import run_ingest; run_ingest("/tmp/opencode/principle-explore-smoke.db")'`, then serve it with `python -m principle --db /tmp/opencode/principle-explore-smoke.db serve --host 127.0.0.1 --port 8765`. Verify `helper` displays multiple file-qualified candidates without auto-selection; selecting each candidate changes identity/details; selecting a caller/callee navigates to it; empty and zero-result states remain clear; standalone export searches its embedded tree and labels unavailable relationship data honestly.

Expected: all actions work without a graph click or first-result guess.

### Task 4: Add opt-in local map and preserve navigation compatibility

**Files:**
- Modify: `principle/static/viewer.js`
- Modify: `principle/static/viewer.css`
- Modify: `principle/http_server.py` only if export data needs an explicit limitation marker
- Test: `tests/test_http.py`

**Interfaces:**
- Consumes: selected item plus available callers/callees from Task 3.
- Produces: hidden-by-default map centered on selected item, bounded to its available direct neighbors; legacy Graph/Tree/Call flow deep links resolve to Explore.

- [ ] **Step 1: Add failing compatibility assertion**

Add a test for standalone export’s explicit limited-data notice or equivalent copy in the Explore shell. Keep existing tree, graph-limit, and static-asset tests passing.

- [ ] **Step 2: Implement opt-in map**

Make “Show local map” reveal an existing vis-network view containing only the selected symbol and its available direct caller/callee neighbors. Reuse existing relationship data; do not fetch/render the global graph for this control. Label the view as a local/available-neighbors map, and keep direct relationship lists as the default view. Hide/collapse the map on deselection or when no map data exists.

- [ ] **Step 3: Preserve deep links and standalone limitations**

Add a regression check for the Task 2 view-query mapping: `overview` still opens Overview and legacy `graph`, `tree`, and `callflow` values open Explore. Preserve the existing query parameter key. Add an export-side notice that standalone relationships are limited to data embedded in the exported graph, so absence does not imply no dependency.

- [ ] **Step 4: Run focused and full checks**

Run: `python -m unittest tests.test_http -v`

Expected: PASS, including standalone export, API contract, and JavaScript syntax tests.

Run: `python -m unittest`

Expected: PASS (or existing environment/toolchain skips only).

- [ ] **Step 5: Manually verify keyboard and responsive behavior**

In Chromium, use only keyboard to move through tabs, search candidates, hierarchy expansion/selection, relationship rows, and map toggle. At 375px viewport width, confirm hierarchy stacks/collapses and selected-item details remain readable without a fixed empty panel. Confirm Overview remains unchanged and Explore remains list-first.

Expected: all controls are reachable and operable; no horizontal overflow makes core details unusable.

## Self-Review

- **Spec coverage:** Overview retained (Tasks 2–4); search and candidate disambiguation (Task 3); hierarchy and selectable files (Tasks 1 and 3); selected identity and direct relationships/evidence (Task 3); relationship navigation (Task 3); optional local map (Task 4); empty/error states (Task 3); responsive and keyboard behavior (Tasks 2–4); served and standalone modes (Tasks 2–4); evidence limitations (Tasks 3–4).
- **Step granularity:** each task separates contract tests, implementation, and verification; no unrelated redesign or dependency work.
- **Type/interface consistency:** file IDs come from existing DB file nodes; served detail remains `{node, definition, callers, callees}` with `{edge, node}` relationship rows; embedded mode derives only from exported tree/graph.
- **Review Focus checks:** duplicate fixture helpers, unavailable edge locations, embedded graph limits, empty states, keyboard use, and narrow layout are explicitly tested or placed in browser smoke steps.
- **Scope:** only the four files listed in File Map; no product behavior beyond approved Explore design.
