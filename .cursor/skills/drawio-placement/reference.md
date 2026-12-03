# Draw.io Placement Reference

## Cell-centric export (`drawio_cell_export.py`) — default

`generate_drawio()` lives here and is re-exported by `drawio/__init__.py`. Shared geometry from `drawio_geometry.py`; options from `drawio_export_options.py`.

### Key constants (cell export)

| Constant | Default | Role |
|----------|---------|------|
| `GRID` | 40 | Import from `drawio_geometry.py`; `_snap_grid` step |
| `BLOCK_PAD` | `GRID` | Block inset |
| `ROW_GAP` | 0 | Extra Y between block rows |
| `COL_GAP` | 0 | Extra X between block columns |
| `BLOCK_MIN_H` | 0 | Minimum block height floor |
| `LABEL_W` | 100 | 輸入/條件標籤**預設**寬；實寬 `_term_label_w`（短名 100、長名 snap_up 不折行） |
| `OUT_LABEL_W` | 100 | 輸出/網名**預設**寬；實寬 `_out_label_w`（量較長行；範圍後綴換第二行 → 高 40px） |
| `LABEL_STACK_STEP` | 20 | Extra Hi↑ / Lo↓ per stacked input label |
| `GROUP_STACK_GAP` | 0 | Extra gap between multi-group stacked bboxes |
| `GATE_CELL_GAP` | `GAP` (40) | Rightmost gate → Cell |
| `AND_TREE_THRESHOLD` | 8 | Single gate if n&lt;8; else 2-level child→merge |
| `EXPORT_CHAR_PT` | 8 | Export / merge-lane label width estimate |
| `EXPORT_WIRE_PAD` | 0 | Added to export wire segment |
| `EXPORT_WIRE_MIN` | 0 | Minimum `extra` before grid snap |

Export extra formula: `extra = _snap_grid_up(max(0, ⌈len×8+0 − 40⌉))`; reserved segment = `GATE_CELL_GAP + extra`.

Shared (import): `CELL_GROUP_H/W` 80, `CELL_H_DEB_Y` 10, `CELL_L_DEB_Y` 50, `CELL_O_X/Y` 60/30, `CELL_O_W/H` 20, `AND/OR_GATE_W/H` 80/40, `GAP` 40, `INPUT_LABEL_H` 20.

### Horizontal spacing

| Segment | Gap |
|---------|-----|
| Label right → gate left | `GAP` (40) |
| Gate right → Cell left (Deb path) | `GATE_CELL_GAP` (40) |
| Label right → Cell left (direct, no gate) | `GATE_CELL_GAP` (40) only |
| + export net name | `+ extra` (`_export_wire_extra_for_name`) |
| Branch merge right → OR left (multi-group) | `GAP` (40) |
| Child AND right → merge AND left (tree) | `_child_merge_channel(right_terms)` = `snap(GAP + merge_lane_w + GAP)` |
| Child OR right → merge OR left (OR tree) | `2×GAP` (80) fixed |

### Multi-group vertical stack

| Item | Formula |
|------|---------|
| `branch_attach` | `gate_right − OR_GATE_W − GAP` (all groups) |
| Group 0 `anchor_y` | `deb_anchor_y` |
| Hi group i+1 | `anchor = stack_edge − below`; `stack_edge = anchor − above` |
| Lo group i+1 | `anchor = stack_edge + above`; `stack_edge = anchor + below` |
| Extra block height | `_stacked_groups_extent(hl, group_sizes)` for groups 1..n−1 |

### AND tree merge lane

```
merge_lane_w = _snap_grid_up(max(LABEL_W, ⌈max|term|×8⌉))
channel      = _snap_grid_up(GAP + merge_lane_w + GAP)
child right  = merge_gx − channel
right_label_x = merge_gx − GAP − merge_lane_w
```

### Block width

```
w     = BLOCK_PAD + left + CELL + GAP + _out_label_w(display) + BLOCK_PAD   (output)
left   = _cell_left_region = label_col + (GAP+gate_w if gate_w>0) + GATE_CELL_GAP + wire_extra
label_col = _max_leftmost_label_w(rail, hi[,lo])   (下限 LABEL_W)
gate_w = max(_path_horizontal_gate_width(hi), _path_horizontal_gate_width(lo))
intra  = max _intra_group_gate_width per group
multi  = intra + GAP + OR columns width
```

### Intra-op gate styles (`drawio_geometry.py`)

| `intra_op` | Merge (normal) | Merge + `group_inv` |
|------------|----------------|---------------------|
| `and` | AND | NAND |
| `or` | OR | NOR |
| `xor` | XOR | XNOR |

Inter-group OR: `_or_gate_style` → OR or NOR (all single-input groups inverted).

### Function index

| Function | Purpose |
|----------|---------|
| `generate_drawio` | Grid layout (output 先/internal 另起列、同欄 cell_x_col＋同列 cell_y_row 對齊)、page size、emit |
| `_block_specs` | 宣告序 block spec：純量 1:1（`cond_trees=None`）、維度向量 head → 分支 spec |
| `_vector_branch_specs` | 維度向量 head → 每 slice 分支＋else 一個 `_BlockSpec`（`resolve_condition` 符號樹） |
| `_branch_display` / `_axis_range_label` | 收合輸出名 `BASE[row][col]` ＋範圍後綴（slice/else 同格式） |
| `_display_lines` | 以 `  (` 切點把範圍後綴拆成第二行（純量單行） |
| `_estimate_block_size` | Per-spec `(width, height)`；吃 `cond_trees`/`display` |
| `_cell_left_region` | Cell 左側佔寬（標籤欄＋閘＋GATE_CELL_GAP＋匯出），同欄對齊用 |
| `_estimate_internal_block_size` | internal gate-only 區塊 `(w,h)` |
| `_block_vertical_layout` | `(top_extent, bottom_extent, block_h)` + stacked groups |
| `_cell_y_in_block` | Cell top Y 偏移；`(oy, hi_count, hi_group_sizes)` |
| `_snap_grid` / `_snap_grid_up` | Round / ceil to `GRID` |
| `_add_pseqcell_group` | inner + H/L_Deb + **O**; returns port ids |
| `_build_cell_block` | Cell、labels、gates、wire、O→name；吃 `cell_x`/`cell_y` 覆寫 |
| `_build_internal_block` | gate-only：Hi 閘 → 黑箭頭 → 紫網名；吃 `cell_x`/`cell_y` 覆寫 |
| `_exported_hilo_keys` | `(rail, hi\|lo)` needing export Deb label |
| `_wire_path_v2` | Hi/Lo parse → 多 group 垂直堆疊 → OR? → Deb；internal 用黑 stroke |
| `_wire_and_branch` | One group; tree if n≥8 with dynamic merge lane |
| `_wire_or_fanin` | OR merge across groups; 2-level if n≥8 |
| `_parse_path_group_terms` | Groups → `list[_GroupPlan]`（吃 `cond_trees`：給則用符號樹、否則材質化） |
| `_group_branch_attach_right` | Shared branch column right edge |
| `_group_vertical_extents` | `(above, below)` from anchor for one group |
| `_stacked_groups_extent` | Extra vertical span for groups 1..n−1 |
| `_term_label_w` | 單一詞項標籤寬（短名 100、長名 snap_up） |
| `_leftmost_label_w` / `_max_leftmost_label_w` | 群組最左欄寬／區塊 hi+lo 最大左欄寬 |
| `_merge_lane_label_w` | Merge-side label column width (40pt grid) |
| `_child_merge_channel` | Child→merge horizontal gap (40pt grid) |
| `_out_label_w` | 輸出/網名標籤寬（量較長行） |
| `_intra_group_gate_width` | One group's horizontal gate span |
| `_path_horizontal_gate_width` | Full Hi/Lo path gate column width |
| `_group_left_x` | Leftmost label X estimate (optional `child_merge_channel`) |
| `_DrawioCond` / `_take_symbol_label` | `CondTree` leaf → `_Term`；`TakeRef` → 符號索引字串 |
| `_effective_stack_inputs` | Stack height for sizing |
| `_grid_columns` | `options.grid_columns` or sqrt heuristic |
| `_export_wire_extra_for_name` | Horizontal reserve for purple export label |
| `_gate_depth` / `_and_columns` / `_or_columns` | Column counts (OR tree sizing) |

### Grid merge

```python
# specs: out_specs first, int_specs on a fresh row (int_start = ceil(n_out/n_cols)*n_cols)
col_widths[col] = max(w, BLOCK_PAD + col_max_left + max(CELL+GAP+col_max_out, col_max_net) + BLOCK_PAD)
row_heights[row] = max(h per row)
row_y[r+1] = row_y[r] + row_heights[r] + ROW_GAP
col_x[c+1] = col_x[c] + col_widths[c] + COL_GAP
# alignment overrides:
cell_x_col[c] = col_x[c] + BLOCK_PAD + col_max_left[c]   # 同欄末級閘/cell 左緣對齊（含 internal）
cell_y_row[r] = row_y[r] + row_cell_dy[r]                # 同列 cell 水平對齊（dy = max _cell_y_in_block offset）
```

### Files

| Path | Role |
|------|------|
| `src/drawio/drawio_cell_export.py` | Cell-centric placement + emit |
| `src/drawio/drawio_geometry.py` | `GRID`, PSEQCELL/gate constants, intra-op styles |
| `src/drawio/__init__.py` | Public API: `generate_drawio`, `DrawioExportOptions` |
| `src/drawio/drawio_export_options.py` | `DrawioExportOptions` |
| `tests/test_drawio_cell.py` | Cell export tests |
| `tests/test_integration.py` | `test_cell_centric_drawio_from_demo` |

### Reference XML

| Path | Role |
|------|------|
| `src/reference/PSEQCELL.xml` | Cell geometry (inner / H_Deb / L_Deb / **O**) |
| `src/reference/AND1.xml` … `XNOR1.xml` | Logic gate Draw.io styles |
