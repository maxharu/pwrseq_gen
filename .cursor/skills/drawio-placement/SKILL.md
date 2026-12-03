---
name: drawio-placement
description: >-
  Documents pwrseq_gen Draw.io placement in drawio_cell_export.py (default
  generate_drawio) — per-block-spec blocks (output 先/internal 另起列下方),
  dimensional-vector slice-branch collapse (symbolic BASE[row][col] + range
  suffix on 2nd line), per-column cell_x / per-row cell_y alignment (internal
  末級閘對齊同欄 cell), dynamic label widths (no wrap), Cell 40pt snap,
  multi-group vertical stack, child↔merge channel, intra-group AND/OR/XOR trees,
  PSEQCELL O port, export net-name wire reserve. Shared geometry in
  drawio_geometry.py. Use when modifying cell block spacing, BLOCK_PAD, grid
  columns, alignment, label width, or gate placement.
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

One **block** per *block spec* (`_block_specs`), blocks arranged in a multi-column **grid**, in **declaration order**, not topo sort. 純量/非維度 rail → 一塊（`_BlockSpec(rail)`，`cond_trees=None`，走既有材質化路徑、byte 不變）。維度向量 head（`group_base` + `dim_params`，只處理 `bit_index==0`）→ `_vector_branch_specs` 收合成**每個 slice 分支一塊＋一塊 else**（`cond_trees={hi,lo}` 帶符號條件樹、`display` 帶符號名），非 head 的扁平元素不各自成塊。

**排序：output 先、internal 集中在下方。** `generate_drawio` 把 specs 分成 output（Power Cell）與 internal（gate-only）兩段，**output 先填格線**（宣告序、row-major），**internal 另起新的一列**開始填（`int_start = ceil(n_out/n_cols) * n_cols`），使 internal 成為所有 Power Cell 下方的獨立區塊。

**Gate-only block（internal 與 no-cell output）：** 由 `_is_gate_only(rail)`（`seq_type in ("internal","output") and not has_pseqcell`）判定，走 `_build_internal_block` 畫成「只有 Hi 閘 → 名稱標籤」的 block——**無 Power Cell、無 Lo 路徑**。`label_cond=True`（internal）網名用 `_STYLE_OUTPUT` + `_cond_html`（準位形 `_elem_display`、cond 紫色）；`label_cond=False`（**no-cell output**，`cell_enable=False` 的 output）則用 `_escape_xml`（純文字、output 樣式、非紫色），且因 `seq_type=="output"` 排在 output 段、col 寬以 `col_max_net` 計（gate-only）。消費端引用 internal（`use=level`）由 `_DrawioCond.level` 以**相同字串、相同 cond 紫色**畫出（`is_cond=True`），兩側靠文字對應（不跨 cell 走線）。尺寸走 `_estimate_internal_block_size`（無 cell/Lo），`&internal` 的 ALL 歸約沿用既有匯流排記法（`reduce_ref`）；當 `node.base` 對到 internal rail 時，`reduce_ref` 也設 `is_cond=True`，讓 `&internal[...]` 歸約標籤與 `xxx_hi/lo` 同為 cond 紫色（output level 歸約維持非 cond）。**走線箭頭用黑色**：gate-only block（internal 與 no-cell output）只有一條組合路徑、無 Hi/Lo 之分，`_wire_path_v2` 對 `_is_gate_only(rail)` 用 `STROKE_DEFAULT`（黑）而非 Hi 紅。

**Not drawn:** Force conditions (`use=force` terms skipped). **No Q／~Q** ports — only H_Deb, L_Deb, O inside each PSEQCELL group.

**Cross-block deps:** `use=hi` / `use=lo` appear as **purple cond labels** (`{internal_sig}_{hi|lo}`) inside the consumer block; they are **not** wired to other cells on the page.

**維度向量（收合，符號條件樹）：** 維度向量不再逐元素展開，而是**每個 slice 分支 + else 各畫一塊符號 block**。`_vector_branch_specs` 對每個分支用 `core.cond_ir.resolve_condition(branch_source, hl, name_to_rail)`（slice 用 `sg.cond`、else 用 head；與 Verilog `resolve_sliced_condition` 同一單一來源）取**符號條件樹**，存進 `_BlockSpec.cond_trees={hi,lo}`。`_parse_path_group_terms(..., cond_trees=None)`：`cond_trees` 給就直接吃該符號樹（不材質化），`None` 則照舊走 `tree_for_rail`（純量 byte 不變）。`cond_trees`／`display` 一路串進 `_effective_group_sizes`／`_path_horizontal_gate_width`／`_estimate_block_size`／`_build_cell_block`／`_build_internal_block`／`_wire_path_v2`。

- **輸出名（`display`）**：`_branch_display` 一律符號軸 `BASE[row]`／`BASE[row][col]` ＋ 範圍後綴 `(row: …; col: …)`，slice 與 else 同格式（由 `_axis_range_label`：slice 綁定軸 `only` 連續縮 `a..b`/單一/非連續列舉、其餘軸 `full` = `0..SIZE-1`；else 用 `except`，開頭連續段 `{0..k-1}` 折成 `k..SIZE-1`，否則 `0..SIZE-1 except {…}`）。範圍後綴**強制換到第二行**：`_display_lines(display)` 以 `  (` 為切點拆成 `[名稱, 後綴]`，渲染用 HTML `<br>` 接（ET 會把 `<br>` 跳脫成 `&lt;br&gt;`、draw.io 還原後在 `html=1` 下換行）、各行文字仍各自跳脫；`_out_label_w` 只量**較長那行**、標籤高 `LABEL_H × 行數`（有後綴→40px）。純量/internal 無後綴 → 單行、高 20px、byte 不變。
- **依賴（TakeRef 符號葉）**：`resolve_condition` 內的 `_take_ref` 把帶 take 的維度依賴保留成 `TakeRef`（不攤成 `DEP[0]`）；`_DrawioCond.take_ref` → `_take_symbol_label` 畫成符號索引：1D `base[row]`／absolute/offset `base[k]`/`base[row-1]`、ALL 歸約 `|base[SIZE-1:lo]`；2D `base[row][col]`、col-ALL `|base[row][M-1:lo]`、雙 ALL `|base[NR*NC-1:0]`。cond use=hi/lo → 紫（`base_hi[row]`，suffix 貼 base），internal → 紫，其餘 level → 黑。
- **自足、不跨塊匯出**：符號分支 block 以可讀符號標籤自足，`cond_trees` 非 None 時 `_wire_path_v2` 設 `has_export=False`、`_estimate_block_size` 不留匯出走線寬（per-element 匯出鍵對不上符號標籤）。
- **匯流排歸約**：承上，`use=level` 的 ALL 歸約現由 `_take_symbol_label` 以符號 size 畫（`|BASE[NR-1:0]`），取代舊材質化路徑的具體 `_ReduceRef`（`|BASE[3:0]`）。`_ReduceRef`／`reduce_ref` 仍保留給 `&internal[...]` 等既有歸約。

### Pipeline

```
config.rails → _block_specs (scalars 1:1; dim-vector head → per slice-branch + else)
  → split: out_specs first, int_specs after (internals start on a fresh row)
  → _exported_hilo_keys (who needs purple export label on Deb edge)
  → _estimate_block_size per spec (rail, cond_trees, display → w, h)
  → n_cols = options.grid_columns or ceil(sqrt(n)) clamped 2…6
  → col_widths[c] = max(w, aligned-cell width); row_heights[r] = max(h)
  → col_max_left[c] (all blocks), col_max_out[c]/col_max_net[c]; row_cell_dy[r] (max cell_y offset)
  → cell_x_col[c] = col_x[c]+BLOCK_PAD+col_max_left ; cell_y_row[r] = row_y[r]+row_cell_dy[r]
  → col_x[], row_y[] with _snap_grid(margin); +COL_GAP / +ROW_GAP between blocks
  → foreach spec: _build_cell_block/_build_internal_block(…, cell_x_col[c], cell_y_row[r])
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

- **`cell_x` 同欄對齊一條垂直線（Power Cell 與 internal 一致，以末級閘為基準）**：格線層算 `cell_x_col[c] = col_x[c] + BLOCK_PAD + col_max_left[c]`（`col_max_left` = 該欄**所有 block**〔含 internal〕的 `_cell_left_region` 最大值 = 標籤欄＋閘＋GATE_CELL_GAP＋匯出走線），傳給 `_build_cell_block`／`_build_internal_block` 覆寫 `cell_x`。Power Cell 的 cell 左緣、internal 的網名左緣 `net_x` 都＝`cell_x_col`，於是兩者的**最後一級閘右緣**同線（`cell_x_col − GATE_CELL_GAP`）。欄寬 bump 到容得下對齊版面：`BLOCK_PAD + col_max_left + max(CELL+GAP+col_max_out〔outputs〕, col_max_net〔internals〕) + BLOCK_PAD`。未給覆寫時退回舊的靠右對齊。`out_w = _out_label_w(display)`（量較長行、短名 100、長名對齊格線）避免折行。輸出名含範圍後綴 → 2 行（高 40px），置中於 O 埠（cell 群組中心），落在 80px cell 內不撐破 block
- **`cell_y` 同列對齊一條水平線**：格線層算 `cell_y_row[r] = row_y[r] + row_cell_dy[r]`（`row_cell_dy` = 該列各 block 的 `_cell_y_in_block(0, hi_count, hi_sizes)` 偏移最大值），傳給 `_build_cell_block`／`_build_internal_block` 覆寫 `cell_y`；同列 Hi group 堆疊數不同的 block 因此 cell 置於同一 Y（堆疊少的往下推齊）。internal 的網名 Y 中心 = `snap(cell_y) + CELL_H_DEB_Y + CELL_H_DEB_H/2`，與 Power Cell 的 Hi_Deb 錨點同線。未給覆寫時退回舊的依堆疊推導 `_cell_y_in_block(oy, hi_count, hi_group_sizes)`（group 0 Hi 錨點對齊 Hi_Deb、多 group 堆疊時上方留空 `_stacked_groups_extent`）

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
left labels  at child_gx − GAP − left_lane_w  (width = left_lane_w = max _term_label_w of left lane)
```

Minimum channel = **`GAP + LABEL_W + GAP` = 180pt** (when all names fit in 100pt).

**詞項（輸入/條件）標籤動態寬**：單項直連、單閘左欄、串接左/右 lane 的標籤框一律由 `_term_label_w(text)` 決定寬（短名 ≤100 維持 `LABEL_W`、長名 `_snap_grid_up(len×EXPORT_CHAR_PT)`），避免長名（如 `pch_p0v85a_en_lo`、`base_hi[row]`）在 `whiteSpace=wrap` 下折兩行。右 lane 的 `_merge_lane_label_w` 行為不變（短名基準 120＝`snap_up(100)`）。各處 `label_x` 以實際寬右對齊回推；閘座標不受影響（只往左加寬）。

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
w = BLOCK_PAD + left + CELL + GAP + _out_label_w(display) + BLOCK_PAD
left = _cell_left_region(rail, …) = label_col + (GAP + gate_w if gate_w>0 else 0) + GATE_CELL_GAP + wire_extra
label_col = _max_leftmost_label_w(rail, (hi[,lo]))   ← 最左標籤欄預留 = 各群組 _leftmost_label_w 的最大值（下限 LABEL_W）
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
| `LABEL_W` / `OUT_LABEL_W` | 100 | 輸入／輸出名標籤**預設**寬；輸入/條件實寬由 `_term_label_w(text)`、輸出名由 `_out_label_w(display)`（量較長行）依字長算（短名回傳 100、長名向上對齊格線）；區塊最左欄預留 `_max_leftmost_label_w` |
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
- [ ] `cell_x`/`cell_y` 對齊: 同欄 `cell_x_col = col_x + BLOCK_PAD + col_max_left`（`_cell_left_region`，含 internal）、同列 `cell_y_row = row_y + row_cell_dy`（`_cell_y_in_block`）；`_snap_grid`
- [ ] 區塊排序/分區: output 先、internal 另起新列（`_block_specs` split）
- [ ] Block width: `_cell_left_region`, `_path_horizontal_gate_width`, `_child_merge_channel`, `_export_wire_extra_for_name`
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
