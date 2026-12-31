# pwrseq_gen 技術債與改善計畫

本檔記錄已盤點出的架構問題與處理順序。設計層級的功能提案另見 `doc/FUTURE.md`。

排序原則：**先建立安全網，再動結構，GUI 放最後**。GUI 是最大也最沒有自動化保護的區塊，
而前面幾步（條件 IR、pulse 解析收斂）正好會把它需要的純函式準備好。

條件 IR 那一輪的項目已全部完成（見「已完成（安全網）」）。下方「待辦」是之後再次架構審視
盤點出來的新一輪。

---

## 核心問題（大部分已解決）：同一套條件語意曾有五份獨立實作

保留這一段是為了說明 `core/cond_ir.py` 為什麼存在。拿掉之後，下一個讀的人會看到一層
沒人解釋得清楚的 IR，然後很合理地想把它拆掉。

`PowerRail` 的 `depends_on_{hi,lo,force}_groups` 加上 `inv` / `use` / `group_inv` / `intra_op`
是整個專案的核心資料結構。曾經有五個模組各自從頭走訪它一遍：

| 模組 | 把群組翻譯成 | 已接 IR |
|---|---|---|
| `codegen/verilog_generator.py` | Verilog 運算式 | ✅ `_VerilogCond` |
| `codegen/c_generator.py` | C 運算式 | ✅ `_CCond` |
| `timing/timing_sim.py` | 0/1 邏輯值 | ✅ `_SimCond` |
| `drawio/drawio_cell_export.py` | AND/OR 閘圖 | ✅ `_DrawioCond` / `_CondSignalKeys`（葉節點 + 閘拓樸） |
| `timing/timing_export.py` | 時序箭頭的葉節點 | ✅ `_EdgeItems` |

一致性原本靠文件維持（`.cursor/rules/timing-sim-behavior.mdc` 開頭就寫著「修改 `timing_sim.py`
時必須與 `c_generator.py` / `verilog_generator.py` 對齊」）。**用文件維持五份實作的一致性，
是架構在求救**：每新增一個語意，就要記得同步五個地方，漏一個就產生「只有某種匯出格式錯」的 bug。
已修掉的兩個 Draw.io bug 都是這一類。

**已解決**：`core/cond_ir.py` 是唯一實作，五個下游各自只寫一個 `CondVisitor` 渲染它。

Draw.io 的閘拓樸是最後補上的（待辦第 2 項）。在那之前，`drawio_geometry` 的閘形狀函式
簽名都是 `(r: PowerRail, hl: str, gi: int)`，直接從原始模型讀 `intra_op` 與 `group_inv`，
完全沒碰 `CondTree`——同一支匯出器的葉節點走 IR、閘走原始欄位，同一份資料解讀兩次。
現在改由 `_GroupPlan` 把 `op` / `inv` 跟著樹一起帶下去。

（`drawio_cell_export` 另外還有幾處直接讀 `get_hi_groups()`，但那是 `len(g)` 算區塊高度、
`_max_group_inputs` 算寬度，純版面計算，不算重複實作。）

---

## 已完成（安全網）

這些是後面所有項目的前提，不要退回。

- **黃金輸出測試** `tests/test_golden_exports.py` — 鎖住五個後端的完整輸出，基準檔在 `tests/golden/`。
  Draw.io 的隨機 diagram id 以 `random.seed()` 釘住；`.xlsm` 因 zip 內嵌時間戳改比對 import round-trip。
  要更新基準檔：`PWRSEQ_UPDATE_GOLDEN=1 pytest tests/test_golden_exports.py`。
- **交叉一致性測試** `tests/test_condition_consistency.py` — 把條件語意寫成一份 oracle，
  四個後端各自對照。已知分歧用**集合相等**而非 `xfail` 鎖住：新漂移會紅，**把已知分歧修好了也會紅**，
  逼你回來刪掉那筆記錄。
- **Draw.io `use` 誤判修正** — `_resolve_term` 原本只看 `use`、沒確認依賴是不是 output，
  替 input 畫出 RTL 裡不存在的 `xxx_hi`/`xxx_lo`。現由 `_dep_has_cond_signal` 統一判斷。
- **打包缺檔修正** — `core/paths.py` 補上 `sys._MEIPASS` 分支，`build.py` 指名打包 Excel 範本與
  `vbaProject.bin`。修正前打包版的 Excel 匯出一律 `FileNotFoundError`。
- **VBA 腳本移入 `src/excel/vba/`** — `excel_export` 原本在執行期把 `scripts/` 插進 `sys.path`
  再 import，是產品程式碼依賴開發腳本的反向相依。搬成正式模組後 `build.py` 不再需要
  `--paths scripts` 與那兩個 `--hidden-import`；`scripts/generate_excel_template.py` 改為
  `from excel.vba... import`（方向正確）。兩支的 `VBA_DIR` / `VBA_BIN` 原本各自用 `__file__`
  往上推算，現已改接 `core.paths.TEMPLATES_DIR`，打包後才指得對。
- **條件 IR `core/cond_ir.py`** — `resolve_condition(rail, kind, name_to_rail) -> CondTree`
  把 groups / inv / use / group_inv / intra_op 一次解析完。節點：`Const` / `Level` / `Cond` /
  `Not` / `Group`（group 內 intra_op）/ `AnyGroup`（group 間 OR）。樹的形狀刻意對齊 F-DEP-08
  的兩層結構而非任意布林樹，渲染端才不會把兩層搞混。`CondVisitor` 做成 ABC：日後新增節點型別，
  沒跟上的下游在**建構當下**就 `TypeError`。`test_condition_consistency.py` 的 oracle 已改成
  透過 visitor 讀 IR，IR 本身則由 `tests/test_cond_ir.py` 對照手寫期望值把關
  （否則 IR 寫錯會讓所有後端「一致地錯」）。
- **group 組裝的回歸保護** `tests/test_cond_render.py` — `tests/golden/` 只鎖
  `templates/demo_json.json`，而那份 config 全是單一 group、`intra_op` 預設 and、
  沒有 `group_inv`，所以 group 組裝那層原本毫無保護（注入「group 間改成 &」與
  「`intra_op` 一律 and」兩個 bug，黃金測試照樣綠）。現用一份覆蓋多 group /
  xor / or / `group_inv` / 空 group / 舊格式扁平欄位的合成 config 補上，
  期望值取自接 IR 之前的輸出。**其餘後端接 IR 時要在這裡各加一組。**
- **五個下游的葉節點全部已接 IR** — `_VerilogCond`、`_CCond`、`_SimCond`、`_DrawioCond`、
  `_EdgeItems`（外加 `_CondSignalKeys` 收 Draw.io 要拉線的條件訊號）。Draw.io 的**閘拓樸
  不在這一輪範圍內**，是在待辦第 2 項才補上的。原本各自的走訪
  （`_dep_expr`、`_c_dep_expr` / `_groups_to_c_expr`、`_eval_dep` / `_eval_groups`、
  `_resolve_term` / `_dep_has_cond_signal`、`_unique_group_deps`）全部移除。
  驗證方式一致：合成 config 加三份真實 config，新舊輸出逐字元比對（Verilog 368 條
  assign、C 80660 B、模擬 198623 B、Draw.io 570457 B、Schemdraw 32039 B / 427 條箭頭
  皆相同），再對每個 visitor 注入六個 bug 確認全部轉紅。
- **`timing_export.format_rail_condition` 已刪除** — 它是第五份實作，而且寫錯（忽略
  `intra_op` 與 `group_inv`、`_dep_label` 沒檢查依賴是不是 output），但查證後發現
  **整個 repo 沒有任何呼叫者**，那些錯誤標籤從未被輸出。連同只服務它的 `_dep_label`
  一起刪掉，不改變任何行為。
- **`timing_sim._eval_spec_groups` 的語意差異已記錄** — 那是 InputWaveSpec 的激勵條件
  （不是 `depends_on_*`），空 group 直接略過、`use=hi/lo` 查不到時 fallback 到該 rail
  的準位而非 0。只有葉節點借用 IR，output 分支維持原樣並在 docstring 註明。
- **四套 pulse 名稱解析器已收斂** — `core.config_models` 新增 `pulse_suffix` 與
  `parse_pulse_period`，`c_generator._pulse_time_field`、`timing_sim._pulse_scale_units`、
  `drawio_geometry._deb_time_text` 全部改走這兩支，`_parse_pulse_period` 刪除。
  原本兩處分歧：Draw.io 自己重刻去前綴、不走 `normalize_pulse_name`，所以 `Pulse-1us`
  這類含 `.`/`-`/空白的名稱在 Verilog / C / 模擬器都正規化成 `Pulse_1us`，Draw.io 卻解不出
  週期、debounce 標籤顯示 `0s`；模擬器則是 `Pulse_xus` 解不出數字退回 1、`Pulse_xms`
  退回 1000 的不對稱 fallback。兩者都只在名稱異常時才觸發，三份真實 config 的 pulse
  全為標準寫法，因此五個後端輸出逐字元不變；`tests/test_pulse_name.py` 用別名對照
  （`iPulse_1us` / `Pulse-1us` / `Pulse 1us` / `Pulse.2ms`）把一致性鎖住，六個注入 bug 全紅。
- **CI 已建立** — 根目錄 `ci.bat`（`ruff check` + `pytest`，黃金輸出比對本來就在
  `tests/test_golden_exports.py` 裡），`.github/workflows/ci.yml` 直接呼叫同一支，
  所以本地與 CI 不可能跑到不同指令。已驗證 lint 與測試任一失敗都會讓 `ci.bat` 回非零。

  ruff 規則刻意只開 `F` / `E9` / `I` / `RUF100`。開預設全集會有 282 筆，其中
  blind-except 80 筆、try-except-pass 53 筆來自 GUI「預覽／繪圖失敗不要讓視窗掛掉」
  的既定取向，那是設計決策不該由 linter 逼著改；星號 import 的 `F403`/`F405` 與
  facade 的 `F401` 用 per-file-ignores 排除。導入時順手清掉 unused import 15、
  unsorted-imports 40、失效 noqa 9，以及三個賦值後沒用的變數（`verilog_generator`
  的 `successors` / `externals` 連同只服務它們的 `_get_successors` 一起移除）。
  42 個檔案被重排 import，五個後端輸出逐字元不變。
- **`requires-python` 已修正為 `>=3.10`** — 原本寫 `>=3.8`，但 72 個 `.py` 只有 18 個有
  `from __future__ import annotations`，其餘直接用 `list[str]` / `str | None` 當註解，
  在 3.8/3.9 上 import 當下就會炸。宣告與實際支援範圍本來就不一致。
- **GUI 預覽失敗時看不到錯誤訊息的 bug 已修** — 兩個預覽 worker 寫成
  `except Exception as e: self.after(0, lambda: ...str(e))`，但 Python 在 except 區塊
  結束時會隱含 `del e`，lambda 延後執行時 `str(e)` 丟 NameError，使用者什麼都看不到。
  由 ruff `F821` 發現，現在也由 CI 的 `F` 規則守住。
- **套件邊界已成為真的 API** — `codegen` / `drawio` / `excel` / `excel.vba` / `timing`
  各自在 `__init__.py` 宣告 `__all__`，`gui` / `tools` / `scripts` 與跨套件呼叫全部改走
  這層介面。`core` 刻意維持深層 import：它是共用詞彙表（`PowerRail` / `safe_name` /
  `DEP_HIGH` …），性質接近 stdlib，收成單一扁平命名空間反而讓
  `from core.config_models import PowerRail` 這種自我說明的寫法更難讀。

  `drawio_export.py` 已刪除。它 51 行裡有 35 行是從 `drawio_geometry` re-export 34 個
  符號，實際被引用的只有 8 個、且全部只有 `tests/test_drawio_cell.py` 在用（本來就能直接
  從 `drawio_geometry` 拿）；產品程式從它只取 `generate_drawio` 一個名字。`generate_drawio`
  改由 `drawio/__init__.py` 直接提供。

  邊界由 `tests/test_package_api.py` 強制（AST 掃 `src/` 與 `scripts/`，跨套件 import 必須
  指向套件而非模組），六個注入違規全紅。`tests/` 明文豁免：白箱測試戳進實作細節是刻意的。

  `excel` 與 `timing` 互相依賴，兩邊的 import 本來就寫在函式內以避開循環，改走套件介面後
  仍維持延後並補上註解說明原因。`excel/vba/__init__.py` 會 eager import COM 那支，但
  `win32com` 是在各函式內才 import，所以沒有 pywin32 的機器上仍可正常載入。
- **模擬器已模擬 Force** — `SimResult` 新增 `output_force_cond`，`_SimCond.cond` 的三個
  通道（hi / lo / force）改成統一查表。模擬器本來就算得出 force 條件（會傳進 `fsm.commit`），
  只是沒發布出來，所以下游 `use="force"` 一律讀到 0。`KNOWN_SIM_DIVERGENCE` 已移除。

  同一個缺口有第二處：`_eval_spec_groups` 的 output 分支只認 `use=hi/lo`，`force` 會悄悄
  fallback 成讀該 rail 的**準位**。兩處一併修掉，InputWaveSpec 的激勵條件現在也讀得到
  force 條件。

  三個實際 config 的 `output_force_cond` 全為 0，所以這個分歧在出貨資料上是潛在的而非
  已發生的：`demo_json.json` 的 `PCH_PWROK` 沒宣告 Force 條件（F-DEP-06 預設 0），整條
  `PVCCDD2_EN.force` → `PSU_EN.force` 因此 AND 成 0。黃金基準只多了新鍵、既有內容零變動，
  所以改用專門的端對端測試驗證傳播（`TestForceCondition` / `TestForceConditionInInputWaveSpec`），
  八個注入退化全紅。

- **GUI 的編輯邏輯已抽成純資料模型** — 原本的盤查結論與這份文件先前的描述不同：
  42 處 `depends_on_*` 其實只集中在兩段扁平的欄位對應，沒什麼邏輯；真正棘手的是
  **`CondSectionFrame` 根本沒有模型**——每項依賴的 `inv` / `use` 只存在 Tk 變數裡、
  以 `(gi, ii)` 為 key，widget 本身就是模型。於是每次新增／刪除／拖放重排都得把九個
  平行集合一起重新索引，約 210 行純索引算術，而且因為與 widget 銷毀綁在一起而完全
  無法測試。

  `core/cond_edit.py` 的 `CondEditModel` 把 groups 與平行的 inv / use / group 層設定
  收成一份純資料，結構操作變成單純的 list 操作（`_reorder_groups` 從 51 行變成 6 行），
  widget 改成「改模型 → `_rebuild_groups_ui()` 重繪」。重繪之所以可行，正是因為 inv/use
  不再只存在 Tk 變數裡——那 210 行外科手術式的重映射，存在的理由就是為了迴避重繪。
  `widgets.py` 淨減少 294 行。

  `core/config_edit.py` 收了 `app.py` 的節點清單操作：`next_rail_name`、
  `delete_indices`（必須由大到小刪）、`move_item`、`remap_index_after_move`。最後這支
  原本是 `app.py` 裡的 staticmethod，純歸純、但一行測試都沒有。

  驗證方式與前面各項不同：GUI 不在任何黃金路徑上，**無法用位元比對證明等價**。改以
  `CondEditModel.from_rail` → 模型 → 寫回之後**解析出的條件樹必須完全相同**當作等價證明
  （條件樹正是五個後端實際消費的東西），加上 343 組三連操作的形狀不變量、以及 widget 層
  測試證明接線正確（重繪後 Tk 變數與模型一致、改 Tk 變數有寫回模型）。十二個注入退化
  全紅——其中兩個一開始是綠的，補上缺的測試後才變紅。

  順帶修掉一個長期的測試偶發：這個環境下一個 process 只能可靠地建立一次 Tk root，而
  `_can_create_ctk()` 在 import 期就先建了一個又毀掉，所以後續 `ctk.CTk()` 會偶發
  `couldn't read file ".../init.tcl": No error`。改由 `conftest.py` 的 session 級
  `ctk_root` fixture 共用唯一的 root。

### 三條已經是可執行護欄的約束

比文件可靠，改壞了會紅：

| 約束 | 護欄 |
|---|---|
| `templates/` 含未追蹤的客戶檔案，打包只能逐一指名，**不可整包帶入** | `tests/test_packaging.py::test_templates_dir_is_never_bundled_wholesale` |
| 跨套件呼叫只能走 `__init__.py` 宣告的介面 | `tests/test_package_api.py` |
| 套件相依不得成環（延後 import 也算，否則只是把循環藏起來） | `tests/test_package_api.py::test_package_dependencies_are_acyclic` |
| 條件編輯器的 inv / use 必須與 groups 同形狀（再加平行欄位時尤其容易漏） | `tests/test_cond_edit.py` 的 `assert_shape`，含 343 組三連操作 |

---

## 已完成（識別子撞名檢查）

問題：output `VCCD_HV_EN`（有 cell）會產生 `vccd_hv_en_hi/lo/force`，若同時宣告 internal `vccd_hv_en_hi`，`validate()` 不報錯，但 Verilog 重複宣告同一條 wire。原因有二：既有 `check_identifier_collisions` 只比 `safe_name(名)`（區分大小寫、不含衍生名）；後端實際用的是全小寫的 `internal_sig`，且會衍生 `_hi/_lo/_force/_deb`。

已決定（grilling）：
- 範圍：衍生後綴（`_hi`／`_lo`／`_force`／`_deb`）、大小寫撞名、固定名稱（`iRst`／`iClk_Core`／pulse 埠，C 的 `time`／`time_isr`）。不做 instance 名（`u_<名>`、`u_deb_<名>`）。
- 只在名稱實際會被產生時才報錯：no-cell output 與沒開 Debounce 的 input 不衍生；input 沒有 wire／C 成員，只有埠 `i<名>`（區分大小寫），所以 input `EN` 與 internal `en` 不算撞。向量以 base 名（head）計算。
- 新增 `validator.check_generated_identifier_collisions`，由 `validate()` 呼叫，仍是匯出閘；不在新增／改名時即時阻擋。經 `safe_name` 後同名的組合維持由既有檢查負責，不重複回報。訊息以 `'name'` 開頭（可點擊跳轉），並寫出兩邊節點與產生原因。
- 既有專案相容：掃過 repo 內所有專案 JSON 與 golden，被追蹤的檔案零命中；唯一命中是被 gitignore 的使用者專案 `output/x15pseq.json`（正是回報案例：`VCCD_HV_EN`、`CPUPWRGOOD`、`RESET_N` 各撞一個 `_hi`）。

測試：`tests/test_generated_identifier_collisions.py`。

## 待辦

延續同一條排序原則：先建立安全網，再動結構，GUI 放最後。

### 1. 閘拓樸的真值表 oracle ✅ 已完成（`tests/test_drawio_gate_topology.py`）

`tests/test_condition_consistency.py` 只比對**葉節點**的渲染文字，閘的形狀完全在覆蓋範圍外。
這就是 `doc/FUTURE.md`「Draw.io 條件繪圖缺口」那三項能長期存在的結構性原因。

守門方式不要做成「比對閘樣式」——那只是把現行行為當成規格封存，這三個 bug 當初會一起被
封進去。要比的是**真值表**：匯出器反正已經決定了閘形狀、哪些標籤帶 `~`、哪幾項餵進哪個閘，
把這些收成描述結構，寫個小求值器，在所有輸入組合下對照 `resolve_condition()` 的布林求值。

- **好處**：「畫出來的圖與資料不符」這類 bug 從「只能靠人看出來」變成「CI 會紅」。
  這類 bug 的失效模式是所有失效裡最糟的一種——不會當掉、不會報錯，使用者會照著錯的圖
  去接板子。而且它掃全組合，不依賴「剛好有人做出那種設定」：`FUTURE.md` 前兩項在現有
  16 份設定上零命中，正是它們能一直沒被發現的原因。
  順帶替 `FUTURE.md` 的 `combine_op` 鋪路——那份文件自己點出「收集型 visitor 會完全
  合法地忽略新的 `op` 而不報錯」，真值表是唯一擋得住這件事的東西。
- **verify**：這支測試對 `FUTURE.md` 那三項都要是紅的——前兩項是真值表不符，
  第三項（Force 不畫）是少了一整個條件項

**落地結果**：1416 個組合（group 形狀 × intra_op × group_inv × 單項 inv × hi/lo，含 n≥8 的
兩層閘樹）。修正前 948 紅 / 396 綠，且失敗全部來自 `group_inv`，與「只有單項群組壞掉」的
手算預測完全吻合。`FUTURE.md` 第 3 項（Force）這支抓不到：畫不出來的項在 `_DrawioCond` 就被丟掉，
匯出端與期望端都看不到它，不構成真值表差異。

注入退化驗證（5 項全紅）：merge 閘忽略整組反相 / merge 閘永遠反相 / child 閘一律當 AND /
merge 閘一律當 OR / 單項 `group_inv` 又被吞掉。第三項一開始是**綠的**——當時 fixture 沒有
任何群組滿 8 項，兩層閘樹那條路徑根本沒被畫出來，補上 `TREE_SHAPES` 才蓋到。

### 2. Draw.io 的閘拓樸改由 `CondTree` 驅動 ✅ 已完成

`doc/FUTURE.md` 列的三個 Draw.io 缺口有共同根因：**閘拓樸從來沒有遷移到條件 IR**。
`drawio_geometry` 裡每一支閘形狀函式的簽名都是 `(r: PowerRail, hl: str, gi: int)`——原始模型、
通道字串、群組索引，沒有任何一支碰過 `CondTree`；但同一支匯出器的葉節點是走 `resolve_condition`
的（`_DrawioCond`）。同一份資料被解讀了兩次，走兩條互不相干的路徑。

這也解釋了為什麼 Force 畫不出來：`hl` 從頭到尾只會是 `"hi"` 或 `"lo"`，Force 在閘這一層
**結構上無法表達**，不是忘了畫。

`FUTURE.md` 的第 1、2 項其實是同一個 bug，一次修掉：

- `FUTURE.md` 第 1 項的 `len(groups[gi]) < 2` 不是隨便寫的——單項群組根本不會畫 merge 閘，bubble 沒地方掛，
  而 `src/reference/` 只有 AND/NAND/OR/NOR/XOR/XNOR 六種圖形，**沒有 NOT**。但不需要新圖形：
  單項群組的 `¬(op(A))` 對 and / or / xor 三種 op 都等於 `¬A`，而這支匯出器**已經會**把單項
  反相畫成標籤前綴 `~`（`_DrawioCond.invert`）。把 bubble 從不存在的閘下推到標籤即可，
  零新圖形、零版面變動。
- 修好上一點之後，`¬a ∨ ¬b` 會畫成兩個 `~` 標籤餵進一個普通 OR 閘——這是對的。於是
`_or_output_not` 再無存在理由，**刪掉它就修好 `FUTURE.md` 第 2 項**。它本來就只是針對
前一項的補償，而且 De Morgan 推反了（`¬a∨¬b` 是 NAND，不是 NOR）。

有個更乾淨的判準可以證明 `_or_output_not` 本來就錯：IR 的根節點 `AnyGroup` **連 `inv` 欄位
都沒有**，沒有任何資料能授權「把根 OR 畫成 NOR」。輸出在 IR 裡找不到對應欄位的函式，
定義上就是在自己發明語意。

- **好處**：直接修掉兩個會畫出錯誤電路圖的 bug，而且程式是**變少**的——`_or_output_not`
  整支刪掉、`_group_output_not` 的特例消失。但真正的收益是消滅「同一份資料兩條解讀路徑」：
  之後語意再擴充（`FUTURE.md` 的 `combine_op`）只要改 IR 加一個 `any_group`，不必記得
  還有第二條路徑要同步——而「忘記同步」正是本檔開頭那一段講的整類 bug 來源。
  同時解開 Force 的死結：`hl` 只有 hi/lo 是結構性阻擋，改走 `CondTree` 之後三個通道
  一視同仁，`FUTURE.md` 第 3 項才有辦法做。
- **verify**：已掃過 `doc/` / `templates/` / `output/` 全部 16 份設定，這兩條路徑**零命中**，
  所以 `tests/golden/demo.drawio.xml` 不會變。可以安心落地，但**黃金測試證明不了它有效**
  ——必須另外加一份專門踩這兩條路徑的 fixture，並確認上一項的真值表 oracle 在修正前是紅的

**落地結果**：`golden/demo.drawio.xml` 如預期 byte 不變。做法是新增 `_GroupPlan`
（`op` / `inv` / `terms`），讓閘的種類與反相跟著樹一起傳下去，取代「拿 group 索引回查
`PowerRail`」——順帶修掉一個 `FUTURE.md` 沒記的 bug：`any_group` 會丟掉畫不出來的整組，
丟掉之後 `gi` 就對不回原始模型，會讀到**別組**的 `intra_op` / `group_inv`。
`tests/test_cond_render.py` 的 `MIXED` fixture 本來就踩在這個條件上。

刪掉的函式：`_get_intra_op`、`_group_output_not`、`_or_output_not`、`_or_gate_style`，
以及早就沒人用的 `_and_gate_style`。單項群組的反相改下推到標籤，`¬¬A` 摺回 `A`。

### 3. 匯出流程抽出應用服務層（`pipeline/export.py`）✅ 已完成

**這一項有已確認、使用者可見的 bug，不是預防性重構。**

`gui` 是 4700 行、佔 `src` 的 47%，裡面 288 個 method 綁在 Tk 類別上、只有 9 個
module-level 函式，而整個 `tests/` 只有 `test_gui_logic.py` 碰得到它。問題不是「GUI 很大」，
是**匯出流程的編排邏輯住在 Tk callback 裡**——因此沒有第二個呼叫者，三條匯出路徑的前置
檢查不一致就這樣活了下來：

| 方法 | `validate()` | `_collect_config()` |
|---|---|---|
| `_generate_code`（Verilog / C） | 有 | 1 次 |
| `_export_schemdraw` | 有 | 1 次 |
| `_export_drawio` | **沒有** | **2 次** |

後果已實測，不是推論。一份 `depends_on` 打錯字的設定：

```
validate -> False ["'OUT' depends on non-existent rail: 'TYPO_RAIL'"]
generate_drawio 成功，長度 2997
圖裡有 IN_A 嗎  : True
圖裡有 TYPO_RAIL: False
```

Verilog 會被擋下來，Draw.io 會**成功匯出一張少了那個條件項的圖，而且不出任何警告**——因為
`_DrawioCond` 本來就會把不在 `valid` 集合裡的項默默丟掉。這跟待辦第 1、2 項修的閘拓樸 bug
是同一種失效模式（不當掉、不報錯、使用者照著錯的圖接板子），差別只在入口是 GUI，所以連
真值表 oracle 都攔不到：oracle 餵進去的設定是合法的。

`src/tools/json2drawio.py`（65 行）的存在本身就是這個缺口的證據——想在沒有 Tk 的情況下跑
一次匯出，唯一的辦法是重寫一遍。

做法是在 `core` 之上、`gui` 之下加一層 use-case 模組，把「驗證 → 產生 → 寫檔」變成可呼叫的
純函式：

```python
# src/pipeline/export.py
@dataclass(frozen=True)
class ExportResult:
    path: str
    summary: str                      # GUI 拿去餵 _status_msg
    errors: tuple[str, ...] = ()      # 非空代表沒寫檔

def export(cfg: PowerSeqConfig, kind: str, path: str, *, opts=None) -> ExportResult:
    """所有匯出共用同一套前置檢查——verilog / c / drawio / schemdraw 不得各寫一份。"""
```

`gui` 縮成「收集設定 → 選路徑 → 呼叫 → 把 `ExportResult` 畫出來」，`tools/json2drawio.py`
改成呼叫同一支。

- **好處**：先修掉上面那個會讓使用者拿到錯誤電路圖的 bug。但結構上的收益是**讓「前置檢查
  一致性」變成可測的**——目前它完全不可測，因為那段邏輯在 Tk method 裡，而且每新增一種
  匯出格式就要有人記得補 `validate()`，漏掉不會有任何東西擋。抽出來之後可以直接斷言
  「每一種 `kind` 對同一份無效設定都回非空 `errors`」，新格式漏檢查會紅。
  順帶解決「無頭匯出只能重寫一遍」：`tools/` 不必再是 `gui` 的影子實作。
- **跟第 4 項的關係**：那一項抽的是 `ProjectSession`（文件狀態——path、dirty、history），
  這一項抽的是 use case（動作序列），不同軸向、不衝突。這項排在前面是因為它有已確認的
  bug，第 4 項目前是預防性的。
- **verify**：`test_export_pipeline.py` 不需要 Tk 就能跑。最低門檻是參數化掃過所有 `kind`：
  無效設定一律回非空 `errors` 且**不得寫出檔案**；有效設定寫出的內容要與直接呼叫
  `generate_verilog` / `generate_drawio` 等逐字元相同（證明這層只做編排、沒改語意）。
  落地前先確認「`_export_drawio` 對無效設定仍會匯出」這條是紅的。
  另外要記得在 `tests/test_package_api.py` 的 `EXPECTED_API` 加 `pipeline` 一項——那支測試
  是參數化跑 `EXPECTED_API` 的鍵，少一個鍵不會失敗、只會沒人守，新套件的對外介面就脫韁了。

**落地結果**：新增 `pipeline` 套件（`export(cfg, kind, path, *, opts=None) -> ExportResult`），
四種 `kind`（verilog / c / drawio / schemdraw）共用同一個 validate 閘。`gui` 的四個匯出
method 全部改走它，`tools/json2drawio.py` 也是。`test_export_pipeline.py` 參數化掃過每種
`kind`：無效設定一律回非空 `errors` 且 `tmp_path` 下不產生檔案；有效設定的 verilog / c /
drawio 與直接呼叫產生器逐字元相同（drawio 只正規化掉每次隨機的 diagram id，schemdraw 因
matplotlib SVG metadata 含日期不穩定，只驗有寫出、非空）。`EXPECTED_API` 已加 `pipeline`。

一個刻意的取捨：**validate 現在只在 pipeline 這一個閘，GUI 不再逐路徑自己 validate。**
代價是無效設定會先選完存檔路徑才跳錯（以前 code-gen 路徑是先擋再開對話框），但即時預覽本來
就一直顯示「N errors」，使用者按匯出前就看得到，所以實務上不算退步；換來的是「有沒有先
驗證」不再是每條路徑各自記得的事。`app.py` 的「no rails 不開對話框」仍是 GUI 的 UX 前置
（drawio / schemdraw 有、code-gen 沒有，沿用原行為，用 `require_rails` 旗標表示）。

### 4. （最後）`app.py` 抽出 `ProjectSession` ✅ 已完成

`PowerSeqGUI(ctk.CTk)` 有 45 個不同的 `self.*`。要抽的不是「再多幾個純函式」，而是其中
真正可分離的那 7 個：`config_obj`、`_current_path`、`_dirty`、`_history`、`_saving`、
`_recent`、`_base_title`。這是一個 document / session 物件；其餘 38 個是 widget、算繪世代
計數器、分隔拖曳狀態，那些是貨真價實的 UI，抽出來沒有意義。

`core/snapshot_history.py` 已經把 undo/redo 的**機制**抽出去了，留在 `app.py` 的是**政策**：
什麼時候該壓一個快照、什麼算「改過」、path 與 dirty 怎麼合成標題。這些正好是會造成
「使用者工作遺失」的那類 bug，而且目前一行測試都沒有。

- **好處**：「使用者工作遺失」那類 bug 從不可測變成可測。這些邏輯目前綁在 Tk 上，等於
  沒有辦法測，所以一行測試都沒有——具體會被守住的是：存檔後 dirty 沒消、undo 回到存檔點
  時 dirty 狀態不對、存檔途中重入。這是整份清單裡唯一直接影響「使用者會不會弄丟工作」的項目。
  另一個效果是 `app.py` 剩下的 38 個 `self.*` 全是真 UI，之後改預覽或版面不會再誤觸文件狀態。
- **verify**：`open` / `save` / `mark_edited` / `undo` / `redo` / `title` / `is_dirty`
  不需要 Tk 就能測；重點放在 dirty 與 history 的交互（存檔後 dirty 要消、undo 回到存檔點
  時 dirty 的狀態、`_saving` 期間的重入）

**落地結果**：新增 `core/project_session.py` 的 `ProjectSession`，接管七個文件狀態
（`config` / `path` / `dirty` / `saving` / `history` / `base_title` / `recent`）與政策
（存檔點、undo 回存檔點後 dirty、存檔重入）。`PowerSeqGUI` 保留 `config_obj` 當指向
`session.config` 的 property alias，所以約 40 個 node 編輯 handler 一行都不用改。放 `core/`
而非 `gui/`：`recent` 以依賴注入傳入（只需要 `.add`），core 不反向 import gui。
`tests/test_project_session.py`（11 個）不需要 Tk。

**一個刻意的行為變更**：undo/redo 回到「上次存檔／載入時的內容」時，dirty 現在會消、標題
的 `*` 跟著不見——以前是無條件 `dirty=True`。做法是 session 記一個「存檔點快照」，還原後
比對目前內容是否偏離它。存檔點用**正規化後的顯示內容**（`_collect_config`）錨定，和 undo
比對用的是同一把尺，否則 `_collect_config` 補預設／清空 `timing_scenario` 造成的差異會讓
undo 回到載入狀態時 dirty 誤判。`_saving` 改走 `begin_save()` 的原子 check-and-set，比原本
「先讀旗標、collect、再設旗標」少一個 collect 失敗會卡住存檔鎖的窗口。

---

## 已完成（vector 節點 + parameter 宣告）

這一輪是**功能擴充**，不是技術債清理，但沿用同一條安全網原則：每階段先紅測試 →
最小實作 → `ci.bat` 全綠；**無 vector / 無 parameter 的既有 config 產生的黃金輸出
（`tests/golden/`）byte 全程不變**，`cond_ir` 與五個後端的條件語意一行未動。

### A 區：vector 核心

- **A1 身份／條件分層** — `PowerRail` 是 god object，身份與條件混在一起。抽出
  `ConditionConfig` 收 `depends_on_{hi,lo,force}_*` 與 `get_*` 存取器，`PowerRail` 改組合
  `cond: ConditionConfig` 並以 `@property` 委派所有既有屬性／方法，使 `cond_ir`、五後端、
  excel、widgets **呼叫點零改動**。等價證明：`tests/golden/` byte 不變 + 委派漏接欄位的注入退化轉紅。
- **A2 vector 模型／序列化** — 新增 `VectorNode`（`base` / `seq_type` / `width_expr` 字串 /
  每 bit `ConditionConfig`）與 `elaborate()` → N 個 `PowerRail`（`base[i]`）；`PowerRail` 加群組
  metadata（`group_base` / `bit_index` / `width_expr`）。`to_dict` 收合同群組成一筆、`from_dict`
  展開。相容舊 JSON（無群組 = width 1）。
- **A3 命名／驗證** — `naming.safe_name` 處理 `[]`（`FOO[2]`→`FOO_2`）；`validator` 新增展開後
  identifier 撞名與 width 正整數檢查。
- **A4 群組批次** — `PowerSeqConfig` 整組 rename（base 改名 → 所有 bit + 全部引用更新）與整組
  刪除／搬移；`core/config_edit.py` 的 `next_rail_name` / `delete_indices` / `move_item` 支援群組。

### B 區：vector 產出／介面

- **B5 產生器（整數寬度）** — Verilog 遇群組 rail 只在 bit 0 收合輸出一條 bus（`[k-1:0]` +
  加寬 wire + 單一 `PSEQCELL` / `DEB` `WIDTH=k`），body assign 先用 bit 0 的條件代表整條 bus；
  C 逐 rail 自然產生 N 個 `pwrcell`（零結構改動）。
- **B6 vector GUI（卡片內分頁）** — 每張節點卡片頂部 `[宣告|條件]` 分段鈕；宣告頁＝身份＋物理
  參數（含 Vector 勾選 + width 欄位），條件頁＝逐 bit（vector 顯示 Bit 選擇器）。左欄
  `NodeListPanel` 維持一列一 Node（vector 不展開），加 `base [×N]` 標記；三區各自加可收合標題。
- **B7 Excel vector** — Nodes sheet 加 `Width/Bits` 欄（key `width`），`excel_import` / `excel_export`
  支援 vector 收合／展開，Conditions 以 bit 名 `base[i]` 引用。

### C 區：parameter 層

- **C8 資料 + eval_width** — 新增 `Parameter(name, value)` 與有序的 `PowerSeqConfig.parameters`
  （`to_dict` 僅非空時輸出該鍵、舊檔 → 空清單）；`core/param_expr.py` 的 `eval_width(expr, parameters)`
  用 **ast 白名單**求值（整數字面、已宣告 parameter 名、`+ - * //`、括號、一元正負；拒 `**` / float /
  bool / 未宣告名 / `__import__`，**不碰 `eval()`**）。`ParamExprError(ValueError)` 讓既有
  `except ValueError` 呼叫者照舊接住。`from_dict` 展開群組改走帶 parameters 的 `eval_width`，
  `width_expr` 可為公式；公式字串本身原樣保留。
- **C9 產生器宣告** — Verilog「Parameter Declare」段輸出對齊的 `#(parameter NAME = VAL, ...)`
  （無則沿用 `//    No parameters` 佔位）；群組寬度符號化：整數 `[k-1:0]` / `.WIDTH(k)`、公式
  `[(EXPR)-1:0]` / `.WIDTH((EXPR))`。C 檔頭（`#include` 後、struct 前）輸出 `#define` 區塊
  （無 parameter 不輸出；body 仍用展開後的具體 N）。
- **C10 驗證** — parameter 名需為合法識別子、不重複、值為正整數；width 公式僅能引用已宣告
  parameter 且 `eval_width > 0`，未宣告 → 判為無效寬度。訊息沿用 `'<name>'` 可點擊跳轉格式。
- **C11 parameter GUI** — 新增 `ParameterPanel`（比照 `PulsePanel` 的 name=value 清單、可收合，
  置左欄 Timing Signals 上方），接進 `app.py`（存 `config.parameters`、觸發 dirty 與重算；值變更時
  以 `to_dict`/`from_dict` round-trip 重算受影響群組的展開 N，無效 width 交 validator 回報不中斷 UI）。
  `RailEditorFrame` 的 width 欄位改接受公式（`_parse_width` 走 `eval_width`、失敗回退整數）、
  `get_rails` 保留 `width_expr` 符號字串，並加「插入 parameter」下拉。

### 刻意延後（走乙，見 `doc/FUTURE.md`）

B5 當時 body assign 先用 bit 0 的條件代表整條 bus；該限制已在後續「Verilog vector 條件逐 bit
展開」一輪移除（見下），跨 bit 葉節點參照也已索引化（見下）。仍延後的只剩**可選的 `generate`
迴圈收合行數**（非正確性缺口，見 `doc/FUTURE.md`）。

### 追加（獨立小輪）：C vector 輸出甲案化

**一個刻意的輸出形狀變更**：C 產生器對 vector 群組原本逐 bit 攤平成 N 份獨立成員
（`pwrcell_t vout_0; vout_1; …` + 各自的 init / handle / 條件），現改為**陣列宣告
`pwrcell_t base[N];` + 所有引用走索引 `base[i]`**（static initializer、`pwrcell_Init`、
`pwrcell_handle`、條件賦值 LHS，以及條件式裡引用其他 bit `.condition` 的 RHS——`_CCond`
改吃 `name_to_rail` 以 `base[i]` 輸出）。**條件仍逐 bit 展開**（每 bit 一行，不做 `for` 迴圈），
保留每 bit 條件可不同。Verilog、`cond_ir` 與非群組 rail 的成員名一律不變。
（後續更動：條件已改為 head 為準的 `for` 迴圈；Step 4 起陣列大小用參數名、2 維為 `base[NR][NC]`，見「C generator 補齊」。）

### 追加（獨立小輪）：C vector handle 迴圈化

**接續甲案的另一個刻意輸出形狀變更**：vector 的 `pwrcell_handle` 從 N 行離散呼叫改為
**「GPIO 表 + `for` 迴圈」**——對每個 vector base 輸出一張 `static const pwrseq_gpio_ref_t
base_gpio[N]`（每 bit 填 header 既有的 `<MACRO>_PORT`（`GPIO_T*` port 指標）/ `<MACRO>_BIT`
（pin 整數）），再用 `for (UINT8 i = 0; i < N; i++) pwrcell_handle(&var.base[i], arg_hi, arg_lo,
base_gpio[i].port, base_gpio[i].pin);` 取代（Step 6 起 1D 迴圈變數改為 `r`）。typedef `pwrseq_gpio_ref_t` 自成一體寫進產出 C 檔
（不需改 firmware），只在有 vector 時出現。time 引數（arg_hi/arg_lo）全 bit 共用，取 bit 0 代表；
**條件賦值與 static initializer 仍逐 bit**（刻意不迴圈，保 per-bit 獨立）。非群組 rail 的 handle
行完全不變。
（後續更動：Step 4 起 GPIO 表與迴圈上限改用參數名，2 維表為 `base_gpio[NR][NC]`、迴圈為巢狀 `r`／`c`。）

兩輪都只影響**含 vector 的 C 輸出**：`tests/golden/demo_vector.c` 鎖住新形狀；
無 vector 的 `tests/golden/demo.c` byte 不變。剩下的 Verilog `generate` 迴圈與 C 條件賦值迴圈化
仍記在 `doc/FUTURE.md`。

### 追加（獨立小輪）：Verilog vector 條件逐 bit 展開

**一個刻意的輸出形狀變更**：Verilog 的 vector condition assign 從「bit 0 的條件代表整條 bus」
（`assign base_hi = …`）改為**逐 bit 索引展開**——群組的 head 蔓開該群組所有 bit（依 `bit_index`），
每 bit 渲染**自己的**條件：`assign base_hi[i] = …;` / `base_lo[i]` / `base_force[i]`，每 bit 三行後
空一行，`No-condition` 注解沿用（該 bit 的樹是 `Const` 才加）。非群組 rail 的 assign 完全不變（無索引）。
condition wire（`wire [k-1:0] base_hi, …`）、單一 `PSEQCELL`/`DEB` WIDTH=k、bus port、
`Continuous Assignment` 全部不變，只有 condition assign 區塊改成逐 bit。這才真正輸出 bit 1..N-1
各自的條件（先前被收合忽略）。

只影響**含 vector 的 Verilog 輸出**；無 vector 的 `tests/golden/demo.v` byte 不變（非群組路徑沒動），
新形狀由 `tests/test_vector_generators.py` 的逐 bit 測試鎖定。

### 追加（獨立小輪）：Verilog 跨 bit 葉節點參照索引化

**接續逐 bit 展開的正確性修補**：某 vector bit 的條件若引用**別 vector 的具體 bit**（如 `VOUT[i]`
的條件依賴 `PG[i]`），`_VerilogCond` 原本把葉節點名直接過 `internal_sig`，產出收合後根本不存在的
訊號 `pg_0` / `pg_0_deb` / `pg_0_hi`。現改為：被參照 rail 有 `group_base` 時，葉節點渲染成收合 bus
的索引 `<bus>[bit_index]`，分四類——output 準位 `pg[i]`、input 無 deb `iPG[i]`、input 有 deb
`pg_deb[i]`、`cond`（iHi/iLo/iForce）`pg_{kind}[i]`；`<bus>` 用 `_group_sig`/`_group_port`，
`i` 用 `bit_index`。非群組 rail 的渲染完全不變，`cond_ir` 語意不動（只改 `_VerilogCond` 渲染層）。
`tests/test_vector_generators.py::TestVerilogCrossBitLeaf` 覆蓋四類；`demo.v` byte 不變。

---

## 進行中（以「維度 + slice」取代 parametric）

舊的「參數化向量條件 v2（freeexpr + domain 迴圈，pexpr）」已**整組移除**，改以 `PseqGeneratorNewFunction.txt`
描述的「維度 + slice」模型重建條件授權。非 parametric 的黃金輸出（`tests/golden/`）byte 全程不變。分階段落地：

- **階段A（已完成）— 移除 parametric 全鏈路**：刪 `core/pexpr.py`、`core/pexpr_build.py`；
  `config_models` 移除 `ParametricNode`、`PowerRail.pexpr_{hi,lo,force}`、`param_node`、`"parametric"` 收合格式
  （`from_dict` 遇舊鍵略過不載入）；verilog/c/sim/validator 的 parametric 路徑與 `check_parametric` 一併移除；
  GUI 移除 `ParametricCondFrame` 與 Parametric 切換。`eval_width`（寬度公式）保留，後續 2D `P1*P2` 會用到。
- **階段B（已完成）— Parameter 全域維度骨架**：`PowerSeqConfig.dimensions`（0～2 個，指向 parameter 名稱，
  維度1＝row、維度2＝col，parameter 值即最大值）；`to_dict` 非空才輸出、`from_dict` 正規化並最多取 2 個；
  `validator.check_dimensions`（個數 0～2、名稱存在、不重複、最大值 ≥ 1）；`ParameterPanel` 改為對齊
  `PseqGeneratorNewFunction.txt` §1 的 dims-only 流程——「維度個數」下拉選 N 即長出 N 列「名稱＋最大值」欄位，
  parameter 即維度本身（不需另外新增 parameter），`on_change(params, dims)` 單一回呼。
  `tests/test_dimensions.py`、`tests/test_gui_parameters.py`。
- **階段C（已完成）— Signal 維度宣告骨架**：signal 可選 0/1/2 維 → `width_expr`（0→`"1"`、1→`P1`、2→`P1*P2`，
  由 `config_edit.width_expr_from_dims` 單一來源推導）；群組 dict／`PowerRail` 存 `dim_params`（非空才序列化、round-trip）；
  `RailEditorFrame` 宣告列改「維度 [0/1/2]」下拉＋Bits 維度 parameter 下拉（只列全域維度，無維度時沿用舊 `width_expr`，
  不破壞既有向量）；Verilog 2D flat bus 走既有公式路徑 `[(P1*P2)-1:0]`。`tests/test_dimensions.py`、`tests/test_gui_parameters.py`。
- **階段D（進行中）— take 取法＋符號化 generate-for**：讓維度 vector 的條件以「head 一份符號條件＋每引用項帶 row/col take」
  表達，Verilog 改走 generate-for，修好「1 維輸出引用 2 維訊號」的列優先幾何 bug（原本 `sig_4[i]` 直接對應 → 正確
  `sig_4[gv_row*M + col-take]`）。分步：
  - D1 運算式產生器 `core/take_expr.py`（`Take`／`take_expr`／`take_from_dict`，對照 3.1~3.6）：0 維直接引用、1 維 row take
    （Same／Specific(+相對偏移)／All AND|OR）、2 維列優先扁平 `bus[row*M + col]` 的乾淨組合；「All row 搭配逐 col」跨步歸約（3.5）
    明確不支援並報錯。`tests/test_take_expr.py`。
  - B1 存儲：`ConditionConfig` 加 `depends_on_{kind}_take_groups`（與 use_groups 平行 per-group per-item，幾何不入存），
    非空才序列化、round-trip、舊檔 byte 不變。
  - B2 IR：`cond_ir` 新增葉節點 `TakeRef` 與 `CondVisitor.take_ref`（abstract，強制六個 visitor 面對）；`resolve_item` 對
    「被引用 rail 有 dim_params＋帶 take」包成 `TakeRef`；Verilog visitor 走 `take_expr` 符號渲染，C／sim／drawio／時序
    四後端先放 `NotImplementedError` 佔位（無維度 config 不觸發 → ci 綠）。
  - B3 Verilog generate-for：`group_base` 且 `dim_params` 的 vector condition assign 改 `for(gv_row[/gv_col])`＋具名 scope；
    legacy vector（無 dim_params）續走逐 bit，byte 不變。`tests/test_take_ir.py`。
  - B4 GUI 條件頁 take 編輯：`CondEditModel` 加 `take` 平行欄（`from_rail`/`from_initial` 載入、`add_dep(take=)`、
    `to_take_groups`），`CondSectionFrame.get_take_groups` → `_apply_output_sections` 回寫 `rail.depends_on_{kind}_take_groups`；
    `RailEditorFrame._expand_dep` 在「owner 與 dep 皆維度向量」時改走 symbolic take（只掛 base[0] 把手，幾何由 take 承載），
    1 維 owner 參照 2 維來源時 row=same、col 由模式下拉決定（全部AND／任一OR／指定欄），其餘向量續走 legacy 逐 bit。
    owner 維度 < dep 維度時模式下拉移除「同索引」（對缺的軸無意義，`_drop_same_for` 經 `_VecDepHelper` 注入 `CondSectionFrame`）。
    `tests/test_cond_edit_take.py`、`tests/test_gui_take.py`。
- **§6 取法 UI（已完成）— 條件頁 per-row 取法編輯器**：以 `core/take_rules.py` 為單一規則來源，依
  「輸出維度 × 被引用維度」枚舉合法取法形狀（`take_forms`）、預設（`default_form`）與 `形狀+n/m ↔ take dict`
  映射（`form_to_take`／`take_to_form`），§3.4（輸出缺軸不得用 gv_col）、§3.5（跨步 All-row 不列入＝隱藏）
  由此收斂。GUI（[src/gui/widgets.py](src/gui/widgets.py)）：維度向量相依不再用 header 模式/bit，改在相依列上
  兩層呈現「取法下拉＋第二行 n/m 子選項」，變更即寫回 `model.take`、隨 `get_rails` 帶出；
  `_expand_dep` 加入時套 `take_rules` 預設 take（取代 `_symbolic_take`/`_drop_same_for`）。
  1 維 dep：相對偏移／指定絕對／全部AND／全部OR；2 維 dep：row 偏移 + {指定col／全col OR／全col AND}，
  輸出 2 維再加 row 偏移 + col 偏移（gv_col，n=m=0 即完全對齊）。scalar／legacy 非維度向量維持原狀。
  `tests/test_take_rules.py`、`tests/test_gui_take.py`、`tests/test_take_ir.py::TestVerilogSection6Forms`。
- **1D All 歸約加下界（已完成）**：1D 被引用訊號的 All AND/OR 取法多一個數字欄 n，產出
  `|oneDim[NUM_ROW-1 : n]`（`NUM_ROW > n >= 0`）。n=0 即整條 bus，輸出與舊版 byte 相同；
  x15 的 `|oCPU_PRSNT[NUM_CPU-1:1]` 即 n=1 的形狀。實作：`Take` 新增 `lo`（只給 ALL 用，
  序列化時 n=0 不寫入），`TakeRef` 新增 `row_size`（由 `dim_params[0]` 帶入），`take_rules`
  的 ALL 形狀加 `("n", "下界")`，validator 檢查 `0 <= lo < 最大 NUM_ROW`（以 parameter 預設值為畫布，
  實際 N 更小時的越界由使用者負責）。2D 的 row 範圍是跨步歸約（§3.5），明確不支援。
  `tests/test_take_expr.py`、`tests/test_take_rules.py`、`tests/test_take_ir.py`、
  `tests/test_validator.py::TestTakeLowerBound`、`tests/test_gui_take.py::TestAllRowLowerBoundCell`。
- **2D All col 歸約加下界（已完成）**：把 1D 的下界擴到 2D 被引用訊號的 All col 連續窗（§6 延伸）。
  `ROWOFF_ALLCOL_OR/AND` 兩個 take 形狀複用 `m` slot 當 col 下界（`needs` 加 `("m","col下界")`），
  產出 `|bus[base*NUM_COL + NUM_COL-1 : base*NUM_COL + m]`（`NUM_COL > m >= 0`，上界固定 NUM_COL-1）。
  m=0 即整列連續窗 `+: NUM_COL`，輸出與舊版 byte 相同。實作：`take_expr._two_dim` 的 col-All 路徑吃
  `col.lo`（`form_to_take` 只在非零寫 `col.lo`、`take_to_form` 回填 m）；validator `check_take_lower_bounds`
  抽成 row/col 共用的 `_check`，col 下界只允許 2D 來源的 All col、檢查 `0 <= lo < 最大 NUM_COL`（dim_params[1]）。
  1D 輸出←2D 與 2D 輸出←2D 共用同一條 emission。GUI 無需改（`_render_take_sub` 依 `needs` 泛用渲染）。
  row 軸的 2D 範圍仍是跨步歸約、不支援；`row=All & col=All` 整條 `&bus` 不加界。
  `tests/test_take_expr.py`、`tests/test_take_rules.py`、`tests/test_take_ir.py`、
  `tests/test_validator.py::TestTakeColLowerBound`、`tests/test_gui_take.py`。
- **Slice V1（row 軸，已完成）**：§4 的 slice 切片落地到 row 軸（1D 與 2D 的 row 軸）。
  資料模型（[src/core/config_models.py](src/core/config_models.py)）：`ConditionConfig.slices: list[SliceGroup]`，
  `SliceGroup{rows, axis, cond}` 為非 else 群組的有序清單，扁平 `depends_on_*` 本身即 else；`slices` 非空才序列化，
  舊檔與非切片 config → golden byte 不變。IR（[src/core/cond_ir.py](src/core/cond_ir.py)）：`resolve_sliced_condition`
  把 head 展開成 `[(述詞, 解析後條件), …, (None, else)]`，`render_row_predicate` 產 `gv_row==k` 的 `||` 連接；
  語意仍單源於 `resolve_condition`。Verilog（[src/codegen/verilog_generator.py](src/codegen/verilog_generator.py)）：
  維度 vector 條件由 `_emit_dim_vector_cond` 在多群組時展成 generate-for 內 `if/else if/else`，單群組沿用原本單行 assign。
  其餘後端（C／Excel）以 `assert_backend_no_slices` 佔位報 `NotImplementedError`（無切片不觸發）；
  sim／timing_export／drawio 已改走階段F 材質化（見下方「Schemdraw／sim 材質化」「Draw.io 材質化」）。
  validator `check_slice_reachability` 對 `k >= 最大 NUM_ROW` 的不可達 row 出警告（不阻擋匯出）。GUI
  （[src/gui/widgets.py](src/gui/widgets.py)）：維度輸出的條件頁改「per-row 群組下拉 + 群組選擇器切換編輯器」
  （取代逐 bit 勾選），群組選項＝現有群組 + else + 「新增…」，空群組自動移除、else 恆最後唯一。
  `tests/test_slice.py`、`tests/test_slice_gui.py`、`tests/test_gui_vector.py`。
- **Slice col 軸（已完成）**：§4.2／§4.3 的 col 單軸切片（只適用 2D 訊號）。`SliceGroup` 加 `axis`（預設
  `"row"`，**只有 col 才序列化 `axis` 鍵** → row／舊檔 byte 不變）；`resolve_sliced_condition` 依群組 `axis`
  選 genvar（col 以 `gv_col` 呼叫 `render_row_predicate` 得 `gv_col==k`）；Verilog 的 if 鏈本就落在內層
  `for(gv_col)` 內（§4.3(2)），col 述詞原位插入、形狀 `assign vv_kind[gv_row*NUM_COL + gv_col]`。
  validator：`check_slice_reachability` 的 col 軸比 `NUM_COL`（dim_params[1]）；新增 `validate()` 守門
  「axis=col 但非 2D → 報錯」。GUI：Bit 選擇器上方新增「切片軸」下拉（2D 給 row/col、1D 只有 row），
  分組標籤隨軸切換，**切軸清空目前分組、新軸從全 else 重來**（else 扁平條件保留）。C 後端仍以
  `assert_backend_no_slices` 擋 col slice（訊息更新為 row/col）。`tests/test_slice_col.py`、`tests/test_slice_gui.py`。
- **Schemdraw／sim 材質化（已完成，階段F 模擬器）**：新增共用核心
  [src/core/vector_lower.py](src/core/vector_lower.py)，在模擬前把每個維度 vector head 的 symbolic 條件
  （含 slice 群組與 `take_ref`）**降階**成逐元素的具體 CondTree（Level／Group，無 TakeRef）；元素幾何沿用
  take 模型的 row-major 扁平索引（`row*NUM_COL+col`），單源於既有 N-rail 展開。`timing_sim` 改用降階後的
  tree map 取代 inline `resolve_condition`，純量 `_SimCond` 求值器不變；`timing_export` 的條件箭頭同樣經
  材質化（`_EdgeItems.take_ref` 保留為安全防線、材質化後不會觸發）。使用者看得到全部元素 lane，index 以現有
  Nodes… 勾選對話框篩選／指定。golden：`tests/golden/demo_vector_dim_sim.json`、
  `demo_vector_dim_schemdraw.json`。`tests/test_vector_lower.py`、`tests/test_sim_vector.py`。
  **向量元素顯示名**：`_build_export_lanes` 的 lane `name` 用 `_display_name`，維度向量元素顯示成
  `oBASE[row][col]`（2D 反扁平、row-major、0-based）／`oBASE[i]`（1D），保留 `i`／`o` 方向前綴；
  `lanes_by_port` 的 key 與箭頭路由仍用 `_port_name`（safe 名），故顯示與路由解耦、箭頭索引不變。
- **Draw.io 材質化（已完成，階段F）**：`drawio_cell_export` 的 `_DrawioCond`／`_CondSignalKeys`／
  `_exported_hilo_keys` 改吃 `tree_for_rail` 材質化後的具體 CondTree（兩個 `take_ref` visitor 保留為
  不可達安全網）；移除 `generate_drawio` 的 `assert_backend_no_slices`。維度向量**一律逐元素**畫 cell：
  垂直尺寸改用 `_effective_group_sizes`（向量元素取材質化群組項數、其餘沿用原始群組 → 既有 golden byte 不變）。
  **標籤完整反扁平**：box 標題用 `_elem_display`、hi/lo 條件與匯出紫標用 `_cond_signal_display`，共用
  `core.vector_lower.elem_label`（1D `base[i]`／2D `base[row][col]`，schemdraw `_display_name` 也改用它）；
  `internal_sig` 續當匯出比對基準、寬度計算改用顯示字串。材質化後的巢狀 group 由 `_drawio_normalize` 壓成
  2 層（同 op 併入、單一子 group 提升）。golden：`tests/golden/demo_vector_dim.drawio.xml`
  （既有 `demo.drawio.xml` byte 不變）。`tests/test_drawio_cell.py`、`tests/test_slice.py`、`tests/test_slice_col.py`。
  **匯流排歸約記法**：`vector_lower` 加可選 `take_handler`（預設攤成 N 葉，sim／schemdraw 不受影響）＋
  `take_reduction` 描述器；Draw.io 傳 `_drawio_take_handler`，把 `use=level` 的 **ALL 歸約**（1D／2D row 固定+col All／
  2D 雙 All）收成單一葉 `_ReduceRef`，`_DrawioCond.reduce_ref` 渲染成 `|BASE[N-1:lo]`／`&BASE[row][M-1:lo]`
  （`|`=or、`&`=and，整條用顯式界線 `[N-1:0]`，2D 雙 All 攤成扁平整條）。歸約收成單一 term 後，`use=level` 的
  take 與其他依賴混用已是乾淨 2 層；**剩餘限制**：`use=hi/lo` 的歸約仍攤成閘，與其他依賴混用時可能 3 層，
  `_DrawioCond` 以明確 `NotImplementedError` 擋下。`tests/test_vector_lower.py`（take_reduction）、
  `tests/test_drawio_cell.py`（reduce_ref）、`tests/test_sim_vector.py`（1D 整合）。
- **Internal 組合訊號（已完成）**：新增第三種 `seq_type` = `internal`——純組合 wire，只有 Hi 條件
  （無 Lo／Force／debounce／Power Cell），`has_pseqcell` 只對 `output` 為真，不進模組埠、嚴格 module 內部。
  條件具完整表達力（可引用 input／output 準位或 output 的 Hi／Lo／Force、take 歸約、slice），也可引用另一個
  internal；被引用時 `resolve_dep` 一律退化為 `Level`（如 input）。用途：先把複雜運算式算到 internal，再用
  現有 `&internal` 歸約接進 output。**Verilog**：`wire` 宣告 + 單一 `assign`（原名、無前綴、無 cell/deb）；
  **Sim**：`timing_sim` 每步在收斂迴圈內先以材質化 Hi 樹組合求值（node 序、DAG 迭代間傳播、無 lane）供依賴者讀取；
  **Draw.io**：`_build_internal_block` gate-only block（無 cell、準位形紫色網名，消費端同字串同 cond 樣式）；
  **GUI**：型別 button 第三顆、選 internal 只露 Hi + 維度 + slice；**守門**：`validator` 強制 hi-only（空 Hi／
  非空 Lo/Force 皆錯）、純 internal 組合環由既有 `check_circular_dependency` 擋下，C 產生器與 Excel 匯入以
  `assert_backend_no_internal`／`_parse_nodes` 拋 `NotImplementedError`。`tests/test_internal_type.py`。
- **Draw.io 維度向量收合（已完成，取代上面「一律逐元素畫 cell」）**：維度向量不再每個扁平元素各畫一個 block，
  改為**每個 slice 分支 + else 各一個符號 block**。block 列舉改走 `_block_specs`／`_vector_branch_specs`：head
  （`bit_index==0`）依 `resolve_sliced_condition` 拆成分支，分支條件用 `resolve_condition(sg.cond)`、else 用
  `resolve_condition(head)`——`TakeRef` 葉**不再降階**，與其他後端共用同一條件語意來源。輸出名收合成符號
  `BASE[row]`／`BASE[row][col]` + 範圍後綴（`_branch_display`／`_axis_range_label`，連續 `a..b`、非連續列舉、
  2D 雙軸 `;`、symbolic size）；相依標籤由 `_take_symbol_label` 把 `TakeRef` 渲染成 `base[row]`／`base[k]`／
  `base[row-1]`／`|base[SIZE-1:lo]`／`base[row][col]`／`|base[NR*NC-1:0]`，cond use=hi/lo 用紫色 `base_hi[row]`。
  **純量 byte 不變**：全流程用 `cond_trees=None` 旗標分流（`None` 走舊材質化 `tree_for_rail`、dict 走符號樹），
  `_estimate_block_size`／`_build_cell_block`／`_wire_path_v2` 等皆吃此參數。golden：`demo_vector_dim.drawio.xml`
  重生為 4 個符號 block。`tests/test_slice.py`、`tests/test_slice_col.py`、`tests/test_sim_vector.py`、`tests/test_drawio_cell.py`。
- **Draw.io 標籤寬度／換行（已完成）**：長名不再因寬度不足被折成兩行——單一詞項與左半 lane 標籤改用動態
  `_term_label_w`（短名維持 `LABEL_W=100`、長名 `_snap_grid_up(⌈len×8⌉)`），輸出／網名用 `_out_label_w`；
  輸出名的範圍後綴**主動換到第二行**（`_display_lines` 以 `  (` 切點 + HTML `<br>`，高度 `LABEL_H×行數`）。
  `_merge_lane_label_w`（右半 lane）維持原 120 短基線不動。golden：`demo.drawio.xml` 的長標籤加寬、非 byte 不變。
- **Draw.io internal 版面／顏色／對齊（已完成）**：(1) internal block 集中在所有 output **下方另起格線列**
  （`_block_specs` 把 output／internal 分區、`generate_drawio` 以 `out_rows*n_cols+j` 配 slot）；(2) internal 輸出
  箭頭由紅改**黑**（`_wire_path_v2` 對 internal 用 `STROKE_DEFAULT`）；(3) **同欄垂直對齊**：各欄算 `col_max_left`
  （`_cell_left_region`），cell／末級閘左緣統一到 `cell_x_col = col_x + BLOCK_PAD + col_max_left`，必要時 bump
  `col_widths`；(4) **同列水平對齊**：各列算 `row_cell_dy`（最大 `_cell_y_in_block` 偏移），cell 統一到
  `cell_y_row = row_y + row_cell_dy`；internal 比照 power cell、以**最後一級 gate** 為基準對齊同一欄。
  `tests/test_drawio_cell.py::TestInternalPlacementAndAlignment`（5 支）。
- **循環依賴檢查認 slice／take（已完成）**：維度向量引用自己 base 時，`check_circular_dependency`
  原本一律判成自環（圖是 base[0] 層級、不看 slice／take 索引、且只看 else）——例如 `CPU_PRSNT[row]` 的 else 以
  `take index=0` 引用 `CPU_PRSNT[0]`、而 row 0 另由 slice 管轄時，被誤報「CPU_PRSNT[0] 引用了自己」。
  `_build_dependency_graph` 現在對每個 rail 走 **else（扁平）＋每個 slice 分支**（`_cond_branches`，slice 條件存
  `rail.cond.slices`），而且只對**維度向量的自邊**（target 節點＝src、同 base）用 `_dim_self_ref_is_loop` 判斷：
  以 `core.take_expr` 解析 take，需「本分支管轄的某元素能映回自己」才算自環——同列（`gv_row`／SAME）、ALL 歸約、
  以及 slice 分支內指到本 slice 管轄列的絕對索引 → 自環；被別的 slice 覆蓋的絕對列、跨列 offset（`gv_row-1`）、
  他分支管轄的索引 → 前向引用，不連自邊。scalar 自環與跨 base 環不受影響（`r.group_base` 為 None 直接走舊路）。
  納入 slice 分支後，slice 分支內的自環與跨 base 環也不再漏抓。
  `tests/test_validator.py::TestDimVectorSelfReference`（7 支）。
- **Verilog take 引用 input 維度向量的 bus 名修正（已完成）**：`_VerilogCond.take_ref` 原本一律用
  `internal_sig(base)`（小寫內部線名）當 bus，當被引用的維度向量是 **input** 時會產出未宣告的小寫訊號
  （例：`SINGLE_DIMM_CFG` 由 output 改 input 後，條件出現未定義的 `single_dimm_cfg`，實際埠是 `iSINGLE_DIMM_CFG`）。
  `take_ref` 現在比照 `level()`：`use != level` → `<sig>_<use>`（output 條件線）；`use == level` 時依被引用
  base 的 head rail 型別取 bus——input → 輸入埠 `iXXX`（`_port_name`，大小寫保留）、input+Debounce → `xxx_deb`、
  output/internal → 小寫內部線 `xxx`（`_level_bus` + `head_by_base` 對照）。
  `tests/test_take_ir.py::TestVerilogTakeInputBus`（2 支：無/有 Debounce）。
- **No-cell output（純組合輸出埠，已完成）**：output 加 `cell_enable: bool = True` 旗標（與 input 的
  `deb_enable` 對齊），`has_pseqcell = seq_type == "output" and cell_enable`——單一來源，其餘後端沿用既有
  `has_pseqcell`。關閉 cell 後該 output 走 internal 的組合語意（hi-only、驗證比照 internal、被引用退化為
  level），但**仍是模組 output 埠**：Verilog 產 `wire` + 組合 `assign` 再 `assign oXXX = <組合值>`（向量
  generate-for）；Sim 逐拍組合求值並把值序列收進 `output_values`，WaveDrom／Schemdraw 都納入波形（放寬共用的
  `_build_export_lanes`）、依賴箭頭放寬 `_collect_condition_edge_pending` 的 gate；Draw.io 走 gate-only block
  但以 output 樣式（非紫色）呈現；C／Excel 比照 internal 拋 `NotImplementedError`（`assert_backend_no_internal`
  一併擋）。GUI 在 Timing 區加 **Enable Cell** 開關，關閉→Hi-only 編輯器。`tests/test_no_cell_output.py`（16 支，
  分層：模型→validator→cond_ir→Verilog→Sim→lanes→Draw.io→GUI→守門）。
- **Input Timing 維度 take（已完成）**：1D/2D input 的 Hi／Lo `Signal cond.` 沿用 output 條件列上的 take 編輯器，
  儲存 `hi_take_groups`／`lo_take_groups` 到 `InputWaveSpec` 與 input rail JSON；模擬時以 input bit 的 row/col 座標
  將 TakeRef 材質化，Node 讀準位、Hi/Lo/Force 讀 output 條件，越界依既有 take 規則為 LOW，且仍於下一 T 套用轉態。
  不改 Constant／Custom wave、Schemdraw 箭頭或 Verilog/C；Excel 不支援保存 input take，因此含此設定的匯出明確拒絕。
  測試：`test_gui_take.py::TestInputTakeEditor`、`test_timing_sim.py::TestVectorTakeInInputWaveSpec`、
  `test_timing_scenario_io.py`、`test_config_models.py`、`test_excel_export.py::TestExcelTakeGuard`。
- **Node Editor timing 版面合併（已完成，PySide6）**：移除獨立的 `Timing` 分頁，Node Editor 只剩
  `Properties`／`Conditions` 兩頁。timing 設定併入 `Properties`（`Node Properties` 下方無框容器，避免框中框）：
  input 顯示 `Debounce`、output 顯示 `Power Cell`（`Enable Cell` ＋ `Pulse_Hi/Lo/Force` 下拉，vector 全 bit 共用，
  與 Debounce 一致），internal 整段隱藏。output 的 Enable Cell／pulse 原本只有 Excel 能設，現補上 GUI 控制項。
  input 的 `Signal Timing`（Hi/Lo 模擬激勵）語意上是 input 的條件，移到 `Conditions` 分頁（由新的 `InputWaveEditor`
  承接，與 output 的 Hi/Lo/Force 依型別切換）。另修 input→output→input 切換時 `_build_wave_tabs` 對已被
  `deleteLater` 回收的 `wave_tabs` 呼叫 `removeWidget` 的 `RuntimeError`（守衛改 `is not None` 並在 set_node 重設參照）。
  測試：`tests/test_qt_shell.py`（分頁數、output cell/pulse 編輯與 undo、vector 共用、internal 隱藏、切換重建）。
- **Input 條件 slice（已完成，timing-only）**：1D/2D **dimensioned** input 的 Signal Timing 改用與 output 相同的
  slice 版面（軸選擇＋群組＋索引指派），每組一整份 Hi/Lo `InputWaveSpec`（扁平 `hi_*/lo_*` 即 else 組）。因
  input Signal Timing 是模擬激勵、不進 Verilog，**不影響 golden**，比 output slice 便宜。資料模型
  （[src/core/config_models.py](src/core/config_models.py)）：新 `InputWaveSlice{rows, axis, wave: InputWaveSpec}`，
  切片存 head（bit0）的 `PowerRail.wave_slices`；序列化 `wave_slices` **非空才輸出**（只有 col 才輸出 `axis` 鍵），
  舊檔／無切片 byte 不變。降解（`build_timing_scenario` → `_effective_input_wave_spec`）：有切片時依 bit 的
  row/col 座標命中組、否則落 else（head 扁平）；**無切片維持逐 bit（byte 相容）**。validator：`check_slice_reachability`
  與「axis=col 但非 2D → 報錯」一般化成也讀 `wave_slices`（input 不做 Verilog 迴路檢查）。GUI：`InputWaveEditor`
  對 dimensioned 向量走 slice 版面、組內重用 `InputWaveSideWidget`（Hi/Lo）；**legacy（無維度）向量維持逐 bit
  編輯器**（比照 output 的兩路並存）。遷移：舊逐 bit 設定原樣載入、不自動轉換；Excel 不支援 input slice（與
  output slice 一致只存 JSON/GUI）。載入外部／內嵌 scenario 的次要路徑 `merge_scenario_for_config` 也認 slice：
  只有外部**確實提供**的 input 才覆蓋並寫回 rail，其餘走 slice 解析預設且不寫回（否則 bit0 解析結果會蓋掉 head
  的 else 扁平、攤平 slice）。`tests/test_input_slice.py`（14 支：模型／序列化／降解／scenario 合併／validator）、
  `tests/test_qt_shell.py`（2D col 群組 + 降解 + undo）。
- **條件編輯 GUI 收斂（已完成）**：output／internal／input 條件頁一致——1D 維度的 slice 軸列隱藏（只有 2D 顯示 row／col）；
  Input 條件區改為吃滿剩餘高度（移除尾端 `addStretch`，與 output 同高）；已保存的 Take 設定以訊號名稱 tooltip 標示，
  取代 More 按鈕（編輯器仍屬 vector migration）；移除所有 Up／Down 按鈕，訊號列與群組卡片改整列拖曳（`gui/qt/row_reorder.py`，
  手感同 Node 清單，放開即生效、一步 undo，拖曳只從標籤或空白處啟動、不跨群組）。`tests/test_qt_shell.py`（6 支紅→綠）。
  Hi 標籤對非 Cell 輸出／internal 改名為 Output 另案處理。
- **Input Signal Timing 依 Mode 貼頂（已完成）**：撐滿高度只給 Mode 為 Signal cond. 的分頁；Low／High／Custom 貼頂不留白。
  實作以 `InputWaveEditor._sync_fill` 依目前分頁的 Mode 切換垂直 size policy，分頁上限改為目前分頁高度（`QTabWidget`
  的 sizeHint 會取被隱藏的 Lo 條件區，否則 Hi 仍被撐高）；Mode 變更與分頁切換即時重算。貼頂時以 `AlignTop` 頂對齊，
  避免 box layout 把不撐滿的 Signal Timing 區置中（純量與維度皆然）。`tests/test_qt_shell.py`（5 支紅→綠）。
- **Timing 框與 Node Properties 同寬（已完成）**：Properties 頁的 Debounce／Power Cell 框原本因 `InputTimingEditor`
  內容區左右各 4px 內距，比上方 Node Properties 窄 8px、邊界對不齊。現改為左右不內縮（上下 4px 保留），兩者邊界一致。
  `tests/test_qt_shell.py::test_timing_boxes_share_node_properties_edges`（紅→綠）。
- **Node Editor 標題顯示節點名稱（已完成）**：標題由固定的 `Node Editor` 改為 `Node Editor: <名稱>`，名稱與 Node Properties 的 `Name` 欄位一致
  （向量節點顯示 base 名，不加形狀後綴）。無選取節點時維持 `Node Editor`。標題於切換節點、改名提交、Undo／Redo 與重新整理時更新，
  輸入過程中不逐字變動，被拒絕的改名不影響標題。標題由 `ElidedLabel`（[src/gui/qt/elided_label.py](src/gui/qt/elided_label.py)）顯示：
  超出寬度時尾端省略（…），tooltip 保留完整文字。`tests/test_qt_shell.py::test_node_editor_heading_*`（紅→綠）。
- **Input Conditions 無外框（已完成）**：input 的 Conditions 原本在 `Hi`／`Lo` 分頁外多包一層 `Signal Timing` 框，
  框內又有「Timing simulation only」說明，比 output 多一層。現移除外框與說明文字，分頁直接在頂層並改名 `Hi Cond`／`Lo Cond`
  （與 output 一致），分頁內 Mode 列保留；純量、legacy 向量、dimensioned slice 三條路徑一致。
  `tests/test_qt_shell.py::test_input_conditions_have_no_outer_frame_and_cond_tabs`（3 支參數化，紅→綠）。
  （後續：input 分頁標題再由 `Hi Cond`／`Lo Cond` 簡化為 `Hi`／`Lo`，見下一項。）
- **內層條件分頁改為資料夾式（已完成）**：output 與 input 的 Hi／Lo／Force 分頁原本只靠 Qt 預設樣式與 palette，選中與未選中只差一點點，加上文字同為語意色，看不出目前在哪一頁。現在 `condition_tab_stylesheet(dark)`（`theme.py`）以 QSS 套用資料夾式：選中分頁底色與面板相同（`palette(window)`）、底部無線、與面板接成一體；未選中分頁較矮 5 px（`margin-top`）、底色 `#e8e8e8`（淺色）／`#1a1a1a`（深色，比面板暗；深色的按鈕色 `#303030` 比面板亮，不能直接用 palette）；邊框用 `palette(mid)`。文字仍為語意色（Hi 綠、Lo 紅、Force 琥珀），`color_condition_tabs` 照常設定 `tabTextColor`。樣式在建立分頁與切換主題時套用（與語意色同一處）。外層 `nodeEditorTabs`（`Properties`／`Conditions`）同樣套用（`apply_semantic_colors`，無語意色）。`tests/test_qt_shell.py`：`test_condition_tabs_use_folder_style_per_theme`、`test_input_condition_tabs_use_folder_style_per_theme`、`test_outer_node_tabs_use_folder_style_per_theme`（紅→綠）；既有語意色測試維持綠色。離屏截圖確認淺色與深色的選中接縫與文字顏色。
  （後續：分頁外形改放在整個 app 共用的樣式表，配色換成新色盤，見下一項；測試改為檢查實際畫面的 `test_tabs_use_folder_style_per_theme`。）
- **GUI 外觀改版（已完成，分支 `feat/gui-restyle`）**：只換外觀，元件位置、文字、順序、快捷鍵與對話框流程不變；匯出檔與 `tests/golden/` 零變動。
  - 決定（grilling）：石板灰底＋藍色強調，深淺色各一套；標籤與按鈕用 Fira Sans，標題、節點清單與程式碼預覽用 Fira Code，中文退回微軟正黑體；字型隨程式附上（SIL OFL，約 1.7 MB）。
    後續：使用者看過實際畫面比較（Consolas／Cascadia Mono／JetBrains Mono／IBM Plex Mono／Fira Code）後，等寬字型全部改用 IBM Plex Mono，移除 Fira Code。
  - 放棄 Windows 原生樣式，改用 Fusion＋整個 app 共用的一份樣式表（`gui/qt/stylesheet.py`，顏色取自 `theme.py` 的 `LIGHT`／`DARK`）。原生樣式會自己畫顏色，深色主題下選單列與輸入框讀不到字。
  - Fusion 的下拉清單預設蓋在欄位上，以 `combobox-popup: 0` 維持原本往下展開。
  - 程式碼預覽關閉連字，`<=` 不會畫成 ≤。節點類型改以名稱前的圓點表示；節點 Add 為藍底、所有 Delete 為紅字；預覽狀態為圓角標籤（驗證有誤或失敗時為紅色）。
  - System 主題依 Windows 深淺色選同一套配色，執行中切換也會跟著變；標題列同步。
  - 時序圖預覽墊白底（圖是黑線、透明底，深色主題下原本就看不到波形）；圖本身與匯出檔不變。
  - 依賴列底色只由主題切換重算，移除 `ConditionSectionWidget.changeEvent` 與對應的舊測試 `test_row_stripes_follow_theme_palette`。
  - `tests/test_qt_theme.py`（紅→綠）：文字對比 ≥ 4.5:1、字型與授權檔、連字關閉、圓點顏色、列高、按鈕與狀態標籤顏色、System 即時切換、下拉展開方式；`tests/test_packaging.py` 確認字型與圖示有打包。
- **Condition 分頁保持選擇（已完成）**：切換 Edit group 會讓 Hi／Lo／Force 分頁跳回 `Hi`（input 亦同）。現 output（`ScalarConditionEditor`）與 input（`InputWaveEditor`）各自以 _current_kind／_current_side 連續記錄使用者選的分頁，於 Edit group 切換、row 重新指派、Slice 軸變更與節點切換時還原；
  目標沒有該分頁（internal／未啟用 cell 只有 `Hi`）時暫顯第一個分頁但不覆寫記憶。input 分頁標題同時改為 `Hi`／`Lo`（與 output 一致；Excel 的 `|Hi Cond` 後綴與 use 下拉不受影響）。
  `tests/test_qt_shell.py::test_output_slice_keeps_condition_tab_when_editing_group、`test_output_vector_nodes_share_remembered_condition_tab`、`test_input_slice_keeps_side_tab_when_editing_group`、`test_input_nodes_share_remembered_side_tab`、`test_output_and_input_remember_condition_tabs_independently`（紅→綠）。
- **Condition 分頁標題顏色保持（已完成）**：Hi（綠）／Lo（紅）／Force（琥珀）分頁標題的顏色原本只在選取節點或切換主題時套用，
  切換 Edit group、重新指派 row 等會重建分頁的操作後會掉成一般字色；input 的 Hi／Lo 分頁則從未上色。現於建立分頁時即依目前 palette 上色（	heme.py 的 color_condition_tabs），
  input 分頁同時加上 inputConditionSegments 名稱，切換主題時與 output 一併重新上色。
  	ests/test_qt_shell.py::test_output_condition_tabs_keep_colors_on_group_switch、	est_input_condition_tabs_colored_and_keep_colors_on_group_switch（Light／Dark 參數化）、	est_condition_tab_colors_follow_theme_switch_for_output_and_input（紅→綠）。
- **Schemdraw 預覽以滑鼠為基準縮放（已完成）**：Ctrl＋滾輪改以滑鼠指標為錨點，縮放前後該點的圖片像素維持在滑鼠下方；工具列 −／+ 改以可視區中心為錨點。
  撞到 10%／500% 上限時停在上限並維持錨點；縮小時仍為數字百分比、不自動切回 Fit；每個滾輪事件仍為 ×1.2。
  限制：(1) 錨點只在該軸可捲動時生效；圖片未超出可視區的軸會靠左上對齊，點位隨之移動（Schemdraw 圖通常很寬很矮，垂直方向需放大到超過可視區高度才會捲動）。(2) 靠近左上邊界縮小時，錨點夾在邊緣，不露出空白。
  	ests/test_qt_shell.py::test_ctrl_wheel_keeps_image_point_under_cursor、	est_ctrl_wheel_at_zoom_limit_stops_and_keeps_anchor、	est_toolbar_zoom_keeps_viewport_center（紅→綠）；	est_zoom_out_past_fit_size_stays_numeric_and_does_not_scroll（守門，既有行為）。
- **Input 條件版面對齊 output（已完成）**：input 的 Hi／Lo 分頁原本比 output 內縮 4px（外層 content 邊距），分頁內的
  `InputWaveSideWidget` 又吃 Qt 預設 9px，條件卡片左緣落在 x=25，output 為 x=12。現外層與側邊 layout 邊距皆為 0，
  條件區直接與 output 同層；Mode 列與 wave 輸入框收進子 layout，左右內縮 10px（對齊卡片左緣）、上方 8px，不影響條件區。
  `tests/test_qt_shell.py::test_input_conditions_align_with_output_edges`（純量／dimensioned 各一支，紅→綠）。
- **條件頁切片控制區與 input 同高（已完成）**：output 的 0D／1D／2D 條件頁，切片控制區（Slice axis／Edit group）
  比 input 低 6px。原因是 `ScalarConditionEditor` 在每次 `set_node` 都先加入一個 `_details_host`，切片模式下它是空的
  （高 0），之後 layout 的預設 spacing 6px 就夾在它與控制區之間。現切片路徑隱藏該空 widget，控制區頂端與分頁頂端
  與 input 一致（以 input 為準）；0D 純量路徑不受影響。`tests/test_qt_shell.py::test_output_and_input_conditions_share_top_edge`
  （0D／1D／2D 參數化，1D／2D 紅→綠）。
- **Verilog／C 預覽保留捲動位置（已完成）**：條件編輯會觸發重新渲染，原本 `setPlainText` 會把捲動歸零、回到頂端。
  現在重新渲染時依「行內容」對應：記下最上方可見行與游標／選取的（行內容, 欄位），渲染後找內容相同且最接近的行還原，
  行數變動（例如上方插入幾行）時仍停在同一段程式碼。Schemdraw 圖片預覽不在此範圍。
  `tests/test_qt_shell.py::test_code_view_keeps_top_line_and_selection_when_lines_shift`（紅→綠）。
- **左欄高度收斂（已完成）**：Timing Signals 清單原本固定約 192px，訊號只有 2 個也佔滿，擠壓 Nodes。現改為依訊號數
  動態調整高度，上限 3 列，超過即出現捲軸。Dimensions 與 Timing Signals 的錯誤訊息標籤平常隱藏，有錯誤才顯示，
  省下兩個群組內的空白列，把空間讓給 Nodes。`tests/test_qt_shell.py`（清單高度 1／2／3／5 訊號、錯誤標籤預設隱藏，紅→綠）。
- **Dimensions 殘影（已完成）**：Dimension count 設為 2 後開啟無維度檔，Row／Col 輸入框仍留在畫面上。原因是重繪時
  `takeAt(0)` 取出的是每列的 `QHBoxLayout`（無 widget），舊輸入框無法刪除。現每列改包成一個 `row_host` QWidget，清空時一併刪除。
  `tests/test_qt_shell.py::test_dimension_rows_are_removed_when_count_changes_or_a_file_opens`（紅→綠）。
- **移除批次改類型（已完成）**：Nodes 框底部的「Delete selected／類型下拉／Apply to selected」一列移除（批次改類型不是使用者
  需求，遷移 PySide6 時隨附，且下拉無標籤、預設 Output 易誤觸）。多選刪除改由原本的 Delete 按鈕負責，多選時按鈕文字
  顯示為 Delete selected。`tests/test_qt_shell.py::test_delete_button_becomes_delete_selected_for_multiple_nodes`（紅→綠）。
- **Dimensions 數值框寬度（已完成）**：Max 數值框原本依範圍上限（2147483647）決定寬度，約 204px，太寬。
  後來改為寫死「文字寬度＋36px 餘量」，但字型或 DPI 較大時會比 Qt 的兩位數自然寬度窄而切字。現改為讓 Qt 量測
  兩位數（`Max 99`）的自然寬度（含箭頭與框線）後固定，隨字型與樣式變化。數值範圍仍為 1 到 2147483647。
  `tests/test_qt_shell.py::test_dimension_max_spin_fits_two_digits_at_larger_font`（14pt 下紅→綠）。
- **Dimensions 各列欄位對齊（已完成）**：每列原本是獨立的 `QHBoxLayout`，名稱欄的位置隨該列軸標籤（Row／Col）的寬度浮動，
  字型讓 Col 比 Row 寬時名稱欄錯位。改為 `QGridLayout` 三欄（軸標籤、名稱、Max），同一欄寬度由 Qt 統一，不再依字型量測。
  `tests/test_qt_shell.py::test_dimension_name_fields_align_when_axis_labels_differ_in_width`（Col 標籤加粗放大後仍對齊，舊寫法紅）。
- **移除無效的 splitter 收合設定**：`setCollapsible` 原本在 `addWidget` 之前呼叫，啟動時印出 `Index out of range` 警告，
  且三個面板都沒有生效。已移除，收合行為維持原狀（三欄皆可收合）。
- **Conditions 切片控制區留白（已完成）**：output 與 input 的切片控制區改為「Edit group［else］ Slice axis［Row］」同列靠左
  （1D 隱藏 Slice axis，Edit group 位置不變）。rowX 列原本是 `QHBoxLayout`，標籤與下拉都可伸縮、多餘寬度被標籤吃掉，
  造成標籤與下拉間大片留白；改為 `QGridLayout`（標籤欄自然寬、下拉欄伸縮），各列下拉左緣對齊、緊接標籤。
  `tests/test_qt_shell.py::test_slice_controls_put_edit_group_first_and_hug_row_selectors`（1D／2D × output／input 四支，紅→綠）。
- **Slice 區塊移到 Properties 最下方（已完成）**：Properties 順序改為 `Node Properties` → `Debounce／Power Cell` → `Slice`。Slice 只隨維度出現，
  Timing 區塊依節點型別（input Debounce、output Power Cell、internal 隱藏）變高度，原本 Slice 夾在中間會讓 Timing 位置跟著跳。
  現在 Node Properties 與 Timing 位置穩定；Slice 位置仍會隨 Timing 高度變動（接受，不為它預留最大高度）。internal 有維度時 Slice 緊接 Node Properties。
  `tests/test_qt_shell.py::test_slice_block_sits_below_timing_on_properties`（output／input，紅→綠）、`test_internal_vector_slice_follows_node_properties_directly`。
- **Power Cell 的 FORCE 參數進 GUI（已完成）**：PSEQCELL 的 `FORCE`（`force_val`，Force 時輸出 0=Low、1=High）原本只能經 Excel「FORCE Value」欄或 JSON 設定。
  現在 Power Cell grid 最下列新增 `FORCE` 下拉（`outputForceValue`，選項 `0 (Low)`／`1 (High)`），與 Pulse 下拉同欄，只在 Enable Cell 勾選時顯示，向量全 bit 共用並可 undo。
  `tests/test_qt_shell.py::test_output_cell_force_value_row_aligns_and_edits_all_bits`（紅→綠）。
- **Power Cell 的 Pulse／CYCLE 三列對齊（已完成）**：原本三列各自是 `QHBoxLayout`，下拉框用 `stretch` 吃剩餘寬度，`CYCLE_FORCE` 標籤比 `CYCLE_HI`／`CYCLE_LO` 長，
  造成 Force 的下拉框窄 36px。現改為同一張 `QGridLayout`（欄：Pulse 標籤、下拉框、CYCLE 標籤、數字框），欄寬由三列共用，下拉框寬度與 CYCLE 標籤 x 一致。
  Input Debounce 不動（已是 `QFormLayout` 對齊）。`tests/test_qt_shell.py::test_output_cell_pulse_rows_align_columns`（紅→綠）。
- **Output Power Cell 的 CYCLE_HI／LO／FORCE 進 GUI（已完成）**：原本只能經 Excel 匯入或 JSON 設定（預設 8／4／2），GUI 只有 Pulse 下拉。
  現在 Power Cell 每個 Pulse_xx 列右側加上同列的 `CYCLE_xx` 數字框（`outputCycleHi`／`outputCycleLo`／`outputCycleForce`），
  只在 Enable Cell 勾選時顯示，向量全 bit 共用並可 undo，下限 0。Input Debounce 的 CYCLE 框維持原範圍不變。
  `tests/test_qt_shell.py::test_output_cell_cycle_fields_sit_beside_pulses_and_share_vector`（紅→綠）。
- **Node Properties 的 Row／Col 與欄位同寬（已完成）**：Row／Col 列原本是放進單一列的 `QHBoxLayout`，標籤與下拉框佔滿整列，
  下拉框左緣比 Name／Dimension 多出標籤寬度、寬度不一致。現改為直接 `form.addRow("Row", selector)`，標籤留在標籤欄，下拉框與其他欄位同左緣同寬。
  同批將 `Dimension count` 標籤改為 `Dimension`（Node Properties 與全域 Dimensions 區塊）。Row／Col 列以 `takeRow` 取出後 `deleteLater`，
  避免在 selector 自己的 signal 內被立即刪除。`tests/test_qt_shell.py::test_node_dimension_rows_align_with_property_fields`（紅→綠）。
- **Slice 指派移到 Properties、每個群組一個 Conditions 分頁（已完成）**：原本 Conditions 頁頂端的「Edit group／Slice axis／rowX 指派」控制區
  移到 Properties 頁新的 `Slice` 區塊（[src/gui/qt/slice_assignment.py](src/gui/qt/slice_assignment.py)，output／internal／input 共用）；
  節點編輯器最上層改為 `Properties` 加上動態的 Conditions 分頁：無群組時單一 `Conditions`，有群組時每群組一個
  （`Conditions A (row 0-2,5)`、`Conditions else (col 1-2)`，else 最後），分頁內維持原本的 Hi／Lo／Force（input 為 Hi／Lo）。「Edit group」下拉移除。
  `ScalarConditionEditor`／`InputWaveEditor` 改為隱藏的頁面擁有者（`pages`、`select_page`），由 `main_window._show_condition_editors` 依群組數增減 `node_tabs`。
  換節點時的停留規則（`_conditions_slot`）：在 Properties 就留在 Properties；在群組分頁則停同序號群組、沒有就停 else；else 記為 else 而非序號。
  2D 的 Slice axis 在 Properties，1D 隱藏。切軸清空群組、群組失去全部索引即消失，皆可 Undo。Hi／Lo／Force 分頁選擇跨群組同步。
  純模型邏輯（索引→群組重新指派、區間壓縮、標題）在 [src/core/slice_assign.py](src/core/slice_assign.py)。
  **模型、JSON、後端、validator 不變，golden 零變動。** `tests/test_slice_assign.py`、`tests/test_qt_shell.py`
  （分頁標題／群組消失／input col 軸、停留規則、Properties 區塊顯示、Slice 區塊版面、含群組的頂端對齊；原 Edit group 相關測試改寫）。
  取代上方「Condition 分頁保持選擇」「Conditions 切片控制區留白」中的 Edit group 控制區描述。
- **Schemdraw 拖曳平移（已完成）**：放大後圖片超出預覽可視範圍時，左鍵按住拖曳即可水平／垂直平移（內容 1:1 跟隨滑鼠、
  放開即停），游標在可平移時為手形、拖曳中為抓握手形；圖片完整顯示（Fit）或中鍵拖曳時無作用。重新渲染不主動重設捲動位置。
  僅影響預覽視窗，不影響匯出與 config。`tests/test_qt_shell.py`（左鍵平移、中鍵／Fit 不作用、游標、重新渲染保留捲動位置，紅→綠）。
- **Schemdraw 箭頭去重不再吃掉「同名不同讀法」（已完成）**：依賴項去重原本只比名稱、第一個贏，同一條件裡同一個 rail
  若被讀兩次（例如 `A`〔use=lo，A 的 Lo 條件〕AND `~A`〔use=self，A 的準位〕），第二項被當成重複丟掉，圖上少一條
  `A→B` 的箭頭（實例：`x15pseq.json` 的 `oVCCVNN_EN[0]` Lo 只畫到 `iVAUX_RDY`，缺 `oAUX_PWRGOOD[0]@48`）。
  現在去重鍵為 `(name, cond_kind)`：讀法不同保留兩條，讀法相同仍只留第一個。只動 `timing_export._condition_items`，
  `tests/golden/` 零變動。`tests/test_schemdraw_export.py::test_same_rail_read_as_level_and_as_lo_condition_keeps_both_arrows`（紅→綠）。
- **Schemdraw 每一次轉態都有箭頭（已完成）**：條件箭頭原本只對每個訊號「第一次上升（Hi）」與「第一次下降（Lo）」配對，
  波形有多次 H→L／L→H 時（模擬與圖本來就會畫出），第二輪起的因果沒有箭頭。現在輸出的每一次上升／下降都配一組箭頭，
  來源取該依賴項在該步之前（含同步）最近一次的對應方向轉態；找不到就不畫。Hi 對應上升、Lo 對應下降、Force 不畫，Nodes… 與箭頭種類篩選照舊。
  取捨：`A AND B` 中一直維持高的 A，其箭頭會從它最近一次上升畫到每次輸出轉態，較長但邏輯上正確；若依賴項在輸出第一次轉態之前就轉態多次，
  來源改為最近一次（原為第一次）。只改 `timing_export`（`_transition_steps`、`_dep_trigger_step(by=…)`、`_collect_condition_edge_pending`），
  單次轉態的設計、`tests/golden/` 與 `x15pseq.json`（385 條）零變動。
  `tests/test_schemdraw_export.py::test_every_transition_of_a_signal_gets_its_arrow`、
  `tests/test_timing_export_edges.py::test_dep_trigger_step_picks_latest_transition_not_after_the_limit`（紅→綠）。
- **Schemdraw 預覽 Nodes… 的 Apply 生效（已完成）**：`Apply` 按鈕的角色是 `ApplyRole`，`QDialogButtonBox` 不會發出 `accepted`，
  原本的 `_select_nodes` 只在 Accepted 時套用，所以按 Apply 沒有任何效果（對話框又沒有 OK，只能 Cancel 丟掉變更）。
  現在 `Apply` 直接連接 `clicked`，把目前勾選（訊號與 Hi／Lo／Both 箭頭）回報給 `_apply_node_options` 並重新渲染，對話框保持開啟；
  `Cancel`／關閉不回報，放棄上次 Apply 之後的變更。`tests/test_qt_shell.py`（Apply 回報並保持開啟、Cancel 放棄，紅→綠）。
- **Schemdraw 預覽的訊號選擇在開啟專案時重設（已完成）**：箭頭種類（Hi／Lo／Both）也一併重設為 Both；`Nodes...` 的訊號選擇原本只存在記憶體中，切換專案時會沿用上一個專案的勾選。
  現在 `open_project` 載入新設定後呼叫 `PreviewPanel.reset_node_selection()`，回到全部顯示。只在開啟專案時重設，編輯與存檔不會清掉選擇。
  `tests/test_qt_shell.py::test_opening_another_project_resets_schemdraw_node_selection`（紅→綠）。
- **Schemdraw 預覽的 Nodes… 改為非模態（已完成）**：原本 `exec()` 是應用程式模態，對話框開著時整個主視窗（含預覽的縮放／平移）都不能操作。
  現在用 `show()`，對話框開著時預覽仍可縮放、平移、Fit、Refresh、切換 Language／Font。再次按 `Nodes...` 只把已開的對話框拉到前面，不開第二個。
  為避免訊號清單過時，對話框開著時暫停節點編輯：左欄節點清單與 Dimension／Pulse 編輯、中間節點編輯器、`Edit` 選單（Undo／Redo／Add Node／Delete）、
  Validation 清單、預覽的 `steps`／`hscale` 都停用，狀態列顯示提示；Delete 鍵在暫停期間不刪節點。`File`、`View` 與預覽圖維持可用。
  對話框關閉（Apply 之後照舊保持開啟，Cancel 或關閉即結束）後全部解除；`開新專案` 與關閉主視窗會先關閉對話框（等同 Cancel）。
  `tests/test_qt_shell.py`（非模態、singleton、鎖定與解除、Delete 鍵防護、開新專案／關閉主視窗自動關閉，紅→綠；拿掉 Delete 防護時失敗）。
- **Schemdraw Nodes… 向量分組（已完成）**：原本每個元素（`base[i]`）各佔一列，看不出哪些屬於同一訊號。現在向量訊號各成一個群組：
  群組 checkbox 與訊號名和元素同一行：1 維 `[] VOUT  [] row0  [] row1…`，checkbox 控制整組；2 維每個 row 一行，行首是訊號名與 checkbox，後接 `row*` 文字與該行的 `col*` checkbox，行首 checkbox 只控制該行。2 維不另加整個訊號的全選（用 `All`／逐行）。
  清單改為一張格狀表（欄 0 checkbox、欄 1 名稱、欄 2 `row*`、欄 3 起元素），所有群組與純量共用欄位，同一欄會對齊；名稱欄寬度取最長名稱，完整顯示。
  純量的 checkbox 與群組 checkbox 同欄，名稱接在名稱欄（不加 `[type]` 前綴，與向量一致）。點名稱等同點 checkbox，Shift+點名稱為範圍選取。
  群組 checkbox 為 tristate（全選打勾、部分半選、全未選空白），點擊時未全選就全選、已全選就全取消。
  一行太長時水平捲動，不換行。純量維持一列一個。
  搜尋不再隱藏元素，符合者以底色標示；Shift 範圍（跨群組，沿用扁平順序）、群組首列、`All`／`None` 只作用於符合搜尋的元素。
  搜尋後沒有符合元素的群組，首列停用。`tests/test_qt_shell.py`（群組結構、2 維列排版、tristate 與全選／全取消、搜尋只標示、
  群組與 Shift 只作用於符合者、空群組停用；紅→綠；拿掉 Shift 的搜尋過濾時失敗）。
- **Schemdraw 箭頭依來源訊號上色（已完成）**：原本所有箭頭都是預設藍色，同一輸出有多個依賴時（如 `A_Hi = B & C`）分不出 B→A 與 C→A。
  現在每條箭頭依「來源 lane」取色：固定 16 色調色盤（`_EDGE_PALETTE`，白底可辨、避開淺黃與格線灰），依 `config.rails` 中
  input／output 的順序取色、超過 16 個來源時循環。同一來源訊號在整張圖（所有目標、Hi／Lo）同色；顏色與 Nodes… 的 lane 篩選無關，
  隱藏其他訊號不會讓顏色重排。邊字串為 `[來源:step]-~>[目標:step]{#rrggbb}`（Schemdraw 原生 `{color}` 語法），
  `_SCHEMDRAW_EDGE_RE` 同步接受 `{…}`，往回指時間的檢查不受影響。一律開啟、不加開關、不區分 Hi／Lo、不加圖例；
  只影響 Schemdraw（WaveDrom／Draw.io 不變）。黃金輸出：`demo_schemdraw.json`（65 條）與 `demo_vector_dim_schemdraw.json`（4 條）
  僅多了顏色後綴，端點、順序與其他欄位零變動。`tests/test_schemdraw_export.py`（不同來源不同色、同來源跨輸出同色、
  篩選不改色、16 色不重複且循環、顏色實際出現在 SVG、帶顏色的邊仍被往回檢查看見；紅→綠；還原正規式與改用 lane 順序取色時各自失敗）。
- **Verilog／C 預覽重新渲染保留水平捲動（已完成）**：條件調整後重新渲染，原本只保留垂直捲軸；`setPlainText` 會把水平捲軸
  歸零，`setTextCursor` 又會捲到游標欄位（游標常在行首），畫面就跳回最左邊。現在重新渲染前記錄水平捲軸值，最後還原，
  新文字變窄時由 Qt 夾在最右可捲範圍。`tests/test_qt_shell.py`（Verilog／C 參數化、變窄夾住，紅→綠）。
- **Verilog genvar 集中宣告（已完成）**：genvar 原本散在 `Design` 區段（sequenced 維度 vector 的 `iHi/iLo` generate-for 前）
  與 Internal Combinational Signals 區段（internal 維度 vector），現統一移到 `Internal Signal Declare` 區段最後
  （PSEQCELL 條件 wire 之後、`Task Define` 之前），頂格、與前面的 wire 之間隔一空行。同一軸只宣告一次（row／col 由
  sequenced 與 internal 維度共同決定）。`tests/test_internal_type.py::test_verilog_genvar_declared_last_in_internal_signal_section`
  （紅→綠）。黃金輸出不受影響（goldens 無 genvar 或不含此排列）。
- **Schemdraw 向量依 slice 合併 lane（已完成）**：原本每個向量元素各一條 lane、各自畫箭頭，圖上看不出 slice 結構。現在同一 slice 群組（含 else；無 slice 的向量視為只有一個 else 群組）內，只有**波形與箭頭（來源／目標 lane 與 step）都相同**的元素才合併成一條 lane，否則分開。命名：1 維 `oOUT[0-1]`，2 維 `oOUT[0-1][0-3]`（兩維範圍都列出）；單一元素仍為 `oOUT[2]`。成員無法組成完整矩形的 2 維群組不合併。合併後 lane 取群組內第一個成員（rails 順序）的顏色；合併後箭頭依 `(來源 lane, 來源 step, 目標 lane, 目標 step)` 去重。純量不變；僅 Schemdraw，WaveDrom／Draw.io／Verilog／C 不動。
  Nodes… 同步改為一列一個勾選單位（`schemdraw_selection_rows` 產生）：純量一列，向量每個 slice 群組一列（else 也是一列，列名如 `OUT  A (row 0-2)`、`OUT  else (row 3)`）；移除元素級與 2 維逐行 checkbox。勾選列即勾選其所有成員；搜尋符合任一成員即標示該列、不符合的列停用；Shift 範圍、All／None 只作用於符合的列。取代上方「Schemdraw Nodes… 向量分組」中的元素級與 2 維逐行描述。golden：`tests/golden/demo_vector_dim_schemdraw.json`（BUS／OUT 各 row 合併為 `[0-1]`，箭頭 4 條→1 條）。
  `tests/test_schemdraw_export.py`（相同元素合併、波形或箭頭不同則分開、slice 邊界分開、2 維命名、合併 lane 取首成員色、無消費者的 input 元素合併、列結構）、`tests/test_sim_vector.py`（顯示名）、`tests/test_qt_shell.py`（列結構、搜尋標示、All／None、Shift 範圍、列停用）。紅→綠。
- **Schemdraw 箭頭穿過 internal（已完成）**：internal 沒有 lane，依賴 internal 的箭頭原本找不到來源，`DDR_PWROK[0][0]` 之類的條件箭頭因此缺少 `iDDR_PCAMP_I[0]` 等來源。現在箭頭穿過 internal，指向真正造成該次轉態的 input／output：`SimResult.level_trace` 記錄每步組合求值的準位，internal 翻轉時（取輸出步之前最近一次）沿條件樹往上找，條件式中**在同一步轉態**的成員（input／output 準位、或其他 rail 的 Hi/Lo 條件往下展開）都算來源，internal 成員遞迴。採結構式、不做反事實重算（已與使用者確認）：冗餘成員若同步轉態也會畫，例如 `N = (S&A)|(S&A&P)` 且 A、P 同步上升時兩者都畫；來源極性不納入判斷。箭頭種類依輸出方向（上升 Hi／下降 Lo），Hi/Lo 篩選照舊，隱藏來源（未勾選於 Nodes…）不畫且不改道。WaveDrom／Draw.io／Verilog／C 不受影響（`through_internal` 預設 False）。`tests/test_schemdraw_export.py`：`test_arrow_through_internal_matches_the_direct_arrow`、`test_only_the_input_that_flips_an_internal_gets_the_arrow`、`test_every_input_in_the_condition_that_moves_at_the_flip_gets_the_arrow`、`test_hidden_source_draws_no_arrow_through_internal`（紅→綠）。`x15pseq.json`：lane 80、箭頭 266 → 268，`oDDR_PWROK[0][0]` step 18 新增 `iDDR_PCAMP_I[0][0]`（step 17）箭頭。
- **Schemdraw 訊號名稱跟隨箭頭色（已完成）**：預覽與匯出的訊號名稱（左右兩側）原本全部黑色（左側是 Schemdraw 的單一 `namecolor`），看不出哪個名稱對應哪些箭頭。現在每條 input／output lane 的名稱色 = 它的來源色（與它發出的箭頭同一張表，`lane["namecolor"]`），沒有箭頭的 lane 也上色；左側名稱在 `from_json` 建構後依 lane 顏色覆寫。合併 lane 取首成員色。16 色循環，重複接受。`tests/test_schemdraw_export.py`：`test_every_input_and_output_lane_carries_a_name_color`、`test_arrow_color_equals_its_source_lane_name_color`、`test_name_labels_on_both_sides_use_the_lane_name_color`（紅→綠）。golden：`demo_schemdraw.json`、`demo_vector_dim_schemdraw.json` 各只新增 `namecolor` 欄位（共 32 行新增、0 行刪除），箭頭與 lane 順序不變。WaveDrom／Draw.io／Verilog／C 不受影響。
- **Schemdraw Nodes… 改為逐 row 勾選（已完成）**：原本一個 slice 群組一列，只有一個 slice 的向量無法只看 row 0（例如 CPU0）。現在一個訊號一行：純量 `[] name`；向量（1D／2D）`[] name [] row0 [] row1 …`。名稱勾選框全選／全取消，只勾部分 row 時為部分勾選（點擊：未勾／部分 → 全勾，全勾 → 全取消）；row 勾選框管第一維的一個索引（1D 一個元素、2D 該 row 的所有 col，不提供個別 col）。各向量的 row 勾選框依欄對齊（所有 row0 同一欄、row1 同一欄…），清單過寬時水平捲動（名稱欄不固定）。slice 不再是勾選單位（仍決定 lane 合併與命名）；只顯示部分成員時 lane 以實際顯示的成員命名（如 `oOUT[0]`）。搜尋改比對圖上顯示的元素名（2D 為 `BUS[1][0]`，原本比對扁平 rail 名 `BUS[3]`）與類型；row 內任一元素符合即可用，不符合者停用；All／None 只動符合者（Shift 範圍已於下方「釘選表頭」移除）。底部計數以元素為單位。取代上方「Schemdraw Nodes… 改為每個 slice 群組一列」的版面描述。`tests/test_schemdraw_export.py`（`schemdraw_selection_rows` 純量／1D／2D／slice 不分筆）、`tests/test_qt_shell.py`（名稱與 row 勾選、三態、2D、欄對齊、水平捲動、搜尋、All／None、Shift、計數）。紅→綠。匯出邏輯與 golden 不變。
- **Schemdraw 顏色依可見 lane 取色（已完成）**：原本顏色依 `config.rails` 中所有 input／output 的位置 `% 16` 取色，與篩選無關，但向量會佔連續多個位置：關掉 row1 後，row0 只剩同奇偶的位置，16 元素向量（8 × 2 row）的 row0 更全部落在同一色位，清單出現重複色。現在改為依最終可見 lane 的順序取色（`_EDGE_PALETTE[i % 16]`），隱藏 row 不會在色盤留下空檔；箭頭與名稱仍同色（同一張 `color_of_lane`）。取代上方「Schemdraw 訊號名稱跟隨箭頭色」與「Schemdraw 箭頭依來源上色」的取色規則。取捨（已確認）：勾選 row 會改變顏色，全部顯示時顏色也隨 lane 順序而變。`tests/test_schemdraw_export.py`：`test_arrow_color_follows_the_visible_lane_order`（取代舊的「不隨篩選改變」）、`test_hiding_a_lane_leaves_no_gap_in_the_name_palette`（紅→綠）。golden：`demo_vector_dim_schemdraw.json` 三條 lane 的 `namecolor` 變動（箭頭、lane 順序不變），已逐項審閱後更新；`demo_schemdraw.json` 不變。
- **Schemdraw 合併修正：base 納入類別、箭頭依類別比較、Nodes… 欄寬（已完成）**：(1) 合併鍵原本沒有向量 base，兩個同 slice、同波形、箭頭相同的不同向量會被併成一條，另一條整條消失（測試 `A`、`B` 的 `iB` 遺失）；起始類別改為 `(base, slice, 波形)`。(2) 箭頭比較改為對方所屬的「類別」而非名稱，以 partition refinement 反覆細分至穩定（`_refined_merge_classes`），讓來源名稱不同但實際一樣的向量能合併；`x15pseq.json` lane 132 → 80、箭頭 375 → 229。取捨（已確認接受）：合併後的箭頭不再逐元素對應，例如 `IN[0..2]` 各自驅動 `OUT[1..3]` 的不同元素，會合併成 `iIN[0-2] → oOUT[1-3]`；取代上方 4f809f3 條目中「箭頭簽章含對方名字」的描述。(3) Nodes… 第 0 欄（checkbox）不伸縮、第 1 欄（名稱）吃剩餘寬度，checkbox 與名稱之間不再留白（原本 checkbox 欄被平分到約 149 px）。`tests/test_schemdraw_export.py`（`test_inputs_merge_when_the_outputs_they_drive_merge`、`test_vectors_of_different_bases_never_merge_into_one_lane`、`test_same_wave_one_to_one_arrows_merge_by_class`，取代舊的 `test_same_wave_but_different_arrow_sources_stay_separate_lanes`）、`tests/test_qt_shell.py`（`test_checkbox_sits_right_next_to_its_name`）。突變：箭頭改回名稱比較時，兩支合併測試失敗。
- **Schemdraw Nodes… 釘選表頭、移除 Shift 範圍（已完成）**：清單上方加一列表頭 `[] All [] row0 [] row1 …`（釘在捲動區外，水平捲動同步、欄位與清單對齊）。All 框控制所有名稱框（含純量）；`rowN` 框控制所有「有該 row」的向量的 rowN（純量不受影響）；點 `All` 文字等同點其框。表頭遵守搜尋：只作用於符合的訊號／row，三態只依符合單位計算並在搜尋變更時重算，無符合單位時停用。既有 All／None 按鈕保留。Nodes… 完全移除 Shift 範圍選取（名稱標籤與名稱框、anchor、提示文字），名稱框改為一般三態 `QCheckBox`（不再用 `LinkedBitCheckBox`），Shift+點擊等同單擊。`tests/test_qt_shell.py`：表頭結構、釘選於捲動區外、All／rowN 控制、三態、搜尋過濾、無符合時停用、點 All 文字、欄對齊、水平捲動同步、Shift+點擊等同單擊（紅→綠；拿掉表頭欄寬同步時對齊與捲動測試失敗）。匯出邏輯與 golden 不變。
- **Always on top 改為右上角圖示鈕（已完成）**：原本是 `Workspace` 工具列上的文字勾選項（偏左）。現改為選單列最右端
  （`QMenuBar` corner widget）的圖示切換鈕 `PinButton`（[src/gui/qt/pin_button.py](src/gui/qt/pin_button.py)），
  只有圖示、滑鼠停留顯示提示 "Always on top"。圖示用 📌 文字符號繪成兩張：未釘選＝橫放且淡化、已釘選＝正放完整，
  啟用時按鈕呈按下狀態（強調色底）。工具列不再保留該項；狀態仍不寫入 `GuiSettings`（每次啟動預設關閉）。
  `tests/test_qt_shell.py`（位置與圖示鈕、旗標切換與兩態圖示不同，紅→綠）。
- **Always on top 切換不閃爍且保留最大化（已完成）**：原本 `setWindowFlag` 加 `show()` 會隱藏並重建原生視窗（量測到
  Hide、WinIdChange、Show，且開啟時失去焦點）。改用 `windowHandle().setFlag` 雖不閃，但會清掉原生最大化狀態（Win32
  `IsZoomed` 變 False，外觀像最大化、按鈕與還原行為卻不對）。最終改為 Win32 `SetWindowPos(HWND_TOPMOST／HWND_NOTOPMOST,
  SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE)`（[src/gui/qt/pin_button.py](src/gui/qt/pin_button.py) `set_native_topmost`）：
  只改 Z 順序，不改樣式、不重建視窗、保留最大化、不搶焦點。尚未建立原生視窗時只設 Widget 旗標。置頂以 Win32
  `WS_EX_TOPMOST` 判斷（Qt 的 `windowFlags()` 不反映）。  `tests/test_qt_shell.py`（無閃爍事件、未顯示時不顯示視窗、
  真實 Windows 子程序驗證最大化保留與置頂切換，紅→綠）。
- **Take 數值框寬度與標籤（已完成）**：Take 的 n／m 數值框原本沒有固定寬度，依 32 位元範圍撐開（約 256px）。現與
  Dimensions Max 相同，寬度固定為 Qt 量測的兩位數自然寬度（共用 [src/gui/qt/spin_width.py](src/gui/qt/spin_width.py)），
  數值範圍不變；output 與 input 條件區共用同一元件，兩者皆生效。標籤依取法形狀顯示：偏移欄位（n 於 row 偏移類形狀、
  m 於 row偏移+col偏移）改為 `row offset`／`col offset`，其餘保留形狀的中文說明（如「索引」「下界」「欄索引」「col下界」）。
  核心 `core/take_rules.py` 不變。`tests/test_qt_shell.py`（14pt 下寬度落在兩位數與完整範圍之間、標籤隨形狀切換，紅→綠）。
- **Node 清單顯示維度形狀（已完成）**：PySide6 遷移（`84e7f18`）時，Node 清單改為 `[N bits]`，丟失 Tk 版的形狀資訊。
  現還原為與 Tk 版相同的 `vector_shape_label`：2 維 `VIN  [2×4]`、1 維 `VOUT  [×3]`，無法由 dim_params 還原時退回 `[×N]`。
  只改 Node 清單的後綴，其他位置不變。`tests/test_qt_shell.py::test_node_list_shows_vector_shape_like_tk_version`（紅→綠）。
- **Take 全 AND/OR 上下界（已完成）**：All 軸（1D 全 AND/OR 的 row、2D 全 col）原本只有下界，現下界 `lower` 與上界 `upper` 皆可調。
  產出 `|oneDim[upper : lower]`、`|bus[base*C + upper : base*C + lower]`；上界缺省＝不限上界（符號式 `NUM_ROW-1`／`NUM_COL-1`），
  GUI 上最右端（Max-1）同樣記為不限上界、不寫 `upper` 鍵。JSON 鍵改名 `lo` → `lower`、新增 `upper`；舊鍵 `lo` 不再靜默當作 0，
  `take_from_dict`／`take_to_form` 拋 ValueError，驗證器報錯並阻擋匯出（Q13 a）；本機的 `powerseq.json`（已列入 `.gitignore`，不進版控）已遷移。
  Python 端 `Take.lo` 改為 `Take.lower` 並新增 `Take.upper`；validator `check_take_lower_bounds` 改名為 `check_take_bounds`。
  驗證：`0 <= lower <= upper < Max`（`upper == lower` 允許），上下界只允許 All 形狀；row 範圍只允許 1 維來源、col 範圍只允許 2 維來源；越界報錯、不靜默夾值。
  GUI：All 形狀顯示「上界［spin］—滑桿—下界［spin］」（2D col 為 row 偏移［n］ col上界［spin］—滑桿—col下界［spin］）。滑桿鏡射：
  最左端＝不限上界（上界把手在左）、最右端＝0（下界把手在右）。新元件
  [src/gui/qt/dual_range_slider.py](src/gui/qt/dual_range_slider.py)（無外部相依）：Max ≤ 100 一格一值；Max > 100 等比映射到 100 格，
  精確值由數值框輸入。鍵盤跟畫面方向：←／↑ 增加數值、→／↓ 減少數值、PageUp／PageDown 十格、Home 到最左、End 到最右（皆受另一把手限制）；
  Tab 依畫面順序先上界、再下界（Shift+Tab 反向）。拖動一次寫入上下界（一步 undo），上界不小於下界。
  input／output 條件區共用：`ConditionSectionWidget` 接收 `parameters` 以取得各維度 Max。Draw.io 的 `_take_symbol_label` 同步使用上下界
  （上界缺省仍為符號 `NUM_ROW-1`，既有輸出不變）。黃金輸出未變。
  `row=All 且 col=All` 的 2D 歸約無法表達 col 範圍（會輸出整條 bus），validator 報錯並阻擋匯出，不默默輸出錯誤邏輯；
  GUI 無法產生此組合（2D row 只能是偏移形狀），僅手改 JSON 會遇到。
  **已知缺口（未處理）**：Excel 匯出仍不寫出 output 條件的 take（僅阻擋 input take），為既有缺口，本次未擴充 Excel。
  `tests/test_take_expr.py::TestUpperBound`、`tests/test_take_rules.py::TestUpperBoundRules`、`tests/test_vector_lower.py`、
  `tests/test_validator.py::TestTakeUpperBound`／`TestOldLowerKeyRejected`／`TestAllRowWithColRangeRejected`、`tests/test_drawio_cell.py`、`tests/test_dual_range_slider.py`、
  `tests/test_qt_shell.py`（上下界控制、滑桿寫入、非 All 形狀隱藏、大 Max 映射，紅→綠）。
- **Take 排板對齊（已完成，分支 `feat/take-layout-align`）**：取法列跨列時欄位位置不一致（隱藏元件讓 Qt 把剩餘寬度分給標籤與下拉，數值框被推到右側）。
  現改為固定區段 S1、S2、滑桿、S3：S1／S2 不用時保留寬度、S3 不用時不佔空間，剩餘寬度留在列尾。下拉寬度取所有形狀中最寬者（`QFontMetrics` 執行時量測，各列一致）；
  區段標籤寬度取該區段所有可能文字中最寬者；Take 列高固定；統一間距常數 `TAKE_GAP = 6`。Take 標籤移除，下拉 tooltip 第一行為 `Take`、第二行說明形狀語意。
  取法名稱與欄位標籤統一英文（`core/take_rules.py` 的 label 與 needs 同步改英文，形狀與 n／m／upper 語意不變）。名稱列順序改為 名稱 → 取法下拉 → Inv → Delete。
  依賴列以交替底色區分（偶數 Base、奇數 AlternateBase，每個群組卡片重新起算，依賴區塊之間不留間隔（區塊放在 spacing 為 0 的子版面，交替底色直接相接；卡片內其他列與群組之間的間距不變），主題切換時重算）。
  `tests/test_qt_shell.py` 新增跨列幾何測試（同區段 x 位置一致、寬度與列高一致）、英文標籤、tooltip、名稱列順序、交替底色與主題切換（紅→綠）。黃金輸出未變。
  後續修正：從 Dark 切回 Light 時依賴列仍是黑底。原因是分頁重設樣式表時 Qt 會還原條件列原本的 palette，蓋掉剛算好的底色；
  現在切換主題時，交替底色改在樣式表套用之後最後重算（`QtMainWindow._recolor`）。`test_row_stripes_follow_the_theme_selector`（紅→綠）。
- **後續**：§4.4 slice 的兩者軸（row＋col 巢狀）與區段選擇器（前 k 個／指定 k／其餘）；
  §3.6.2 自由運算式逃生口（part 已可用 internal 組合訊號＋現有歸約手動達成）；把 C／excel 的
  `take_ref`／slice 佔位換成具體材質化（可重用 `core/vector_lower.py`）；Draw.io `use=hi/lo` 歸約與其他依賴
  混用的 3 層巢狀閘渲染。
- **Vector 參照語意重構（已完成，分支 `feat/take-upper-bound`）**：依賴改存 base 名、由取法決定引用哪個元素；沒有維度的向量與元素名引用退場。分步落地，每步一個本地 commit，`ci.bat` 全綠後才提交，未推送、未開 PR。
  - 第 1–4 步：純量 owner 的固定索引不再崩潰（`952fe70`）；2D 固定索引形狀 `ABS_2D` 與越界報錯（`f20fb5a`）；`default_take` 依 owner 維度決定預設形狀（`4bcb896`）；依賴改存 base 名 `VOUT`，`rail_index` 指向 head、新增 `check_vector_base_refs`（`5f60f0f`）。
  - 第 5 步：一次性遷移 `core/vector_ref_migration.py` 與 `scripts/migrate_vector_refs.py`（dry-run 預設、`--write` 才寫、寫回前比對 Verilog assign 行，`c8f0bff`）。
  - 第 6 步：嚴格載入，沒有維度的向量載入即報錯；元素名引用與無 Take 的 base 引用改為驗證錯誤（`a883e9b`）。
  - 第 7 步：移除 `VectorNode`、GUI legacy 逐 bit 選擇器與 linked 編輯、Node 清單 Legacy width 分支、Verilog 無維度分支；Excel 匯入 Width/Bits 大於 1 報錯（Width 1 仍為純量）；測試夾具統一為 `tests/vector_fixtures.py`（`c675227`）。
  - 第 8 步：純量 owner 可設定對向量依賴的取法（1 維 `ABS_ROW`、2 維 `ABS_2D`），不再整列隱藏（`e20be78`）；Step 6 起另可選 All（見下）。
  - 第 9 步：Excel 匯出含向量的專案由匯出閘門阻擋，比照 input take 的既有先例；純量專案匯出不受影響；Excel 範本與模組本身未修改（`6afdfbb`）。
  - 第 10 步：文件同步（README、ROADMAP、`doc/FUTURE.md`、`project-standards`）。
  - 補充（第 10 步之後）：純量 input 依賴向量的固定索引 Take 在時序模擬仍被擋（`scalar input cannot use vector take`），導致 Schemdraw 無法預覽遷移後的舊檔；已改為純量 input 不需座標，固定索引照常求值（`83d04f0`）。
  **刻意的行為變更（需遷移，見 README「舊檔相容」）**：無維度向量拒絕載入；元素名引用（`VOUT[0]`）拒絕；Width 1 視為純量；Excel 匯入向量報錯、匯出含向量被阻擋。Excel 向量的後續待辦見 `doc/FUTURE.md`「Excel 向量與 take 支援」。
  **已知缺口**：C 與 Excel 仍不寫 output 條件的 take（既有缺口）；`row=All 且 col=All` 的 2D 歸約無法表達 col 範圍（已由驗證器擋下）。
  `tests/test_vector_ref_migration.py`、`tests/test_vector_strict_load.py`、`tests/test_vector_base_dep.py`、`tests/test_vector_generators.py`、`tests/test_excel_vector.py`、`tests/test_excel_export.py::TestExcelVectorExportGate`、`tests/test_qt_shell.py::test_scalar_owner_take_dropdown_offers_only_fixed_index`。

## 進行中（C generator 補齊：internal／no-cell／take／slice／2D）

目標：C 後端補齊目前被 `NotImplementedError` 擋下的四類（internal、no-cell output、output 條件 slice、take），並讓維度向量（1D／2D）的條件以 runtime `for` 迴圈輸出。原分三步落地（Step 4：2D 改為 `[row][col]`、Step 5：`xxx_Init()` 向量改用 `for`，為後續追加）；每步一個本地 commit，`ci.bat` 全綠才提交，**不 push、不開 PR**。

**已定案的決策（grilling 結論）**

| 項目 | 決定 |
|---|---|
| 範圍 | internal（含 vector internal）、no-cell output、output slice（row／col）、take（維度 take、純量 ABS take）、2D 維度。不動：input debounce 的 C 寫法、Excel（仍擋 internal／向量）、input timing-only wave slice。 |
| 條件形狀 | 維度向量的條件改為 runtime `for` 迴圈（取代原本「逐元素展開」）。這**推翻**先前「條件刻意不做 `for`」的決策（見上方「C vector 甲案」「C vector handle 迴圈化」中的 per-bit 不迴圈段落）。 |
| 每 bit 條件 | 維度向量一律以 head（bit0）條件為準，與 Verilog／Sim／Draw.io 及 `tree_for_rail` 一致。非 head bit 自己寫的條件不再生效（`_vector_config()` 的 bit1 force 即屬此類）。 |
| 寫入順序 | internal 與 output 條件一律依 `config.rails` 順序寫入，**不做拓撲排序**。後寫的 rail 被讀取時，讀到的是上一拍的值，比 Verilog 慢一拍；屬預期行為，不報錯、不多遍（見「已知差異」）。 |
| 準位讀取 | 引用 output／input 準位仍讀 GPIO（`oemgpio_DI_Get`）；引用 internal 讀 struct 成員（vector：`var.<base>[i]`）；被引用的 no-cell output 退化為準位（GPIO 讀回）。 |
| no-cell output 驅動 | 每拍依 Hi 條件驅動腳位，不經 pwrcell、無 struct 成員、不做邊緣偵測。純量：`if (cond) oemgpio_DO_High(MACRO); else oemgpio_DO_Low(MACRO);`；vector：GPIO 表 + `for`。 |
| internal 的 C 表示 | struct 內 `UINT8 name;`（vector：`UINT8 name[N];`），只有 Hi 條件，賦值為 Hi 條件的渲染結果。 |
| 越界 take（Q15 c） | 不加 C runtime helper。validator 精準報錯：只對「分支實際管轄且索引越界」的元素報錯。`pipeline/export.py` 的 validate 閘會擋下**所有後端**的匯出，因此這是跨後端行為變更：Verilog／Sim／Draw.io 原本輸出的 `x`／0 改為無法匯出。需更新既有測試（例：`tests/test_take_ir.py::_cfg_1d_ref1d_ripple` 沒有 slice 覆蓋 row 0，會被擋下，斷言改寫）。 |
| 不可達 slice（Q16 a） | 在代表 N 下不可達的 slice 群組不產生 C 程式碼，與 Verilog 行為一致。`check_slice_reachability` 的警告維持現況，不改為錯誤。 |
| 驗證（Q6） | 本機沒有 C 編譯器，不做「編譯並執行」。改用：黃金檔；一致性測試（C 的逐元素條件字串，與同一棵材質化樹經 `_CCond` 渲染的結果相同）；把 C 的 `NotImplementedError` 守門測試改為正向測試。 |
| 文件 | README 第 17、22、37、45–46 行的 C 限制說明同步更新。`doc/FUTURE.md` 工作區不存在，原本記在那裡的「C 條件賦值迴圈化」待辦改記於本段。 |

**已知差異（刻意保留，不另處理）**

- 同拍內後寫的 rail 被先讀取時，C 讀到上一拍的值，比 Verilog 慢一拍。範圍：群組內、群組間、internal 互相引用、internal 讀取 output 的 `use=hi/lo`。
- no-cell output 的腳位在條件區塊之後才驅動，因此其他 rail 讀取它的準位（`oemgpio_DI_Get(NC)`）時讀到的是上一拍的驅動結果。同屬此類。
- 越界 take 在 Step 2 後不再產生輸出（validator 擋下），不再有 `x`／0 的分歧。
- `pwrcell.h` 宣告的 `pwrcell_handle` 比 `pwrcell.c` 的實作多一個 `t_force` 參數，是既有不一致，本段不處理。

**Step 1：internal + no-cell output + 維度向量迴圈化（已完成）**

落地結果：
- internal：struct 成員 `UINT8 name;`（向量 `UINT8 name[N];`），條件賦值依 rails 順序；引用 internal 讀 `var.<name>`（`_CCond.level`）。
- no-cell output：條件區塊之後以 `if (...) oemgpio_DO_High(MACRO); else oemgpio_DO_Low(MACRO);` 驅動；向量走 GPIO 表 + `for`。GPIO 表改由所有 output 群組產生（含 no-cell）。
- 維度向量：條件以 head（bit0）為準，整組 `for (UINT8 i = 0; i < N; i++)` 輸出；非 head bit 的條件不生效（`demo_vector.c` 的 bit1 force 因此消失，見 golden diff：兩行條件改為迴圈、`vout[1].force` 由 `(oemgpio_DI_Get(EN))` 變為 `0`）。（Step 6 起 1D 迴圈變數改為 `r`）
- 測試調整（非為綠燈而改基準）：`tests/test_vector_generators.py::test_per_bit_conditions_indexed` → `test_condition_loop_uses_head_for_all_bits`（逐 bit 斷言改為迴圈斷言）；`tests/test_param_generators.py` 的 `vout[3]` 斷言改為 `i < 6` 迴圈上界。兩者皆因舊的逐 bit 展開已取消。
- 守門翻轉：`test_internal_type.py::test_c_generator_emits_internal`、`test_no_cell_output.py::test_c_generator_emits_no_cell_output`。新增 `tests/test_c_generator_signals.py`（internal、no-cell、向量迴圈、一致性）。
- 待確認：no-cell 純量 DO 的 `oemgpio_DO_High(MACRO)` 單一 macro 形式與 Q4 一致，但 repo 內沒有韌體的 `_user.h`，無法對照；firmware 參考檔 `src/reference/pwrcell.c` 的 `oemgpio_DO_High(port, pin)` 是兩參數形式。若韌體實際不同，需改寫這一行。

- `_CCond.level`：引用 internal 時讀 `var.<name>`（vector：`var.<base>[i]`），不讀 GPIO。
- internal：struct 成員 + 條件賦值，依 rails 順序。
- no-cell output：驅動語句（見上表），不進 struct、不進 pwrcell 初始化與 handle；vector 的 GPIO 表需涵蓋 no-cell output 群組。
- 維度向量（含 `demo_vector`）：條件改為 `for (UINT8 i = 0; i < N; i++)`，以 head 條件為準；2D 以 `row = i / M`、`col = i % M` 還原 gv（row-major）（Step 4 起 2D 改為巢狀 `r`／`c` 迴圈；Step 6 起 1D 也用 `r`）。
- 黃金檔：`demo.c` 必須 byte-identical。`demo_vector.c` 重生，並逐行說明：(a) 宣告與 static initializer 不變；(b) 條件賦值改為迴圈；(c) bit1 的 force 條件消失（head 為準）。
- 守門：移除 `assert_backend_no_internal` 對 C 的呼叫。`assert_backend_no_slices` 與 take 守門在 Step 2、3 才移除。
- 測試：`tests/test_internal_type.py`、`tests/test_no_cell_output.py` 內 C 守門測試改為正向；新增 internal／no-cell 的 C golden fixture；新增「依 rails 順序、不排序」的 reversed-order 測試；新增一致性測試。

**Step 2：take（維度 take、純量 ABS take）**

已決定（grilling）：
- ALL 歸約（全 row AND/OR、全 col AND/OR）在 C 以 **static 輔助函式**實作（例如 `pwrseq_reduce_and(base, n)`），條件賦值只呼叫它，不在賦值處展開內層迴圈。
- `tests/test_take_ir.py::_cfg_1d_ref1d_ripple` 改為斷言「被 validator 擋下」，並另加一個有 slice 覆蓋 row 0 的合法版本，保留 Verilog 斷言。

落地結果：
- `_CCond.take_ref`：單一元素（Same／Specific）→ internal 讀 `var.base[idx]`；output／input 準位讀 GPIO 參考表 `base_gpio[idx]`（`oemgpio_DI_Get(port, pin)`）；hi／lo／force 讀 `var.base[idx].<use>.condition`。2 維索引為 row-major `row*NC + col`，row／col 由迴圈的 `i` 推出（`(i / NC)`、`(i % NC)`）。（Step 4 起改為 `[row][col]` 下標，由迴圈的 `r`／`c` 直接帶入。）
- All 歸約：`pwrseq_<op>_<base>_<use>(start, n)` static 輔助函式，只在用到時於 mainLoop 之前輸出，同名只輸出一次。2 維 row 單點 + col All 為同一列內的連續窗（`start = row*NC + lower`）。（Step 4 起 2 維改為矩形視窗 `(row_start, row_n, col_start, col_n)`；Step 6 起 1 維改為 `(row_start, row_n)`。）All row + 逐 col（跨步）仍不支援，報 ValueError。
- 移除 `take_ref` 的 `NotImplementedError`；`generate_c` 不再因 take 守門（`assert_backend_no_slices` 保留到 Step 3）。
- GPIO 參考表改為涵蓋 output 與 input 的 vector 群組（input 元素讀準位需要表）。既有 golden 皆無 input vector，零變動。
- validator：新增 `check_take_element_bounds`，經 `validate()` 作為所有後端匯出的閘。逐元素依 slice 分支（命中則該分支，否則 else）檢查 Same／Specific 的 gv 相對式索引；出界時報錯並指出元素、條件、被引用 base 與索引。同一越界索引只報第一個元素，避免刷屏。固定索引（純數字）仍由 `check_take_bounds` 負責；純量 owner 沒有 genvar，不在此檢查。
- 跨後端行為變動（逐處說明）：Verilog／Sim／Draw.io 對「未被 slice 覆蓋的越界 gv 相對式」原本輸出 `x`／0，現改為 validator 擋下匯出。受影響的既有測試：`tests/test_take_ir.py` 的 ripple（改為 `row0_covered` 參數：未覆蓋版斷言被擋下，覆蓋版保留 Verilog 斷言）；`tests/test_vector_base_dep.py` 兩處（ripple 的 `-1` 改為合法的同索引 take；自環 ripple 改為精確斷言「不算循環、唯一錯誤為 row 0 越界」）。
- 守門翻轉：`tests/test_take_ir.py::TestPlaceholderBackendsRaise` 的 C 佔位測試移除，改由 `tests/test_c_generator_take.py` 正向覆蓋。
- 測試：新增 `tests/test_c_generator_take.py`（單一元素、ALL 輔助函式、2 維幾何、純量 gv 相對式拒絕，以及與 `materialize_take` 的一致性）與 `tests/test_take_element_bounds.py`（逐元素越界、slice 覆蓋、2 維 col 偏移、純量 owner 不受影響、validate 閘）。
- 黃金檔：零變動（`demo.c`、`demo_vector.c` 與其他 golden 皆 byte 相同）。
- 已知限制：gv 相對式（`gv_row-1`）在無 slice 覆蓋邊界時必定被擋下，因此 C 的相對式在 Step 3 有 slice 後才有合法案例可驗證。Step 2 的 C 測試以 ABS、ALL 與 2 維偏移為主。Input timing take 的越界維持既有「LOW」語意，不在 validator 範圍。
- 待確認（同 Step 1）：`oemgpio_DI_Get(port, pin)` 與 `oemgpio_DO_High(port, pin)` 的兩參數形式，需與韌體的 `_user.h` 對照（repo 內沒有該檔）。

**Step 3：output 條件 slice（row／col）**

- C：slice 群組以 `if / else if / else` 鏈包住條件賦值（依 row 或 col 判斷），else 為扁平條件。
- 不可達 slice 不輸出（Q16 a）。
- 移除 `assert_backend_no_slices` 對 C 的呼叫。
- 測試：`tests/test_slice.py`、`tests/test_slice_col.py` 內的 C 守門測試改為正向；新增 C slice golden 與一致性測試。

落地結果（Step 3 已完成）：
- `_slice_branches`：每個 slice 群組的 C 述詞（row 用 `row_c`、col 用 `col_c`，如 `i == 0 || i == 2`、`(i % 4) == 0`；Step 4 起 2 維為 `r == k`／`c == k`；Step 6 起 1 維為 `r == k`），三個 kind 共用同一組述詞；else 扁平條件恆在最後。
- `_emit_branches`：只剩 else（無可達 slice）→ 與不切片相同的扁平輸出；否則 `if / else if / else` 鏈，每個分支內含該 kind 的全部賦值。適用於 output cell（scalar／vector）、internal（scalar／vector）與 no-cell output（scalar／vector）。
- 不可達：代表 N 下 `k >= 維度大小` 的索引從述詞去掉，全部不可達的群組整段不輸出（測試以「與不切片的輸出位元組相同」鎖定）。
- 守門移除：`generate_c` 不再呼叫 `assert_backend_no_slices`；`cond_ir.py` 內已無呼叫者的 `assert_backend_no_slices` 與 Step 1 遺留的 `assert_backend_no_internal` 一併刪除。
- 測試：`tests/test_slice.py`、`tests/test_slice_col.py` 的 C 守門測試改為正向（row 鏈、col 鏈）；新增 `tests/test_c_generator_slice.py`（鏈結構、三行賦值、多列 OR、不可達與部分可達、internal／no-cell 向量、2 維 row／col 軸、以及與 `branch_source` 的逐元素一致性）。
- golden：新增 `tests/golden/demo_vector_dim.c`（2×2 向量 + row0 slice + 2D All-col OR take），逐行審查：BUS 的 slice 鏈 `if ((i / 2) == 0)` 與 else 扁平條件；OUT 的 else 引用 `pwrseq_or_bus_level(0*2, 2)`，與 Step 2 的 take 語意一致。既有 `demo.c`、`demo_vector.c` 等 golden 零變動。（Step 4 已重新產生，見下。）
- 已知：`0*2` 為未折疊的常數索引算式，語意正確，僅為可讀性；未改（Step 4 的矩形視窗改為 `(0, 1, 0, NC)`，此寫法已消失）。
- 待確認（同 Step 1、2）：韌體 `oemgpio_DI_Get(port, pin)`／`oemgpio_DO_High(port, pin)` 兩參數形式需與 `_user.h` 對照。

**Step 4：2D 向量改為 `[row][col]`（已完成）**

動機：C 端原把 2D 向量攤平成 1 維陣列（`base[NR*NC]`、索引 `row*NC+col`、迴圈用 `i`）。改為與模型一致的 `[row][col]` 二維陣列。**這推翻了上方「已知差異」中曾刻意保留的「2D 維持攤平 1 維陣列」決策。**

已決定（grilling）：
- 只改維度為 2 的向量；1D 與純量維持現狀。2D 的結構成員、static 初始化、`pwrcell_Init`、`pwrcell_handle`、GPIO 表、條件迴圈、no-cell 驅動、take 讀取、slice 述詞全部改成 `[row][col]`。
- 陣列大小與迴圈上限取 `dim_params` 的參數名：2D `pwrcell_t base[NR][NC]`、`r < NR`、`c < NC`；1D 一併改成 `base[N]`、`i < N`（不再展開成數字）。
- GPIO 巨集名維持流水號（`BUS_0_PORT…`，定義在韌體 `_user.h`），只把表排成 row-major 二維，一個 row 一行。
- 2D 用巢狀 `for (UINT8 r…) for (UINT8 c…)`；slice 與 take 直接用 `r`、`c`（`if (r == 0)`、`[r-1][c]`）。1D 迴圈變數維持 `i`（Step 6 改為 `r`）。
- All 歸約輔助函式：1D 維持 `(start, n)`（Step 6 改為 `(row_start, row_n)`）；2D 改為矩形視窗 `(row_start, row_n, col_start, col_n)`，內部 `[r][c]` 巢狀迴圈。視窗的起點與個數維持數字，只有「整條軸」的個數用參數名（例：`pwrseq_or_bus_level(r, 1, 0, NC)`）。
- 「All row 搭配單一 col」（跨步歸約）維持 C 報錯：這個限制是跨後端的（`take_expr`、validator、`take_rules`、Verilog 都拒絕），只放寬 C 會造成後端分歧，不在本步範圍。
- 不考慮相容性：直接取代舊的攤平輸出。

落地結果：
- `c_generator.py`：新增 `_dims`、`_subscript`、`_loop_axes`、`_emit_loop`；`_c_member(rail, params)` 以 `unflatten` 取得 `[row][col]` 下標；`_decl_name` 取 `dim_params`；`_elem_read` 改吃下標串；`_reduce_helper_lines` 依維度輸出 1D／2D 版本；`_CCond.take_ref` 單一元素直接 `[row][col]`、All 歸約走矩形視窗；`_loop_renderer` 2D 以 `r`／`c` 代入 gv。移除不再使用的 `_wrap`、`_enclosed`（原供 `row*M + col` 扁平索引算式使用）。
- 測試：新增 `tests/test_c_generator_2d.py`（宣告、static 初始化、Init、GPIO 二維表、巢狀迴圈、internal／no-cell、直接引用、take 與 1D／2D 混用）；`test_c_generator_take.py`（矩形視窗簽名與內部下標、一致性測試改解析多個下標與四個視窗參數）、`test_c_generator_slice.py`／`test_slice_col.py`（`r == k`／`c == k`）、`test_c_generator_signals.py`／`test_vector_generators.py`（`[N]`、`i < N`）、`test_param_generators.py`（`vout[NUM_CPU][NUM_CPU_MEM]`；原斷言「不引用 `#define` 符號」是甲案時的決定，此步刻意改為使用參數名）。
- golden：只重新產生 `demo_vector.c`（`[2]` → `[N]`、迴圈上限 `2` → `N`，其餘不變）與 `demo_vector_dim.c`（`[NR][NC]`、`.bus[r][c]`、巢狀迴圈、二維 GPIO 表、`if (r == 0)`、`pwrseq_or_bus_level(0, 1, 0, NC)`、矩形視窗輔助函式）；逐行審查 diff，皆為上述預期變動。`demo.c` 與其他 golden 零變動。
- 待確認（同 Step 1～3）：韌體 `oemgpio_DI_Get(port, pin)`／`oemgpio_DO_High(port, pin)` 兩參數形式，以及 `static const pwrseq_gpio_ref_t base_gpio[NR][NC]` 這類寫法，皆無法在 repo 內對照韌體與編譯器驗證（沒有 `_user.h`、本機沒有 C 編譯器）。

**Step 5：`xxx_Init()` 的向量改用 `for`（已完成）**

已決定（grilling）：
- 只把向量群組的 `pwrcell_Init` 收成迴圈，純量維持逐行。1D `for (UINT8 i = 0; i < N; i++)`（Step 6 改為 `r`），2D 巢狀 `for (r < NR) for (c < NC)`（大小用參數名），單一陳述式不加大括號，與 `pwrcell_handle` 的迴圈一致。
- 迴圈放在該群組第一個元素原本出現的位置（依 rails 順序）；`pwrcell_Init` 只把 `hi/lo/force` 的 `condition`、`permit`、`cnt` 歸零，各元素彼此獨立，順序不影響結果。
- 純量行的對齊只依純量成員名長度，不再被 `bus[0][1]` 這類向量元素名撐寬。
- static 初始化區塊維持逐元素列出：designated initializer 無法用迴圈表達，也不引入 GNU 的 `[0 ... N-1]` 範圍擴充（非標準 C）；`cycle`／`polar` 也不搬進 `Init`。
- internal 與 no-cell output 本來就不進 `Init`，不受影響。

落地結果：
- `generate_c` 的 Init 區塊：純量逐行，向量群組以 `_loop_axes`／`_emit_loop(braces=False)` 輸出（沿用 Step 4 的迴圈工具）。
- 測試：`tests/test_vector_generators.py::test_indexed_init_calls` → `test_init_uses_for_loop_for_vector`；`tests/test_c_generator_2d.py` 的 Init 測試改為巢狀迴圈，並新增「純量／向量混用時迴圈位置與純量對齊」測試。
- golden：只重新產生 `demo_vector.c`（2 行 → 迴圈）與 `demo_vector_dim.c`（8 行 → 2 個巢狀迴圈），diff 逐行審查，僅 `Init` 區塊變動；`demo.c` 與其他 golden 零變動。

**Step 6：1D 迴圈變數改 `r`；純量引用向量支援 All（已完成）**

已決定（grilling）：
- 所有 1D 的 C 迴圈一律 `for (UINT8 r = 0; r < <維度參數名>; r++)`：條件、`pwrcell_handle`、`xxx_Init()`、no-cell 驅動。下標 `[r]`、相對索引 `[r-1]`、slice 述詞 `r == k`。2D 維持 `r`／`c`。
- 1D All 歸約輔助函式簽名統一為 `(UINT8 row_start, UINT8 row_n)`，迴圈變數 `r`、下標 `[row_start + r]`（不再有 `start`／`n`／`k`）。
- 純量 owner（output 與 input 的 Signal cond. 共用同一個取法編輯器）引用 1D 向量：下拉為 Absolute／All AND／All OR（沿用 Lower 欄位與 Upper 滑桿）；引用 2D 向量：Absolute row+col／Abs row + all col OR／Abs row + all col AND（欄位 Row index、Col lower、Col upper）。**不做**整個陣列的 All AND／OR；相對偏移形狀因純量沒有 gv 繼續隱藏。
- 新增 `take_rules.ABS_ALLCOL_OR`／`ABS_ALLCOL_AND`，存檔格式沿用現有 take 字典，不改 schema；只給純量 owner，有維度的 owner 清單不變。`take_to_form` 對「固定 row + All col」回傳新形狀（原本會被誤判成 `ROWOFF_ALLCOL_*` 且 row 偏移被讀成 0）。

事實查證：後端（validator、Verilog、C、Draw.io、Schemdraw 文件、output／input 時序模擬）本來就支援純量 owner 搭配 All，缺口只在 `take_forms`／GUI 下拉；All 的上下界與固定 row 越界檢查原本就由 `check_take_bounds` 涵蓋。

落地結果：
- `c_generator.py`：`_loop_axes` 1D 改 `r`、`_loop_renderer` 1D `row_c="r"`、1D 歸約 helper 改 `(row_start, row_n)`。
- `take_rules.py`：新增兩個形狀（欄位、上界、`form_to_take`／`take_to_form`）；純量 owner 的 `take_forms` 擴充。`condition_editor.py`：`_TAKE_LAYOUT`、`_FORM_HELP`、`_COL_ALL_FORMS` 補新形狀。
- 測試：`test_take_rules.py`（純量清單、欄位標籤、往返、上界）、`test_qt_shell.py`（純量 owner 1D／2D 下拉與寫回）、`test_c_generator_take.py`（純量 + 固定 row + All col 的視窗呼叫與欄界）；C 相關測試改斷言 `r`。
- golden：只重新產生 `demo_vector.c`（`i` → `r`，逐行審查僅此變動）；`demo_vector_dim.c`、`demo.c` 與其他 golden 零變動。

**C generator 補齊（Step 1–6）全部完成。**

**每步驗證**

先紅測試 → 最小實作 → `ci.bat` 全綠 → golden 差異逐處說明（Step 1 只允許 `demo_vector.c` 變動；`demo.c` 與其他 golden 零變動；Step 2 的跨後端越界行為變動逐處說明）→ README／ROADMAP 同步 → 本地 commit（分支 `feat/node-editor-title`；不 push、不開 PR）。

**Step 7：改 `#define` 即可調整維度大小（已完成）**

動機：static 初始化與 GPIO 表逐元素列出（Step 5 的決定），改 `#define` 不會跟著變，無法不重新匯出就調整。

先做過一版「陣列維持匯出大小（`<參數>_MAX`）、只讓迴圈跟著 `<參數>`」，使用者認為 `_MAX` 多餘且初始化／GPIO 表仍未引用參數，push 前改為下述做法（**推翻** Step 5「static 初始化維持逐元素列出」）。

已決定（grilling）：
- 陣列宣告、static 初始化、GPIO 表、迴圈都引用維度參數；不另外做錯誤檢查。
- 只支援調小。展開巨集只產生到匯出時的大小（`codegen/c_size_macros.py`）；同一家族的巨集由各參數共用，所以把較小的參數調大到不超過較大者時，不保證編譯失敗。
- 2 維腳位依目前的 col 大小重新編號（`row*col_size + col`），`_user.h` 要一起改；條件直接寫元素名依匯出時的 row／col 解讀，改走 GPIO 表。
- 超出目前大小的讀取為 0（腳位與 struct 成員）；範圍歸約只算目前大小（沒有元素時 OR＝0、AND＝1）；固定 row 超出時整個視窗結果為 0。
- 只改 C 後端；`pwrcell.h` 不變；沒有維度參數的向量與純量輸出不變。
- 版面：結構宣告的型別、名稱、`[大小]` 各佔一欄；GPIO 表的表名、`[大小]`、`=`、`};` 對齊；展開巨集的內容從同一欄開始。

落地結果：
- 初始化整組一行（`PWRSEQ_CELLS`／`PWRSEQ_REPEAT`，整組共用 head 的 cycle／polar）；GPIO 表用 `PWRSEQ_PINS`／`PWRSEQ_GRID`。前置處理器不能算 `row*NC+c`，故每個 (row, col 大小) 各有一個 `PWRSEQ_ROW<r>_<nc>`。
- `_CCond._guarded` 對可能超出大小的讀取加範圍條件（固定索引、`gv_row+k`、直接寫元素名、迴圈上限與被引用陣列用不同參數）。
- 一併修掉既有錯誤（獨立 commit）：Step 6 的 1D 歸約 helper 迴圈已從 `row_start` 起算，下標卻寫 `[row_start + r]`，起點大於 0 時讀超出陣列；改為 `[r]`。
- 測試：新增 `tests/test_c_generator_resize.py`，以 `pcpp`（新增開發相依）展開產出的 `.c`，檢查各種大小的初值個數與腳位名。
- golden：`demo_vector.c`、`demo_vector_dim.c` 重新產生（巨集區塊、初始化、GPIO 表、歸約迴圈上限），逐行審查；`demo.c` 零變動。
- 未驗證：本機沒有 C 編譯器，`pcpp` 只驗證巨集展開；型別與語法需以韌體工具鏈在原大小與調小後各編一次。

**Step 8：腳位改單一 token 寫法（已完成）**

動機：Nuvoton M2354 韌體可用 `#define o_X PB9` 直接讀寫腳位，不需要 `_PORT`／`_BIT` 兩個定義。

已決定（grilling）：
- 直接取代舊的 port／pin 寫法，不做匯出選項（**推翻**前面各步的 `oemgpio_*(port, pin)`、`_PORT`／`_BIT`、`pwrseq_gpio_ref_t`；舊版從 git 取回）。
- 腳位名依類型加前綴：output → `o_`、input → `i_`，internal 沒有腳位；名稱已帶同樣前綴不重複（`core.naming.pin_macro`）。
- 直接讀寫（`i_X`、`o_X = 1;`、`*base_gpio[r]`）；GPIO 表是 `volatile uint32_t* const`。
- `src/reference/pwrcell.c`／`.h` 的 `pwrcell_handle` 改收一個 `volatile uint32_t* pin`，並移除 `.h` 多出的 `t_force`（原本與 `.c` 不一致）。
- `UINT8`、`m_oemsys_*`、struct 成員與表名不變；Verilog／Draw.io／Excel／模擬不變。

落地結果：
- 新增撞名檢查：兩個訊號產生同一個腳位名時擋下匯出（`check_generated_identifier_collisions`）。
- 測試：新增 `tests/test_c_generator_pins.py`。golden：三個 `.c` 重新產生（腳位讀寫、指標表、移除 typedef），其他 golden 零變動。
- 未驗證：本機沒有 C 編譯器，也沒有韌體端的 `pwrcell.c`（repo 內只有參考版）；需以韌體工具鏈實際編譯。

**Step 9：2 維腳位名改 `base_row_col`（已完成）**

- 2 維向量的腳位名由流水號 `o_BASE_k` 改為 `o_BASE_row_col`（**推翻** Step 4「維持流水號」與 Step 7「依 col 大小重新編號」）；調小任一維都不用改腳位定義。1 維與純量不變。
- 展開巨集：每列改呼叫 `PWRSEQ_ROW(nc, base, row)`，取代原本每個 (row, col 大小) 各一個的 `PWRSEQ_ROW<r>_<nc>`。
- 撞名檢查用同一個命名規則（`core.vector_lower.rail_pin_macro`）。改小會重新編號的警告註解移除。
- golden：只有 `demo_vector_dim.c` 變動（展開巨集、移除警告註解）。

**Step 10：匯出 C 時產生同名 `.h` 腳位定義檔（已完成）**

已決定（grilling）：
- `.h` 只放腳位定義（Output／Input 兩區、依節點順序），維度 `#define` 與函式宣告不放；`.c` 在 `_user.h` 之後 include 它。
- 未填的定義值**留空**（使用者決定；不用 `TODO_` 佔位），靠編譯錯誤提醒。
- 空定義在 `(!i_A & i_B)` 會變 `(! & i_B)`（合法 C、恆 0），所以 `.c` 的純量腳位讀取一律加括號 `(i_A)`。
- 重新匯出只補不改；註解掉的定義視為已處理；刪掉的訊號定義保留。C 預覽只顯示 `.c`。

落地結果：
- `codegen.generate_c_header`（公開介面新增，純函式）；讀寫檔在 `pipeline.export`，以 bytes + `surrogateescape` 保留使用者的編碼與換行。
- 測試：新增 `tests/test_c_header.py`。golden：三個 `.c` 多一行 include、純量讀取多一層括號。
- 未驗證：本機沒有 C 編譯器，空定義「一定編不過」是依 C 語法推論，只以 `pcpp` 確認展開結果。
- 後續：使用者要在其他檔案呼叫 `_Init`／ISR／`_mainLoop`，`.h` 加上函式宣告（**推翻**上面「函式宣告不放」）；重新匯出同樣只補缺的。

**Step 11：cycle／polar 改由 `_Init()` 傳入（已完成）**

動機：使用者不需要在宣告時建立初值，一律在 `_Init()` 初始化，產出的 C 較簡潔。

已決定：
- `pwrcell_Init(info, cycle_hi, cycle_lo, polar)`；`pwrcell_t` 的 `cycle`、`polar` 不再是 `const`（**推翻** Step 7「`pwrcell.h` 不變」與 static 初始化區塊）。取捨：失去 `const` 保護，且 `_Init()` 必須在 `_mainLoop()` 之前呼叫。
- 結構變數只宣告；`PWRSEQ_CELL`／`CELLS`／`REPEAT` 巨集移除，GPIO 表的巨集不變。
- `_Init()` 純量逐行；vector 依第一維併成一個迴圈，2 維在內層依第二維再分（**推翻** Step 6「迴圈放在該群組第一個元素原本出現的位置」；各 cell 獨立，順序不影響結果）。

落地結果：
- 測試：新增 `tests/test_c_generator_init.py`。golden：三個 `.c` 重新產生（移除初值區塊與巨集、`pwrcell_Init` 帶參數、同維迴圈合併），其他 golden 零變動。
- 韌體端的 `pwrcell.c`／`.h` 要跟著 `src/reference/` 更新。
- 未驗證：本機沒有 C 編譯器，需以韌體工具鏈實際編譯。

**Step 12：`.h` 版面比照 `pwrcell.h`（已完成）**

- 新建的 `.h` 分成 Include File（`#include "_user.h"`）、Definitions（腳位，內含 `// Output Pins`／`// Input Pins`）、Function Declaration。
- 只調版面：維度 `#define` 與 `typedef struct` 仍留在 `.c`（使用者決定；`.h` 重新匯出只補缺項，型別放在 `.h` 會無法跟著訊號更新）。
- 既有的 `.h` 不改寫版面；要新版面需刪掉後重新匯出（已填的腳位值要自己搬）。
- `src/reference/pwrcell.c`／`.h` 的分隔線改為 `//////`（使用者修改）。

**Step 13：重新匯出補上舊 `.h` 缺少的區塊（已完成）**

- 舊版面的 `.h` 在重新匯出時插入缺少的 `Include File`（含 `#include "_user.h"`）、`Definitions`、`Function Declaration`（**推翻** Step 12「既有的 `.h` 不改寫版面」）。
- 只插入、不改既有內容：舊的 `Output Pins`／`Input Pins` 大標題保留。沒有本工具 include guard 的檔案不碰。
- 缺哪個補哪個，所以使用者刪掉的區塊標題也會補回。
