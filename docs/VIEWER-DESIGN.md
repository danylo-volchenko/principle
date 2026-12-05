# Principle Viewer — UI/UX Design

A plain-language definition of what the browser viewer shows and why, so a
reader who knows nothing about the internals can understand the demo. The
design is cross-referenced against `graphify` (the user's reference tool) and
common code-intelligence conventions (Sourcegraph, Sourcetrail, VS Code).

---

## 1. What the product is (in one sentence)

**Principle** reads the *build* of a C/C++ codebase (compile commands, headers,
struct layouts, and package recipes) and turns it into an exact, searchable map
of "what lives where, what calls what, and what breaks if I change it".

A normal code editor shows you **text files**. Principle shows you the
**structure** — the graph that connects files, functions, structs, and packages
across repositories. This is the thing AI agents and developers waste tokens
rebuilding by hand.

The viewer is the *human* window onto that map (an MCP server is the *AI*
window; an LSP server is the *editor* window).

---

## 2. The mental model the viewer must teach

A reader opening the demo should learn these four facts, in order:

1. **What is here** — how many repositories, files, functions, packages.
2. **What depends on what** — which repos/packages call into each other.
3. **What lives where** — the folder/file/symbol containment tree.
4. **What happens if I touch X** — callers, callees, and impact of one symbol.

The tabs are ordered to teach exactly this. Each tab is one fact.

---

## 3. The tabs

### Tab 0 — **Overview** (default, new)
*Answers: "what am I looking at?"*

| Element | Content |
|---|---|
| Headline | "Principle — a map of this codebase's structure & dependencies" |
| Stat cards | Repos, Files, Symbols, Packages, Dependencies (edge count) |
| Repo cards | one card per repository: name, role, counts, and "depends on →" chips showing its cross-repo dependencies |
| Top symbols | the most-connected functions/structs ("the backbone"), clickable → jumps to Graph with that node focused |
| Top packages | (OpenWrt DBs only) packages with the most dependents |

*Cross-reference:* graphify's `GRAPH_REPORT.md` (god nodes, communities,
surprising connections) — but surfaced as cards/chips, not a markdown wall.

### Tab 1 — **Graph**
*Answers: "what depends on what?"*

- A force-directed graph (vis-network) of nodes and edges.
- **Nodes** = files, functions, structs, packages, repos. Sized by how connected
  they are; the busy ones are the architecture.
- **Edges** = calls / dependencies / "builds" (package→target).
- **Legend** = human labels ("function", "variable", "struct", "file",
  "package", "repo") with color swatches; toggle a group to hide it.
- **Color-by** = "repo" (which repository owns it) or "type" (what kind of
  thing it is).
- Interactions: drag empty space to pan, scroll to zoom, drag a node to move
  it, click a node for details, type to search and jump.

*Cross-reference:* graphify's `graph.html` (vis-network + community legend).

### Tab 2 — **Tree**
*Answers: "what lives where?"*

- A left-to-right collapsible tree of **containment**:
  `repository → folder → file → symbol` (or `repository → package → target`
  for OpenWrt).
- Repos are colored distinctly; each level gets a stable color.
- Node labels wrap; every collapsed node shows a `(N)` descendant count.
- Buttons: **expand all / collapse all**.
- Click a folder to expand it; click a symbol to jump to it in the Graph.

*Cross-reference:* graphify's `tree.html` (D3 collapsible tree, left-to-right,
depth-colored, wrapText, descendant counts).

### Tab 3 — **Call flow**
*Answers: "what happens if I touch X?"*

- Pick a symbol → a top-down flowchart (mermaid) of its **callers** (who calls
  it, above) and **callees** (what it calls, below).
- The focused symbol is highlighted in mint; callers are light-mint, callees are amber.

*Cross-reference:* graphify's `callflow.html` (mermaid flowcharts).

---

## 4. The details panel (side, shared by all tabs)

When you click a node, the right-hand panel shows, in this order:

1. **Type + name** (a colored badge: function / variable / struct / …).
2. **Callers** and **callees** — clickable lists, click to jump.
3. **Signature** and **file:line**.
4. **ABI layout** (for structs — size, alignment, fields).
5. **Impact** — how many things break if this changes.

*Cross-reference:* graphify's sidebar node-info panel (label, type, source,
degree, clickable neighbours), extended with Principle's callers/callees/ABI.

---

## 5. Style rules

- **Dark only** — near-black neutrals with a mint accent (`#34d3a6`) and amber
  secondary (`#e0b15a`), taken from the pitch deck (`principle-pitch.html`).
- One **left-to-right** reading order; tabs at top; search top-right.
- **No internal jargon** in the UI: never show raw `qname`, node `id`, `kind`
  codes, or `symbol_kind` strings to the user — always a human label.
- **Hints** under the header explain the active tab in one line.
- The graph is the *only* free-form canvas; Tree and Call-flow are structured
  (they read like a document, not a hairball).

---

## 6. What must NOT regress

- Determinism: the viewer is read-only over the graph; the graph hash must not
  change (viewer never writes the graph).
- Offline: all JS/CSS vendored, no CDN.
- Tests: `node --check` on viewer.js, HTTP endpoint tests, `visual_check.sh`
  DOM assertions.
