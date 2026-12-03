---
name: drawio vector collapse
overview: 把 draw.io 維度向量從「逐扁平元素各一個 block」改成「每個 slice 分支一個符號化 block」：維度軸一律用 [row]/[row][col]＋範圍後綴、依賴符號化（base_hi[row]），只動 draw.io，當維度向量新預設並重生 golden。
todos:
  - id: copy-plan
    content: （執行起步）依 plans-in-project 規則，把家目錄的 *.plan.md 複製到 <workspace>/.cursor/plans/
    status: completed
  - id: sym-index-helper
    content: 符號索引 helper：以 take_expr（gv_row=row/gv_col=col）為底，加 draw.io cond 後綴規則（base_hi[row]、level 無後綴、&base[…]）；先紅測試各 take 形
    status: completed
  - id: drawiocond-takeref
    content: _DrawioCond.take_ref 改為符號渲染（不再 NotImplementedError）；cond 用途紫色、level 黑色；紅測試一棵含 TakeRef 的樹
    status: completed
  - id: branch-blocks
    content: block 列舉改成每個 slice 分支一個 spec（重用 resolve_sliced_condition）：所有維度軸符號 [row]/[row][col]＋範圍後綴（slice 與 else 同格式）；純量不變；紅測試 block 數與 display 名
    status: completed
  - id: build-estimate
    content: _build_cell_block/_build_internal_block/_estimate_block_size 吃分支符號 plans；輸出 XML 含符號標籤、無逐元素 [0]/[1]
    status: completed
  - id: range-suffix
    content: 範圍後綴格式：連續 a..b、非連續列舉 i,j、2D 雙軸以 ; 分隔、symbolic size(NUM_CPU-1)；slice 與 else 共用；紅測試各情形
    status: completed
  - id: golden-docs-ci
    content: 重生 demo_vector_dim.drawio.xml（demo.drawio.xml 應 byte 不變）；ci.bat 全綠；同步 drawio skills 與 README 向量段
    status: completed
isProject: false
---

# Draw.io 維度向量收合渲染

## 目標

維度向量（`group_base` + `dim_params`）在 draw.io 從「逐扁平元素 `BASE[0]`、`BASE[1]`… 各一個 block」改成「**每個 slice 分支一個符號化 block**」。純量與非維度節點完全不變。

## 決策摘要（grilling 定案）

- 收合單位：每個 slice 分支一個 block —— 無 slice → 1 個；N 個 slice group → N+1 個（各 group ＋ else）。
- 符號軸統一：所有維度軸（含被 slice 的軸）一律用符號 `row` / `col`（block 名 `BASE[row]` / `BASE[row][col]`），差異只放進範圍後綴。
- 範圍後綴：只標在 block（output）名，列出每根維度軸涵蓋的索引；2D 以 `;` 分隔，如 `BASE[row][col]  (row: 1,2; col: 0..NC-1)`。連續段縮成 `a..b`（如 `(row: 1..3)`），非連續則列舉（如 `(row: 0,3)`）。
- slice group 與 else 一致：固定軸也走符號＋範圍後綴，只是範圍內容不同——slice 列出該組索引（`rows=[1,2]`→`(row: 1,2)`、單索引 `rows=[0]`→`(row: 0)`），else 列出剩餘索引。**不再**用 `BASE[1,2]` 那種列舉進中括號的寫法。
- 依賴符號化（選 A）：`TakeRef` 依索引算式渲染，cond 後綴移到 base、索引在後 —— `vccvnn_en_hi[row]`（use=hi/lo）、`VCCVNN_PG[row]`（level 無後綴）、偏移 `base_hi[row-1]`、ALL 歸約沿用 `&base[…]`。接受首/尾邊界退化（越界→0）不再畫出。
- 範圍：只標 block 名，依賴不重複標範圍。
- 推出：維度向量**新預設**，重生 golden。只動 **draw.io**（schemdraw/Verilog/Sim/C/Excel 不動）。

## 整合點（都在 [src/drawio/drawio_cell_export.py](src/drawio/drawio_cell_export.py)，條件來源重用 core）

- 條件符號來源：`core.cond_ir.resolve_sliced_condition(head, kind)` 回 `[(pred, tree), …, (None, else_tree)]`，樹內保留 `TakeRef`（符號）。這正是 Verilog 走的路徑，draw.io 改為重用它（取代現在對每個扁平元素呼叫 `core.vector_lower.tree_for_rail` 材質化）。
- 索引字串渲染：重用 [src/core/take_expr.py](src/core/take_expr.py) 的 `take_expr(...)`，把 `gv_row="row"`、`gv_col="col"` 代入 → `bus[row]`、`bus[row-1]`、`&bus[…]`。cond 後綴（`_hi`/`_lo`）由 draw.io 端加在 base 後、索引前，組出 `base_hi[row]`。
- `_DrawioCond.take_ref`（現在直接 `NotImplementedError`）：改成用上面規則回 `_Term`（cond 用途 → 紫色 `is_cond=True`、索引形）。
- Block 列舉：`_declaration_order_blocks` 現回全部扁平 rail。改成產出「block spec」清單——純量 rail 原樣；維度向量 head 展開成每個分支一個 spec（帶 display 名、範圍後綴、各 kind 的符號條件樹）。
- 尺寸與繪製：`_estimate_block_size` / `_build_cell_block` / `_build_internal_block` 目前對向量走 `_parse_path_group_terms`（逐元素材質化）。改成吃分支的符號 `_GroupPlan`。`_elem_display` / `_cond_signal_display` 增加符號（`row`/`col`）形。

## 分階段（TDD，每階段先紅測試）

1. **符號索引 helper**：以 `take_expr` 為底，加 draw.io 端的 cond 後綴規則（`base_hi[row]`、level 無後綴、`&base[…]`）。單元測試各 take 形（SAME/specific `gv_row-1`/absolute `0`/ALL）。
2. **`_DrawioCond.take_ref` 符號化**：不再 raise；cond 用途紫色、level 黑色。測試一棵含 `TakeRef` 的樹渲染成預期 `_Term`。
3. **分支 block 列舉**：維度 head → 每分支一個 block spec，所有維度軸皆符號 `[row]`/`[row][col]`＋範圍後綴（slice 與 else 同格式、差在範圍內容）。測試 block 數＝分支數、display 名與範圍後綴正確（含 2D 單軸 slice `BASE[row][col]  (row: 0; col: 0..NC-1)`）。
4. **繪製/尺寸**：`_build_*` / `_estimate_block_size` 吃符號 plans，畫出 block。測試輸出 XML 含符號標籤、無逐元素 `[0]/[1]`。
5. **範圍後綴格式**：連續 `a..b`、非連續列舉 `i,j`、2D 以 `;` 分隔雙軸、symbolic size（`NUM_CPU-1`）；slice 與 else 共用同一格式器。測試各情形字串。
6. **黃金與收尾**：以 `PWRSEQ_UPDATE_GOLDEN=1` 重生 `tests/golden/demo_vector_dim.drawio.xml`（純量 `demo.drawio.xml` 應 byte 不變）；`ci.bat` 全綠；同步 `drawio-placement`/`drawio-routing` skills 與 README 的向量段。

## 風險 / 注意

- 這是「draw.io 向量渲染換引擎」：材質化路徑（`tree_for_rail` 向量分支、`_parse_path_group_terms` 向量分支、`_effective_group_sizes` 向量分支）對向量不再使用；純量路徑保持原樣以維持 `demo.drawio.xml` byte 不變。
- 邊界退化（偏移 take 在首/尾越界→0）刻意不畫，屬已確認的簡化。
- 範圍後綴：連續 → `a..b`；非連續（slice 挖掉中間索引等）→ 列舉 `i,j`。symbolic size（如 `NUM_CPU`）時連續段用 `1..NUM_CPU-1`，無法化簡者才逐一列舉。slice 與 else 共用同一格式器。
- 僅 `group_base`+`dim_params` 的維度向量收合；無 dim_params 的列舉 bit 向量（若有）維持逐元素。