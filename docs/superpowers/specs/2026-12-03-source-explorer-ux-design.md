# Source Explorer UX Design

**Status:** Approved
**Date:** 2026-12-03
**Decision:** Approach B, with the list-first layout selected in the mockup

## Intent

Replace the diagram-first Graph, Tree, and Call flow experience with a task-first source explorer. Help developers browse code and answer practical questions—what is this symbol, where does it live, and what calls or depends on it—without first decoding a large visualization.

Working articulation of the user’s feedback, not a verbatim user quote: “These views make me decode diagrams before I can answer practical code questions. I want to browse code, understand relationships, and see evidence—not study visualization.”

## Goals

- Make symbol and file search the primary entry into exploration.
- Present project containment in a compact, familiar hierarchy.
- Show selected-symbol relationships as readable caller/callee lists by default.
- Include qualified names, relationship type, and available file/line evidence.
- Keep a focused local relationship map available as an optional view.
- Make ambiguous symbol matches explicit; never silently choose the first result.
- Avoid a large, empty details pane before the user selects an item.
- Keep Overview available as the project summary.

## Non-goals

- Make a whole-repository graph the primary navigation surface.
- Add a new graph, tree, or call-flow visualization library.
- Change code indexing or relationship extraction semantics.
- Promise source snippets or external editor integration unless existing data and APIs support them.
- Redesign unrelated overview metrics or repository analysis.

## Approaches considered

1. **Tune the three existing views.** Lowest change cost, but retains separate visualization-first workflows and their current mental model.
2. **Build a source explorer.** Combine search, hierarchy, selected-symbol relationships, and source evidence in one workspace; make the local map optional. **Selected.** Best matches the user’s preference for code browsing and readable evidence while preserving graph as a supporting tool.
3. **Make query/report primary.** Reduce reliance on visual views and lead with textual answers. Lower visual load, but weaker for exploratory browsing and direct navigation.

## Proposed experience

Keep **Overview** as the summary entry. Consolidate Graph, Tree, and Call flow into one **Explore** workspace:

1. **Search at top:** search files and symbols. Results distinguish same-named symbols by qualified name and file path. Ambiguous matches remain a candidate list until the user chooses.
2. **Compact project hierarchy at left:** browse folders, files, and symbols. Expanding and selecting items should work with mouse and keyboard.
3. **Main content area:** show selected item’s kind, qualified name, and location, then a **Direct relationships** list with callers and callees clearly separated.
4. **Relationship evidence:** each row shows target symbol, relationship type, and file/line location when available. Selecting a row selects that symbol and refreshes the explorer. If source snippets are unavailable, show the location rather than implying code can be opened.
5. **Optional local map:** a “Show local map” action opens a focused neighborhood around the selected symbol. Keep it bounded and labeled; do not make a whole-repository hairball the default.
6. **Empty state:** before selection, use the main area to explain how to search or browse. Do not reserve a permanently visible, empty details panel.
7. **Responsive layout:** collapse hierarchy into a drawer or stacked section on narrow screens; keep selected-symbol details usable.

## Constraints and implementation guidance

- Reuse current frontend stack and existing search, graph, tree, and detail data where possible; add no visualization dependency for this redesign.
- Inspect actual API fields before implementation. Show only relationship evidence the current index can substantiate.
- Preserve explicit direct/indirect or inferred distinctions if the data exposes them; do not imply a missing relationship proves no dependency.
- Keep the optional map secondary. List-first is the selected direction.
- Maintain keyboard access for search results, hierarchy items, relationship rows, and map controls.

## Acceptance criteria

- A user can search for a symbol and distinguish same-named candidates by path before selecting one.
- Selecting a symbol shows its qualified identity and available location without requiring a graph click.
- Callers and callees are readable as separate lists, with relationship type and file/line evidence where available.
- Selecting a relationship navigates to that symbol and updates the evidence.
- The project hierarchy supports browse and selection without requiring a D3 tree diagram.
- The local map is opt-in and centered on the selected symbol.
- Narrow screens do not leave a fixed, unusably wide empty panel.
- Empty states guide users toward search or hierarchy browsing.

## Reference patterns

- [Graphify README](https://github.com/Graphify-Labs/graphify) and [query guide](https://docs.graphify.com/guides/querying): scoped query/explain/path workflows and source-aware results; its graph canvas alone is not the selected UX direction.
- [Graphify trace guide](https://docs.graphify.com/open-source/features/trace): caller relationships can include file and line evidence.
- [Sourcetrail documentation](https://github.com/CoatiSoftware/Sourcetrail/blob/master/DOCUMENTATION.md): archived project; useful pattern of shared symbol selection across search, focused relationships, and code locations.
- [Sourcegraph Code Navigation](https://sourcegraph.com/docs/code-navigation): symbol navigation, references, and candidate results for ambiguous definitions.

## Builder decisions still open

- Which existing API supplies each relationship type and source location?
- Can source locations open an in-app snippet, or should they remain file/line references?
- Which existing Graph/Tree/Call flow controls remain useful inside the optional local map?
