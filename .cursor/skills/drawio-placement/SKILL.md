---
name: drawio-placement
description: >-
  Documents pwrseq_gen Draw.io placement in drawio_cell_export.py (default
  generate_drawio) — per-output blocks, Cell 40pt snap, multi-group vertical
  stack, child↔merge dynamic channel, label stack, intra-group AND/OR/XOR trees,
  PSEQCELL O port, export net-name wire reserve. Shared geometry in
  drawio_geometry.py. Use when modifying cell block spacing, BLOCK_PAD, grid
  columns, or gate placement.
---

# Draw.io Placement (pwrseq_gen)

Placement is **deterministic**; there is no separate auto-layout engine.

| Entry | Source |
|-------|--------|
| `generate_drawio()` | `src/drawio/drawio_cell_export.py` |
| Options | `src/drawio/drawio_export_options.py` (`grid_columns`, `margin`) |
| Shared geometry | `src/drawio/drawio_geometry.py` (`GRID`, PSEQCELL, gate styles, intra-op) |

Callers use the package API: `from drawio import generate_drawio, DrawioExportOptions`.
The module paths above are implementation detail — `tests/test_package_api.py` enforces this.

**Wire rules:** all edges are Draw.io **orthogonal auto** — no frozen waypoints. See [drawio-routing](../drawio-routing/SKILL.md).

Function map & constants: [reference.md](reference.md).

---

## Cell-centric export (only layout) ★

One **block** per output rail; blocks arranged in a multi-column **grid**. Block order = **declaration order** in config (`_declaration_order_blocks` = output + internal rails), not topo sort.

**Internal（組合 wire）gate-only block：** `seq_type == "internal"` 的 rail 由 `_build_internal_block` 畫成「只有 Hi 閘 → 準位形網名標籤」的 block——**無 Power Cell、無 Lo 路徑**。網名用 `_STYLE_OUTPUT` + `_cond_html`（準位形 `_elem_display`、cond 紫色）；消費端引用 internal（`use=level`）由 `_DrawioCond.level` 以**相同字串、相同 cond 紫色**畫出（`is_cond=True`），兩側靠文字對應（不跨 cell 走線）。尺寸走 `_estimate_internal_block_size`（無 cell/Lo），`&internal` 的 ALL 歸約沿用既有匯流排記法（`reduce_ref`）；當 `node.base` 對到 internal rail 時，`reduce_ref` 也設 `is_cond=True`，讓 `&internal[...]` 歸約標籤與 `xxx_hi/lo` 同為 cond 紫色（output level 歸約維持非 cond）。既有 golden（無 internal）byte 不變。

**Not drawn:** Force conditions (`use=force` terms skipped). **No Q／~Q** ports — only H_Deb, L_Deb, O inside each PSEQCELL group.

**Cross-block deps:** `use=hi` / `use=lo` appear as **purple cond labels** (`{internal_sig}_{hi|lo}`) inside the consumer block; they are **not** wired to other cells on the page.

**維度向量（階段F 材質化）：** `_parse_path_group_terms`／`_exported_hilo_keys` 走 `core.vector_lower.tree_for_rail`（非 `resolve_condition`），每個扁平元素 `BASE[i]` 各自材質化（slice 命中分支、take 攤成具體 Level/Cond），**一律逐元素**各畫一個 block。垂直尺寸用 `_effective_group_sizes`（向量元素取材質化群組項數、其餘沿用原始群組 → 既有 golden byte 不變）。標籤反扁平：box 標題 `_elem_display`、cond/匯出紫標 `_cond_signal_display`（1D `base[i]`／2D `base[row][col]`，共用 `elem_label`；`internal_sig` 續當匯出比對基準、寬度算用顯示字串）。材質化後的巢狀 group 由 `_drawio_normalize` 壓成 2 層。**匯流排歸約記法**：`_drawio_take_handler`（經 `vector_lower` 的 `take_handler`）把 `use=level` 的 ALL take 收成單一 `_ReduceRef`，`_DrawioCond.reduce_ref` 畫成 `|BASE[N-1:lo]`／`&BASE[row][M-1:lo]`（取代攤開的 N 葉＋閘）；`use=hi/lo` 的歸約仍攤開，與其他依賴混用時的 3 層巢狀由 `_DrawioCond` 以 `NotImplementedError` 擋下。

### Pipeline

```
config.rails (outputs)
  → _exported_hilo_keys (who needs purple export label on Deb edge)
  → _estimate_block_size per rail (w, h)
  → n_cols = options.grid_columns or ceil(sqrt(n)) clamped 2…6
  → col_widths[c] = max(w); row_heights[r] = max(h)
  → col_x[], row_y[] with _snap_grid(margin); +COL_GAP / +ROW_GAP between blocks
  → foreach output: _build_cell_block(ox, oy, col_widths[col], row_heights[row])
```

Left→right inside block: **input/cond labels → AND/OR/XOR (local) → PSEQCELL (H/L_Deb + O) → output name**.

### PSEQCELL (`src/reference/PSEQCELL.xml`)

Loaded at import via `_load_pseqcell_layout()` in `drawio_geometry.py`.

| Part | Geometry | Notes |
|------|----------|--------|
| inner | 80×80 | Group bbox |
| H_Deb / L_Deb | y=10 / y=50 | Debounce labels (`_deb_port_label`) |
| **O** | x=60, y=30, 20×20 | **Output port**; `points=[[1,0.5]]` right exit |

Emit: **inner + H_Deb + L_Deb + O** only.

### Block geometry

| Piece | Role |
|-------|------|
| `BLOCK_PAD` | Top/bottom/left/right inset inside block bbox (`= GRID` import; override here without changing global `GRID`) |
| `CELL_GROUP_W/H` | 80×80 PSEQCELL group |
| `top_extent` / `bottom_extent` | Hi labels stack **up**, Lo labels stack **down** from Deb anchors (`LABEL_STACK_STEP` per extra label) |
| `block_h` | `max(BLOCK_MIN_H, BLOCK_PAD×2 + top_extent + CELL_GROUP_H + bottom_extent)` |

**Cell position inside block:**

- `cell_x = snap(ox + bw − BLOCK_PAD − out_w − GAP − CELL_GROUP_W)` — right-aligned；`out_w = _out_label_w(_elem_display(...))`（放得進 `OUT_LABEL_W` 的短名回傳 100、長名向上對齊格線），避免長名（如 2D `base[row][col]`）在 `whiteSpace=wrap` 下折行。`bw` 與 `out_w` 同步放大 → `cell_x` 不受影響（block 只向右加寬、左側版面不動）
- `cell_y = snap(_cell_y_in_block(oy, hi_count, hi_group_sizes))` — group 0 Hi anchor aligns with Hi_Deb; extra top space when multi-group stacked (`_stacked_groups_extent`)

**Cell top-left** must land on **40pt grid** (`_snap_grid`, step `GRID`).

### Multi-group placement (≥2 groups on same Hi/Lo path) ★

Groups **share the same gate column X** and **stack vertically** (not chained leftward).

| Rule | Definition |
|------|------------|
| OR position | Right edge at `gate_right` (= Cell left − `GATE_CELL_GAP` [− export extra]) |
| Branch column | All groups: merge / single-gate **right edge** at `branch_attach = gate_right − OR_GATE_W − GAP` |
| OR ↔ branch gap | **`GAP` (40pt)** between branch merge right and OR left |
| Group 0 anchor | `deb_anchor_y` (H_Deb / L_Deb center) |
| Group i+1 anchor | Hi: stack **up** from group i top (`stack_edge − below`); Lo: stack **down** from group i bottom (`stack_edge + above`) |
| Group bbox touch | Adjacent group bboxes touch (`GROUP_STACK_GAP = 0`) |

```
[labels] [child?] [merge-lane labels] [merge AND] ←40pt→ [OR] ←40pt→ [Cell Deb]
           ↑____________ same X column for every group ____________↑
           group 2 (smaller Y)
           group 1
           group 0 (Deb anchor Y)
```

Functions: `_group_branch_attach_right`, `_group_vertical_extents`, `_stacked_groups_extent`, `_parse_path_group_terms`.

### Intra-group AND tree — child ↔ merge channel (n ≥ 8)

Between **child** (left) and **merge** (right) gate:

```
merge_lane_w = snap_up_40pt(max(LABEL_W, len(longest_right_term)×EXPORT_CHAR_PT))
channel      = snap_up_40pt(GAP + merge_lane_w + GAP)   ← child right → merge left
child right  = merge_gx − channel
right labels at merge_gx − GAP − merge_lane_w (width = merge_lane_w)
left labels  at child_gx − GAP − LABEL_W
```

Minimum channel = **`GAP + LABEL_W + GAP` = 180pt** (when all names fit in 100pt).

Inter-group **OR tree** (≥8 branches) still uses fixed **`2×GAP`** between child OR and merge OR (no label lane).

Block width uses `_path_horizontal_gate_width` (not per-group column sum):

```
intra_w = max over groups of _intra_group_gate_width(terms)
        = AND_W + channel + AND_W   (tree)  or  AND_W  (single gate)
gate_w  = intra_w + GAP + OR_W     (multi-group)
        = intra_w                    (single group)
```

Functions: `_merge_lane_label_w`, `_child_merge_channel`, `_intra_group_gate_width`, `_path_horizontal_gate_width`.

### Cell–Cell spacing

```
next row_y = prev row_y + row_heights[r] + ROW_GAP
next col_x = prev col_x + col_widths[c] + COL_GAP
```

**Visual vertical gap** between two Cells (same column, similar `hi_count`):

```
≈ row_heights − CELL_GROUP_H(80) + ROW_GAP
  = block_h − 80 + ROW_GAP
```

With `ROW_GAP=COL_GAP=BLOCK_MIN_H=0`, floor is still:

| Case | `block_h` | Cell–Cell gap |
|------|-----------|---------------|
| No Hi/Lo labels | `BLOCK_PAD×2 + 80` = **160** | **80** |
| 1 Hi + 1 Lo | ~200 | ~120 |
| 2 Hi + 2 Lo | ~240 | ~160 |

**Horizontal Cell gap** (same row): `col_width + COL_GAP − CELL_GROUP_W` — dominated by **column width** (gates + `wire_extra` + labels).

**Row/column max:** tallest block in a row sets `row_heights` for **all** cells in that row; widest block in a column sets `col_widths`.

### Horizontal gaps (label / gate → Cell Deb)

| Path | Right edge → Cell left |
|------|------------------------|
| Label → gate input | `GAP` (40pt) between label right and gate left |
| Gate output → Cell Deb | `GATE_CELL_GAP` (40pt) |
| **Label direct → Deb** (single input, no gate) | **`GATE_CELL_GAP` only** (40pt) |
| Above + **export net name** | `GATE_CELL_GAP + extra` (extra on 40pt grid) |

Block width (`_estimate_block_size`):

```
w = BLOCK_PAD + LABEL_W + (GAP + gate_w if gate_w>0 else 0) + GATE_CELL_GAP + wire_extra + CELL + GAP + _out_label_w(display) + BLOCK_PAD
gate_w = max(_path_horizontal_gate_width(hi), _path_horizontal_gate_width(lo))
```

Block height adds `_stacked_groups_extent(hi|lo, group_sizes)` for groups 1..n−1 above/below group 0.

### Export net name (purple cond on Hi/Lo → Deb edge)

When another output references this rail with `use=hi` / `use=lo`, the last edge into Deb gets a purple HTML label `{internal_sig}_{hl}`.

```
text_w = len(name)×EXPORT_CHAR_PT + EXPORT_WIRE_PAD
raw    = max(EXPORT_WIRE_MIN, ⌈text_w − GATE_CELL_GAP⌉)
extra  = _snap_grid_up(raw)
```

`gate_right -= extra` before placing gates/labels (`_wire_path_v2`). Hi/Lo both exported → `max(extra)` for block width.

Functions: `_exported_hilo_keys`, `_export_wire_extra_for_name`, `_max_export_wire_extra`, `_snap_grid_up`.

### Intra-group gates (AND / OR / XOR)

Per group (`depends_on_*_intra_op` from Excel / JSON):

| Op | Normal | `group_inv` (multi-input group) | `group_inv` (single-input group) |
|----|--------|----------------------------------|----------------------------------|
| AND | AND | NAND | `~` on the label (no gate) |
| OR | OR | NOR | `~` on the label (no gate) |
| XOR | XOR | XNOR | `~` on the label (no gate) |

Styles from `AND1.xml` / `NAND1.xml` / `OR1.xml` / `NOR1.xml` / `XOR1.xml` / `XNOR1.xml` via `drawio_geometry._intra_*_gate_style`, which take `(op, inv)` straight from the `CondTree` `Group` node — **never** a group index, because `_DrawioCond.any_group` drops undrawable groups and the index no longer maps back to the model.

A single-input group has no merge gate to hang the bubble on, and `src/reference/` has no NOT shape. Since `¬(op(A)) == ¬A` for and/or/xor, the inversion is pushed down to the item's label (`_DrawioCond.group`); `¬¬A` folds back to `A`.

**Between groups** (same Hi or Lo path): OR merge (`_wire_or_fanin`), **always plain OR**. `AnyGroup` has no `inv` field, so nothing can negate the root.

### AND/OR trees (n ≥ 8)

**Intra-group AND** (`_wire_and_branch`): child (left) → merge (right). Left labels → child; **right labels → merge** in a **dynamic-width lane** between gates (`_merge_lane_label_w` / `_child_merge_channel`). Merge input 0 reserved for child output (label stack index `ii+1` on merge side).

**Inter-group OR** (`_wire_or_fanin`): child OR → merge OR/NOR at **`deb_anchor_y`** (group 0 level only); fixed `2×GAP` between OR gates.

Stack height uses `_effective_stack_inputs` (not raw input count) for block sizing.

### Tunable constants (`drawio_cell_export.py`)

| Constant | Default | Adjust for |
|----------|---------|------------|
| `BLOCK_PAD` | `GRID` (40) | Block inset |
| `ROW_GAP` | 0 | Extra space between block rows |
| `COL_GAP` | 0 | Extra space between block columns |
| `BLOCK_MIN_H` | 0 | Minimum block height floor |
| `LABEL_STACK_STEP` | 20 | Vertical spacing per extra input label |
| `GROUP_STACK_GAP` | 0 | Extra gap between stacked multi-group bboxes (0 = touch) |
| `LABEL_W` / `OUT_LABEL_W` | 100 | 輸入／輸出名標籤**預設**寬；輸出名實寬由 `_out_label_w(display)` 依字長算（短名回傳 100、長名向上對齊格線） |
| `GATE_CELL_GAP` | `GAP` (40) | Gate column → Cell |
| `EXPORT_CHAR_PT` / `EXPORT_WIRE_PAD` / `EXPORT_WIRE_MIN` | 8 / 0 / 0 | Purple export-name wire reserve |
| `AND_TREE_THRESHOLD` | 8 | ≥8 inputs/branches → 2-level cascade |

**`GRID`** is in `src/drawio/drawio_geometry.py` (`GRID = 40`). Change `BLOCK_PAD` locally unless the whole project grid should change.

All spacing constants live at the top of `drawio_cell_export.py` — not in `DrawioExportOptions`.

### Options (`DrawioExportOptions`)

| Field | Default | Effect |
|-------|---------|--------|
| `grid_columns` | `None` → `ceil(sqrt(n))` clamped 2…6 | Column count |
| `margin` | 40 | Page origin; snapped |

---

## Modification checklist

- [ ] Spacing: `BLOCK_PAD`, `ROW_GAP`, `COL_GAP`, `LABEL_STACK_STEP`, `BLOCK_MIN_H`
- [ ] `block_h` / `row_heights`: `_block_vertical_layout` (+ `_stacked_groups_extent`) + per-row `max`
- [ ] `cell_x`/`cell_y`: `_cell_y_in_block(oy, hi_count, hi_group_sizes)`, `_snap_grid`
- [ ] Block width: `_path_horizontal_gate_width`, `_child_merge_channel`, `_export_wire_extra_for_name`
- [ ] Multi-group: `_group_branch_attach_right`, vertical stack in `_wire_path_v2`
- [ ] PSEQCELL: `_load_pseqcell_layout` / `CELL_O_*`; output edge from O right
- [ ] Intra-op / group_inv: `_intra_child_gate_style(op)` / `_intra_merge_gate_style(op, inv)` in `drawio_geometry.py`, fed by `_GroupPlan`
- [ ] Run `pytest tests/test_drawio_cell.py tests/test_drawio_gate_topology.py tests/test_integration.py -q`

## Common mistakes

| Mistake | Correct approach |
|---------|------------------|
| Expecting Sugiyama / layer-column layout | Only cell-centric grid in `drawio_cell_export.py` |
| Multi-group groups chained leftward | Groups share `branch_attach` X; stack on Y via `_group_vertical_extents` |
| AND tree child↔merge fixed `2×GAP` only | Use `_child_merge_channel(right_terms)` — widens for long merge-side names |
| Direct label→Deb uses 80pt (GAP+GATE_CELL_GAP) | Single-term branch: `label_right = attach_right` (40pt only) |
| Wiring Q/~Q feedback between blocks | Not supported; use cond label `{sig}_{hi\|lo}` |
| Looking up `intra_op` / `group_inv` by group index in the layout layer | Read them off `_GroupPlan`; `any_group` drops groups so indices shift |
| Negating the root OR for `group_inv` | Root is always OR; `group_inv` belongs to its own group |
| Export `extra` not on 40pt grid | `_snap_grid_up` on `_export_wire_extra_for_name` result |

## Verification

```bash
python -m pytest tests/test_drawio_cell.py tests/test_integration.py::TestIntegration::test_cell_centric_drawio_from_demo -q
```

Export sample: GUI or `run.bat` → inspect `output/*.xml` in Draw.io.

## See also

- [reference.md](reference.md) — constants, function index
- `.cursor/skills/drawio-routing/` — orthogonal edge rules within a block
