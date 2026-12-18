---
name: schemdraw
description: >-
  pwrseq_gen Schemdraw timing export and GUI preview: extended edges from sim
  steps (not single-char node letters), dual lane labels, SVG/PNG/PDF render,
  Preview panel canvas navigation, and Export using Preview node/arrow settings.
  Use when modifying schemdraw_export.py, Schemdraw Preview/Export in gui.py,
  or debugging backward condition arrows on large diagrams.
---

# Schemdraw Timing Export (pwrseq_gen)

Schemdraw renders **WaveJSON-shaped** docs via `schemdraw.logic.TimingDiagram`.
Same simulation + lane building as the shared timing export helpers; **extended edge notation** and Schemdraw render path.

## Design

| Topic | Legacy node-letter export (removed) | Schemdraw export |
|-------|-------------------------------------|------------------|
| Condition arrows | Single-char `node` + `A-~>a` | Extended `[lane:step]-~>[lane:step]{#rrggbb}` (colored by source signal) |
| Large diagrams | Node pool exhausts (`z` collisions → wrong arrows) | No node letters; sim step indices |
| Output | `.json` for wavedrom.com | `.svg` / `.png` / `.pdf` |
| Signal names | Left only (Schemdraw default) | Left + right (`_TimingDiagramDualLabels`) |
| Vector element names | flat `oBASE_i` (safe) | `_display_name`: `oBASE[row][col]` (2D 反扁平) / `oBASE[i]` (1D)，保留 `i`/`o` 前綴 |

**Do not** build Schemdraw edges via node-letter remap. Always use
`build_schemdraw_extended_edges()` from `_collect_condition_edge_pending()`.

## Module map

| File | Role |
|------|------|
| `src/timing/schemdraw_export.py` | Doc generation, render, export API |
| `src/timing/timing_export.py` | Shared: `_build_export_lanes`, `_collect_condition_edge_pending`, `TimingExportOptions` |
| `src/timing/timing_sim.py` | `simulate()`, scenario, step indices for edges |
| `src/core/vector_lower.py` | `tree_for_rail()`: 維度 vector head slice/take_ref 降階成逐元素 CondTree（sim＋edge 單源） |
| `src/gui.py` | `PreviewPanel` (Schemdraw mode), `TimingNodeSelectDialog`, export menu |
| `tests/test_schemdraw_export.py` | Extended edges, dual labels, PDF/PNG render |

## Pipeline

```
PowerSeqConfig + TimingScenario
  → simulate()
  → _build_export_lanes(include_rails?)
  → _collect_condition_edge_pending(edge_kinds?)
      # core.vector_lower.tree_for_rail → _EdgeItems → _leaf_deps_for_edge
      # (dim-vector head slice/take_ref materialized to per-element CondTree
      #  before _EdgeItems; recurses through referenced Hi/Lo conds, per-term inv)
  → build_schemdraw_extended_edges()   # [dsi:dep_step]-~>[osi:out_step]
  → generate_schemdraw_doc()           # WaveJSON dict, no node fields
  → _TimingDiagramDualLabels.from_json()
  → render_schemdraw(path) | render_schemdraw_png_bytes()
```

## Extended edge format

```
[lane_index:period_index]-~>[lane_index:period_index]
```

- `lane_index`: index in exported `signal[]` (after `include_rails` filter)

**Lane 過濾（input 與所有 output，含 no-cell output）**：`_build_export_lanes` 對 `seq_type in ("input","output")` 的 rail 產生 lane——celled output 與 **no-cell output**（`cell_enable=False`、`has_pseqcell=False` 但仍是 `oXXX` 埠）都納入，值序列皆在 `result.output_values`。依賴箭頭 `_collect_condition_edge_pending` 的 gate 也放寬成 `seq_type != "output"` 才跳過，故 no-cell output 也畫 deps→output 箭頭。**`internal` 仍不出現在圖上**：`seq_type == "internal"` 既非 input 也非 output，自動 fall-through；Sim 每步仍組合求值 internal 供依賴使用，但 internal 本身無 lane、無波形、無箭頭。
- Dependency items are deduplicated by `(name, cond_kind)`: the same rail read as a level (`use=self`) and as its Hi/Lo condition are two dependencies and both keep an arrow; an identical read collapses to the first.
- Every output transition gets its arrows: each rising step pairs with the `hi` dependencies, each falling step with the `lo` ones. The source step is the dependency's latest matching-direction transition at or before that output step (`_dep_trigger_step(..., by=out_step)`); none found → no arrow. Force is not drawn.
- **Internal pass-through** (Schemdraw only, `through_internal=True`; WaveDrom/Draw.io/Verilog/C unaffected): an `internal` rail has no lane, so a dependency on it draws its arrow from the input/output that causes it. `SimResult.level_trace` stores each step's combinational level. When an internal flips at step `s` (last flip at or before the output step), `_causal_sources` walks its condition tree and treats every member that **transitions at `s`** as a source: input/output levels directly; internal members recurse; Hi/Lo condition references follow `_leaf_deps_for_edge`. Structural rule, no counterfactual re-evaluation: a redundant member that moves at the same step is also drawn (`N = (S&A)|(S&A&P)` draws both `A` and `P`). Source polarity is ignored. Arrow kind follows the output's direction (Hi for rise, Lo for fall); Hi/Lo filter applies; a hidden source (not selected in Nodes…) gets no arrow and nothing is re-routed.
- `period_index`: **simulation step** where the GPIO transition occurs (same as pending tuple from export)
- Curve style: `-~>` (Schemdraw C-curve); do not use `<->` (renders bidirectional straight line)
- **Vector elements merge per slice** (`_schemdraw_lanes`): inside one slice group (else included; a vector without slices is one else group), elements start in one class by `(group_base, slice, waveform)`; `_refined_merge_classes` then refines the classes until stable, comparing each arrow's partner by its **class** (not its rail name) plus the steps. Members of one final class become one lane; otherwise they stay separate. Because arrows are compared by class, a merged lane's arrows are not per-element: e.g. `IN[0..2]` each driving a different `OUT[1..3]` element merge into `iIN[0-2] → oOUT[1-3]` (accepted trade-off). Names: `oOUT[0-1]` (1-D index range), `oOUT[0-1][0-3]` (2-D, both ranges); a single element keeps `oOUT[2]`. 2-D groups whose members do not form a full rectangle are not merged. The merged lane takes the color of its first member (config order). After merging, arrows are deduplicated by `(src lane, src step, dst lane, dst step)`. Scalars are unchanged. Schemdraw only; WaveDrom / Draw.io / Verilog / C are unchanged.
- **Arrow color = source lane**: `_schemdraw_lanes` picks `_EDGE_PALETTE[i % 16]` where `i` is the lane's position in the visible lane list (`color_of_lane`), so hiding rows (`include_rails`) re-picks colors and leaves no palette gap. (Earlier design indexed `config.rails`; with 2-element and 16-element vectors that aliased to a few colors once row1 was hidden.) Always on; Hi/Lo are not distinguished; no legend. The color rides in the edge string as Schemdraw's native `{#rrggbb}` suffix, and `_SCHEMDRAW_EDGE_RE` must keep accepting `{…}` (otherwise `schemdraw_edges_forward_in_time` silently skips every edge).
- **Lane name color = its source color** (Schemdraw only): `generate_schemdraw_doc` writes each lane's `namecolor` from `source_colors` (the same map that colors its arrows), so every input/output lane gets a name color, including lanes without arrows. `_TimingDiagramDualLabels.from_json` colors the right-side names with it and recolors Schemdraw's left-side names (which it draws with a single `namecolor` at construction). Merged lanes use their first member's color, as their arrows do. Colors repeat after 16 visible lanes (accepted).

Regression: `schemdraw_edges_forward_in_time(doc)` must be `[]` (no backward-in-time edges).

**顯示名 vs 路由鍵**：`_build_export_lanes` 把 `lane["name"]` 設成**顯示名**（`_display_name`，向量元素為
`oBASE[row][col]`），但 `lanes_by_port` 的 key 用 `_port_name`（safe 名）。箭頭由 `name_to_idx` 以顯示名
對回**索引**，而路由查找（out/dep lane）走 safe port 名，兩者解耦；改顯示名不會動到箭頭索引。

## Render rules

| Extension | Backend | Notes |
|-----------|---------|-------|
| `.svg` | Schemdraw default (SVG) | No matplotlib required |
| `.png`, `.pdf` | `schemdraw.use("matplotlib")` | Requires `matplotlib` in `requirements.txt` |

**Always** use `Drawing(..., show=False)` when saving files from a CustomTkinter app.
Default `show=True` triggers `fig.show()` on context exit → `main thread is not in mainloop`.

Preview PNG: `render_schemdraw_png_bytes()` → background thread in GUI → `PreviewPanel.set_schemdraw_image()`.

## GUI: Preview (Schemdraw)

Language selector: **Schemdraw** in `PreviewPanel`.

| Control | Behavior |
|---------|----------|
| **Steps / hscale** | Simulation length and horizontal scale; saved in `timing_scenario`; shown only in Schemdraw mode |
| **Nodes…** | `_NodeSelectionDialog` (`preview_panel.py`) → `TimingExportOptions`. One line per signal, from `schemdraw_selection_rows` (`SelectionRow`: `label`, `members`, `row_members`): a scalar is `[] name`; a vector (1-D or 2-D) is `[] name [] row0 [] row1 …`. The name checkbox selects/clears every row; it is tri-state (partial when only some rows are checked) and a click on unchecked/partial checks all, on checked clears all. A row checkbox covers one first-dimension index (1-D: that element; 2-D: every column of that row); there are no per-column boxes. Row checkboxes sit in shared grid columns, so every `row0` aligns, every `row1` aligns, …; the list scrolls horizontally when wide (name column is not frozen). Slice groups no longer split a signal (they still drive lane merging); `include_rails` is the union of the checked rows' members, and a partly shown merged lane is named by the members actually shown (`oOUT[0]`). Name click toggles. A **pinned header** above the list (outside the scroll area, scrolls horizontally in sync, columns aligned with the list) reads `[] All [] row0 [] row1 …`: the All box controls every name box (scalars included), a `rowN` box controls row N of every vector that has it (scalars unaffected); each is tri-state computed only from matching/operable units, recomputed on search change, disabled when nothing matches; clicking the "All" text equals clicking its box. There is no Shift range selection in this dialog (Shift+click = plain click). Search is a substring match on the displayed element names (`BUS[1][0]` for 2-D, not the flat rail name) and the node type: a row is enabled when any of its elements matches, the name box when any row matches, and All, None and Shift range only touch matching rows. The count is in elements. **Apply** reports the selection to `_apply_node_options` and re-renders; the dialog stays open. **Cancel** / close discards changes since the last Apply. The dialog is non-modal (`show()`), so preview zoom/pan stays usable; a second click raises the open dialog. While it is open, node editing is paused (navigator, node editor, Edit menu, Validation list, preview `steps`/`hscale`) and the status bar shows a hint; Delete does not remove nodes. Opening another project or closing the main window closes the dialog (as Cancel). Selection and arrow kinds reset when another project is opened (`reset_node_selection`). |
| **Refresh** | Debounced render (600 ms); uses preview options |
| **Zoom −/+ / Fit** | Scale displayed PNG; Fit = fit viewport width |
| **Drag** | Canvas pan (`scan_mark` / `scan_dragto`) |
| **Wheel** | Vertical scroll |
| **Shift+Wheel** | Horizontal scroll |
| **Ctrl+Wheel** | Zoom |

Canvas: `tk.Canvas` + scrollbars (not `CTkScrollableFrame`). Background via `_resolve_canvas_bg()`.

Initial preview opts: all exportable rails, `TIMING_EDGE_BOTH`.

## GUI: Export

**Export → Schemdraw** (Ctrl+Shift+E or export menu):

- **No** Select Nodes dialog — uses `_schemdraw_preview_options(cfg)` (Preview settings)
- Save dialog: SVG / PNG / PDF
- Warn if Preview has zero selected lanes

## Node select dialog (Preview)

`TimingNodeSelectDialog` in `gui.py`.

- **Shift+Click**: Explorer-style range (anchor = last normal click, or index 0 if none); anchor unchanged on Shift
- **Normal click**: toggle + set anchor
- **Search filter**: forget all rows → repack visible in original order (avoid pack order bug)
- **CTkCheckBox clicks**: bind `cb._canvas` + `cb._text_label` only; **no** `command=` (prevents double-toggle / shift lag)

Multi-select pattern: see personal skill `explorer-checkbox-multiselect` for portable helper.

## Shared options (`TimingExportOptions`)

```python
TimingExportOptions(
    include_rails=frozenset({"VDD", "RESET", ...}),  # rail.name, not port
    edge_kinds=TIMING_EDGE_BOTH,  # or HI_ONLY / LO_ONLY
)
```

Simulation always uses **full** config; only diagram lanes and arrow kinds are filtered.

## Agent workflow

1. Changing waves/lanes/edges → edit `timing_export` shared helpers or `schemdraw_export.build_schemdraw_extended_edges`; run `tests/test_schemdraw_export.py`.
2. Changing render/labels → `_TimingDiagramDualLabels` in `schemdraw_export.py`.
3. Changing Preview UX → `PreviewPanel` + `PowerSeqGUI._start_schemdraw_preview` in `gui.py`.
4. Backward arrow bug on large design → verify extended edges (not node letters); run `test_generate_schemdraw_doc_edges_never_go_backward_in_time`.
5. WaveJSON wave/head/foot semantics → Schemdraw uses the same WaveJSON lane shape (without `node` fields).

## Validation checklist

- [ ] `doc["edge"]` entries match `^\[\d+:\d+\]-~>\[\d+:\d+\]$`
- [ ] No `node` keys on `signal[]` lanes in Schemdraw doc
- [ ] `schemdraw_edges_forward_in_time(doc) == []`
- [ ] PDF/PNG export uses `show=False`
- [ ] Export respects Preview `include_rails` + `edge_kinds`

## Additional resources

- Extended edges, API signatures: [reference.md](reference.md)
- Code snippets and GUI flows: [examples.md](examples.md)
