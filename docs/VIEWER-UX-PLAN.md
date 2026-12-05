# Principle Viewer — UI/UX Improvement Plan

Status: complete. This doc records the evaluation and the planned changes.

---

## 1. Evaluation summary

The viewer is structurally sound but three correctness bugs and several
accessibility gaps make it read as "off". Colors don't mean what the user
expects, edges are nearly invisible, and the header crams too many controls.

### Correctness bugs (fix first)

1. **Node color ≠ semantic meaning.** Default `color-by=repo` assigns colors by
   alphabetical repo/kind index using `PALETTE`, so the most important nodes
   (symbols/functions) render pink while mint goes to `external`. The same
   symbol is mint in the Tree and detail badge but pink in the Graph. The
   `KIND_COLORS` semantic fallback only exists in the `color-by=type` branch,
   never the default path.
2. **Edges nearly invisible.** `#232d3a` @ 0.5 opacity on `#0b0f14` = 1.38:1.
   The graph reads as scattered dots, not a connected network.
3. **Legend shows raw jargon** (`symbol` / `file` / `package`), violating
   VIEWER-DESIGN.md rule #5.

### User-friendliness / IA

- Overcrowded header (7 controls); per-tab hint orphaned far right.
- Global search only affects the Graph tab, with no "0 matches" empty state.
- "show all" hides its state (600↔2000) and silently truncates.
- Call flow has two search boxes, weak empty state, and 14×2 nodes (too many).
- No loading states.

### Style

- Flat monochrome: bg / panel / panel-2 within ~4 luminance points.
- Text 16.4:1 on bg — harsher than the ~9:1 developer-tool norm.
- `#34d3a6` vs `#6ee7c7` (function vs variable) = 1.26:1 — indistinguishable.
- 14px base, 12–13px controls, 11px labels — cramped.
- Two `<h1>`s.

### Accessibility (WCAG AA target)

- `--text-3 #5d6b79` = 3.52:1 (bg) / 3.17:1 (panel) — below 4.5:1.
- No keyboard focus styles; legend items are spans (not tabbable).
- Icon-only buttons unlabeled; no `prefers-reduced-motion`; color-only meaning.

---

## 2. Plan (phased)

### Phase 1 — Correctness  ✅ done
- [x] Unify color semantics: default `color-by=type`; semantic buckets
      (functions / variables & fields / structs & classes / types & namespaces)
      + structural kinds (files / repositories / packages / build targets /
      external) with human labels. PALETTE only for multi-repo repo mode.
- [x] Add `field` symbol kind to the variable bucket (762 nodes in real DB).
- [x] Brighten graph edges to ~2:1 (`#3f4c5c` @ 0.8).
- [x] Human legend labels; legend as real buttons.
- [x] One `<h1>`; fix stale "blue = functions" comment.

### Phase 2 — Information architecture  ✅ done
- [x] Header = logo + tabs + hint. Moved search / color-by / show-all into a
      Graph-tab toolbar (`#gbar`).
- [x] Search empty state; show-all reflects state ("show more"/"show fewer");
      "N of M nodes" count in `#gstatus`.
- [x] Call flow: MAX_CF 8, left→right, guidance empty state.
- [x] Loading placeholders (overview, callflow).

### Phase 3 — Style  ✅ done
- [x] Surface separation without breaking the pitch palette (borders/elevation):
      elevation ramp (`--elev-1/2/3`) with top-light inset highlights, card
      surfaces `linear-gradient(panel-2→panel)`, floating legend + detail
      sidebar shadow, embedded-surface top highlight (`.tabs`, `pre.code`,
      `.mermaid`, `.ov-chip`).
- [x] Re-tune TYPE_COLORS (variable/field/enum_member → cyan `#56c7d8`).
- [x] Type scale: base 15px, controls 13.5px, more air.

### Phase 4 — Accessibility  ✅ done
- [x] `--text-3` → `#7c8a9b` (4.92:1 on panel, 5.46:1 on bg).
- [x] `:focus-visible` styles; tabs `role=tablist` + `aria-selected`;
      legend → `<button>`; `aria-label` on search/color-by.
- [x] `prefers-reduced-motion` (CSS + vis physics disabled).

---

## 3. Verification

- `python3 -m unittest discover -s tests` (includes `node --check`).
- ImageMagick histogram + targeted pixel assertions (edge-color presence,
  no pink-for-symbol regression, contrast recompute).
- Regenerate `docs/screenshots/` from `/tmp/opencode/real4.db`.
