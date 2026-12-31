# Power Sequence Generator (`pwrseq_gen`)

電源時序（Power Sequence）設計工具。以圖形化介面編輯時序節點與條件，並從同一份設定一鍵產生 Verilog／C 程式碼、Draw.io 電路圖、Schemdraw 時序圖，以及 Excel 匯入／匯出範本。

> 平台：Windows（PySide6 桌面 GUI）。

## 功能

- **節點編輯**：Input／Output／Internal 節點、Hi／Lo／Force 三段條件、群組內 AND／OR／XOR 運算、debounce 設定、
  output 的 **Enable Cell** 開關（關閉＝純組合輸出埠；開啟後 Power Cell 顯示 Pulse_Hi／Lo／Force，各列右側為同列的 CYCLE_HI／LO／FORCE 數字框（0 以上整數），最下列為 FORCE 下拉 0（Low）／1（High）；
  **vector 節點**（維度 1～2 的一組元素，`base[i]`）與 **parameter**（具名整數常數，維度上限與寬度公式可引用）。
  條件相依下拉在選取的相依為 vector 時**收合成一筆 base**：依賴存 base 名（如 `VOUT`），要引用哪個元素由相依列上的**取法**決定（見下，§6）；依賴不接受元素名（如 `VOUT[0]`，驗證器會報錯，舊檔請用遷移腳本轉換）。
- **Internal 組合訊號**：以型別 button 選 Internal 的節點是**純組合 wire**——只有 Hi 條件（無 Lo／Force、無 debounce、無 Power Cell），
  不進模組埠、嚴格 module 內部。條件具完整表達力（可引用 input／output 準位或 output 的 Hi／Lo／Force、take 歸約、slice），
  也可引用另一個 internal；被引用時一律以**準位**取用（如 input）。用途：先把複雜運算式算到一個 internal，再用現有的
  row 全 AND／OR 歸約（`&internal`）接進 output 條件。Verilog 產生 `wire` + 單一 `assign`、Sim 每步組合求值、Draw.io
  畫成 gate-only block（準位形紫色網名）；**C 產生器**以 `UINT8` 成員（向量為 `UINT8 base[N]`，2 維 `base[NR][NC]`）保存，依 rails 順序寫入（不排序，見 ROADMAP「已知差異」）；**Excel 匯入尚未支援，遇 internal 會拋 `NotImplementedError`**。
- **No-cell output（純組合輸出埠）**：output 節點的 Timing 區有 **Enable Cell** 開關（與 input 的 Enable Debounce 對齊），
  關閉後該 output 變成**純組合輸出埠**——只有 Hi 條件（無 Lo／Force／debounce／Power Cell），語意同 internal，但**仍是模組
  output 埠 `oXXX`**。Verilog 產生 `wire` + 組合 `assign`（向量走 generate-for）再 `assign oXXX = <組合值>`；被引用時以
  **準位**取用；Sim 每步組合求值並納入 WaveDrom／Schemdraw 波形（含依賴箭頭）；Draw.io 畫成 gate-only block 但以 output
  樣式呈現；**C 產生器每拍以 `if (...) o_NAME = 1; else o_NAME = 0;` 直接驅動腳位（向量走 GPIO 表 + `for`）；Excel 匯入尚未支援，遇 no-cell output 會拋 `NotImplementedError`**。用途：PERST_N／CPU_PRSNT
  這類「序列狀態的組合輸出腳位」原本只能用 internal 表達（不出埠），現在可直接產生成埠。
- **識別子撞名檢查**：`validate()` 除了名稱重複與 `FOO[2]`／`FOO_2` 撞名，也擋「後端實際會產生的識別子」撞名：有 cell 的 output 會衍生 `<名>_hi`／`_lo`／`_force`、有 Debounce 的 input 會衍生 `<名>_deb`（例如 output `VCCD_HV_EN` 搭配 internal `vccd_hv_en_hi` 會讓 Verilog 重複宣告同一條 wire）；wire／C 成員一律轉小寫，所以只差大小寫（`VCCD_HV_EN` 與 `vccd_hv_en`）也會撞；input 取名 `Rst`／`Clk_Core`／pulse 名會撞固定埠，output／internal 取名 `time`／`time_isr` 會撞 C 的固定成員。只在名稱實際會被產生時才報錯（no-cell output、沒開 Debounce 的 input 不衍生這些名稱）；向量以 base 名計算。
- **全域維度（dimensions）**：parameter 面板直接以「**維度個數 [0/1/2]**」下拉宣告維度——選了 N 就長出 N 列
  「**名稱＋最大值**」欄位，填進去即同時建立該 parameter 並標記為維度1(row)/維度2(col)；本應用的 parameter
  就是維度本身（dims-only，不需另外新增 parameter）。該 parameter 的值即該維度最大值，供「維度＋slice」條件模型
  （取代舊 parametric）辨識 signal 的 2D bus 結構。
- **Signal 維度宣告**：節點宣告頁以「**維度 [0/1/2]**」下拉＋「**Bits**」維度 parameter 下拉取代舊的自由公式寬度欄位：
  0 維＝純量、1 維＝`[P1-1:0]`、2 維＝flat bus `[P1*P2-1:0]`；Bits 下拉只列**已宣告的全域維度**（row=維度1、col=維度2），
  所選維度存進 `dim_params` 供 take/slice 認得幾何；左側 Node 清單與卡片標記對 2 維訊號顯示 `[row×col]`（如 `[2×4]`）、
  其餘顯示 `[×N]`。
- **維度向量取法（§6）**：維度向量引用別的維度向量時，相依列上以「**取法**」下拉＋第二行 n/m 子選項授權合法 assign 形狀
  （`PseqGeneratorNewFunction.txt` §6）。選項/預設/映射由單一規則模組 `core/take_rules.py` 依「輸出維度×被引用維度」決定：
  1 維引用＝相對偏移／指定絕對／全部AND／全部OR（全部AND/OR 可帶 row 上下界（下界 `lower`、上界 `upper`，缺省不限上界），即 `&oneDim[upper : lower]`，`NUM_ROW > upper >= lower >= 0`，預設為整條）；2 維引用＝row 偏移＋{指定 col／全 col OR／全 col AND}（全 col OR/AND 可帶 col 上下界（同上，缺省不限上界），即 `|bus[base*NUM_COL + upper : base*NUM_COL + lower]`，`NUM_COL > upper >= lower >= 0`，預設為整列），輸出 2 維再加
  row 偏移＋col 偏移（含完全對齊 `gv_row*C+gv_col`）。非法組合（§3.4 輸出缺 gv_col、§3.5 跨步 All-row）直接不顯示。
  取法列版面（GUI）：取法下拉為獨立第二行，選項與欄位標籤為英文（如 `Relative offset`、`All AND`、`Row + all col OR`）；下拉寬度取所有形狀中最寬者、各列一致，欄位依區段（S1、S2、滑桿、S3）對齊；下拉 tooltip 第一行為 `Take`，第二行說明該形狀語意。依賴列以交替底色區分。
  Verilog 以 generate-for 展開；Sim／Draw.io 已將 output take 材質化；C 的 output take 已支援（單一元素直接索引，All 歸約走 `pwrseq_<op>_<base>_<use>` 輔助函式；2 維向量為 `[row][col]` 二維陣列，All 歸約用矩形視窗）；未被 slice 覆蓋的越界 gv 相對式（如 row 0 讀 `gv_row-1`）由 validator 擋下所有後端匯出；Excel 匯出含向量時整體阻擋（見 Excel I/O）。純量節點引用向量時沒有 gv，取法為固定索引（1 維 `ABS_ROW`、2 維 `ABS_2D`，預設索引 0，越界報錯）或 All 歸約（1 維 All AND／All OR；2 維「固定 row + All col」AND／OR，可設 col 下界與上界）；時序模擬同樣支援純量 input 的這些取法。
  1D/2D input 的 Timing `Signal cond.` 也可使用相同取法，引用向量的 Node 或 output Hi／Lo／Force Cond.；
  設定保存於 project JSON，屬 timing-only。Excel 尚不能保存 input take，含此設定時 Excel 匯出會明確拒絕。
- **Slice 切片（row 軸＋col 單軸）**：維度輸出的條件可沿一個軸把索引分成多組，每組一份條件（§4）。GUI 在 **Properties** 頁的
  `Slice` 區塊指派索引（位於 Properties 頁最下方、Debounce／Power Cell 之下；每個 row／col 一個下拉；2D 另有「Slice axis」row/col，1D 隱藏），群組選項＝現有群組＋else＋「Add...」；
  切軸會清空目前分組、新軸從全 else 重來，空群組自動移除（連同其條件，可 Undo 還原）、else 恆最後唯一。
  節點編輯器最上層則一個群組一個 **Conditions** 分頁（`Properties`、`Conditions A (row 0-2,5)`、`Conditions else (col 1-2)`，else 最後），
  分頁內才是 Hi／Lo／Force；沒有任何群組時只有單一 `Conditions`，與純量節點相同。換節點時分頁停留位置：在 Properties 就留在 Properties，
  在某群組分頁則停同序號群組、沒有就停 else。output／internal／input 一致。
  底層 `ConditionConfig.slices`（`SliceGroup{rows, axis, cond}`，扁平 `depends_on_*` 即 else，非空才序列化、
  只有 col 才輸出 `axis` 鍵 → row／舊檔 byte 不變）；Verilog 展成 generate-for 內 `if/else if/else`（row 述詞
  `gv_row==k`、col 述詞 `gv_col==k` 落在內層 col 迴圈），C 展成 runtime 的 `if/else if/else` 鏈（1 維述詞 `r == k`；2 維為 `r == k`／`c == k`；代表 N 下不可達的群組不輸出），模擬器與 Draw.io 已材質化；不可達索引
  （row 比 `NUM_ROW`、col 比 `NUM_COL`）出警告不阻擋匯出，col 軸用在非 2D 訊號則由 `validate()` 擋下。
  row 與 col 兩軸巢狀組合（同時切兩軸）尚未實作，詳見 `PseqGeneratorNewFunction.txt` §4.4 與 `ROADMAP.md`。
- **Input 條件 slice（timing-only）**：**維度** input 的 Signal Timing 也可用同一套 slice 設定
  （Properties 的 `Slice` 區塊指派、每組一個 Conditions 分頁），每組一整份 Hi/Lo，扁平 `hi_*/lo_*` 即 else。切片存 head（bit0）的
  `PowerRail.wave_slices`（`InputWaveSlice{rows, axis, wave: InputWaveSpec}`，**非空才序列化**、只有 col 才輸出
  `axis` 鍵 → 舊檔／無切片 byte 不變）。因 input Signal Timing 僅供時序模擬、不進 Verilog，slice **不影響 golden**：
  `build_timing_scenario` 依每個元素的 row/col 座標命中組、否則落 else；無切片則所有元素共用同一組 Hi/Lo。Excel 不支援 input slice（只存 JSON/GUI）。
- **條件列拖曳排序**：Conditions 分頁的訊號列與群組卡片可直接拖曳重排（手感同 Node 清單，放開即生效、一步 undo；從標籤或空白處拖曳，下拉／勾選等控制項照常運作），已取代 Up/Down 按鈕。已保存的 Take 設定改以訊號名稱的 tooltip 標示（取代 More）；1D 維度的 slice 軸列隱藏。
- **左欄高度**：Timing Signals 清單依訊號數動態調整，最多顯示 3 列，超過以捲軸查看；Dimensions 與 Timing Signals 的錯誤訊息平常隱藏，有錯誤才顯示，把空間讓給 Nodes。
- **Input Signal Timing 版面**：只有目前分頁的 Mode 為 Signal cond. 時撐滿高度；Low／High／Custom 貼頂、不留白（Hi／Lo 共用高度，依目前選到的分頁判斷；維度 slice 的每個群組同理）。
- **Input Conditions 無外框**：input 的 Conditions 比照 output，不再包 `Signal Timing` 外框、也不再顯示「僅供時序模擬」說明；
  頂層直接是 `Hi`／`Lo` 分頁（名稱與 output 一致），分頁內保留 Mode 列（純量與維度 slice 一致）。
- **Condition 分頁保持選擇**：output 的 `Hi`／`Lo`／`Force` 與 input 的 `Hi`／`Lo` 分頁會記住目前選擇，切換群組分頁、重新指派 row、變更 Slice 軸、切換節點時都不會跳回 `Hi`（各群組的 Hi／Lo／Force 分頁同步）；目標沒有該分頁（如 internal 只有 `Hi`）時暫顯第一個分頁，記憶仍保留，換到有該分頁的節點即恢復。output 與 input 各自記憶。
  分頁與條件卡片左緣和 output 對齊；分頁內 Mode 列與 wave 輸入框對齊卡片左緣、上方留 8px。
- **程式碼產生**：
  - Verilog（`verilog_generator.py`）
  - C（`c_generator.py`）
- **圖形匯出**：
  - Draw.io 電路圖（cell-centric 格線佈局，`drawio_*.py`）
  - 時序邏輯模擬引擎（供 Schemdraw 匯出使用，`timing_*.py`）
  - Schemdraw 時序圖（SVG／PNG／PDF，`schemdraw_export.py`）
- **Excel I/O**：`.xlsx`／`.xlsm` 開啟與儲存、Nodes／Conditions／Lists 工作表、xlsm 內建 VBA Sync 按鈕（`excel_import.py`、`excel_export.py`）。向量尚未支援：匯入 Width/Bits 大於 1 的節點會報錯（Width 填 1 或留空＝純量）；匯出含向量的專案會被阻擋並提示改用 JSON。
- **即時預覽**：右側面板即時顯示 Verilog／C／Schemdraw，支援字級記憶、Undo／Redo、節點多選與拖拉重排。Schemdraw 預覽可按住 Ctrl 滾輪以滑鼠指標為基準縮放（與 Verilog／C 的 Ctrl 縮放一致），工具列 −／+ 以可視區中心為基準，縮放到邊界時夾在圖片邊緣，Alt 仍為水平捲動；放大後圖片超出可視範圍時，可按住左鍵拖曳平移（游標變為手形）。

## 安裝與執行

### 快速啟動（Windows）

直接執行 `run.bat`，它會檢查 Python、必要時自動安裝相依套件，並啟動程式。

主程式與 `run.bat` 使用 PySide6 介面。工作區包含節點搜尋、選取、多選刪除（多選時 Delete 按鈕改為 Delete selected）與重排（向量節點顯示形狀，如 `[2×4]`）、全域維度和脈衝編輯、Hi／Lo／Force 條件、Input 時序及向量 Take（編輯器標題顯示目前節點名稱）、Undo/Redo、驗證導覽、最近專案、預覽與主題設定，以及選單列右上角的視窗置頂（Always on top）圖示鈕。可開啟及儲存 JSON、XLSX、XLSM 專案，並匯出 Verilog、C、Draw.io、Schemdraw 與 Excel。

外觀有 System／Light／Dark 三種主題，System 會跟著 Windows 的深淺色設定即時切換。節點清單以名稱前的圓點顏色表示類型：藍＝Output、紫＝Input、橘＝Internal。

### 手動

需要 Python 3.10 以上。

```bash
pip install -r requirements.txt
python src/main.py
```

## 開發

安裝執行期與開發相依：

```bash
pip install -r requirements-dev.txt
```

執行測試：

```bash
pytest
```

> 測試以 `pyproject.toml` 設定 `pythonpath = ["src"]`，可直接 import `src/` 下的模組。

push / 開 PR 前跑完整 CI（lint + 測試，含黃金輸出比對）：

```bat
ci.bat
```

`.github/workflows/ci.yml` 直接呼叫同一支 `ci.bat`，所以本地與 CI 不會跑到不同指令。
Lint 規則定義在 `pyproject.toml` 的 `[tool.ruff.lint]`：只納管 `F`（真錯誤）、`E9`、
`I`（import 排序）、`RUF100`。

已盤點的技術債與改善順序見 [`ROADMAP.md`](ROADMAP.md)。

## 套件邊界

`codegen` / `drawio` / `excel` / `excel.vba` / `timing` / `pipeline` 各自在 `__init__.py` 宣告 `__all__`，
跨套件呼叫只走這層介面（`from drawio import generate_drawio`），套件內的模組是實作細節。
`core` 是例外——它是共用詞彙表（`PowerRail` / `safe_name` / `DEP_HIGH` …），
維持 `from core.config_models import PowerRail` 這種自我說明的深層 import。

相依方向是單向的：`core` 不相依任何套件，其餘套件往 `core` 走，`pipeline` 在各匯出套件之上，`gui` 在最外層。
Verilog／C／Draw.io／Schemdraw 的匯出一律經 `pipeline.export`：先 `validate`，沒過就不寫檔。
`gui` 與 `tools/json2drawio.py` 都走這個閘。
`excel` 與 `timing` 曾經互相 import、靠函式內的延後 import 才沒在 import 期炸掉，
現在那條環已經斷開（`merge_scenario_for_config` 只操作 `core` 型別，已歸位到 `core`）。

邊界由 `tests/test_package_api.py` 強制，不是靠慣例——包含「相依不得成環」這條，
而且它走 AST，**函式內的延後 import 一樣算**。測試本身不受規範：
白箱測試戳進實作細節是刻意的，那是測試不是契約。

## 專案結構

```
src/
  main.py                  正式 PySide6 GUI 進入點
  core/                    資料模型與共用基礎
    config_models.py         PowerSeqConfig / PowerRail / ConditionConfig / Parameter、pulse 名稱解析
    param_expr.py            width 公式求值（eval_width，ast 白名單；整數或引用 parameter）
    vector_ref_migration.py  舊檔元素名引用（`VOUT[k]`）→ base 名＋Take 的一次性遷移（`migrate_config`）
    timing_models.py         InputWaveSpec / TimingScenario
    naming.py                safe_name / internal_sig（含 vector bit 名 FOO[2]→FOO_2）
    constants.py             DEP_HIGH / DEP_LOW
    cond_ir.py               條件語意唯一來源：resolve_condition → CondTree
    cond_edit.py             條件編輯器的純資料模型（新增／刪除／拖放重排）
    config_edit.py           節點清單編輯：命名、批次刪除、重排後索引換算
    paths.py                 templates/ reference/ gui/assets/ 路徑單一來源（含打包後）
    validator.py             設定驗證
    group_logic.py           群組 intra-op AND/OR/XOR
    version.py               版本／作者等單一來源
    project_session.py       文件狀態：path、dirty、undo 政策（不依賴 Tk）
    applog.py  snapshot_history.py  app_expiry.py
  timing/                  時序模擬與時序圖
    timing_sim.py            時序邏輯模擬引擎
    timing_export.py         匯出共用選項／edge helper
    timing_scenario_io.py    scenario JSON I/O / merge
    schemdraw_export.py      Schemdraw 時序圖
  codegen/                 verilog_generator.py / c_generator.py / c_size_macros.py
  drawio/                  Draw.io 匯出（cell_export / geometry / options）
  excel/                   Excel 匯入／匯出與版面
    vba/                     VBA 嵌入（COM 需 Excel／zip 注入不需）
  pipeline/                匯出應用服務層：validate → 產生 → 寫檔
    export.py                export() / ExportResult（verilog / c / drawio / schemdraw）
  gui/                     PySide6 GUI
    qt/                      主視窗、節點／條件／時序／脈衝編輯與預覽；外觀在 theme.py（配色、字型）與 stylesheet.py
    assets/                  內附字型（Fira Sans／IBM Plex Mono，含 OFL 授權）與圖示
    settings.py              最近專案與 GUI 設定
    app_project_io.py        JSON／Excel 專案寫入
  tools/                   json2drawio.py / build.py / build_onedir.py
  reference/               PSEQCELL 版面等匯出資產
ci.bat                   本地 CI（ruff + pytest；GitHub workflow 也呼叫這支）
tests/                   pytest 測試（邏輯層）
scripts/                 範本／資產產生腳本（依賴 src/，反向不成立）
templates/               Excel／Draw.io／時序圖範本與資產
```

## 資料模型與相容性

- **身份／條件分層**：`PowerRail` 只保留身份（`name` / `seq_type` / `pulse_*` / `cycle_*` / `deb_*` / `init` / `force_val`），
  條件（`depends_on_{hi,lo,force}_*` 與對應 `get_*` 存取器）收進 `ConditionConfig`，`PowerRail` 以 `@property`
  委派，呼叫點、`cond_ir` 與五個後端零改動。
- **Vector 節點**：同一群組的元素以扁平 `PowerRail` 加群組 metadata（`group_base` / `bit_index` / `width_expr`）表示，canonical 名 `base[i]`；`config_models._expand_vector_dict` 依 `eval_width(width_expr, parameters)` 展開（舊的 `VectorNode` 類別已於 Vector 參照語意重構中移除）。config 以**扁平 rails + 群組 metadata** 保存：`to_dict` 把同群組收合成一筆（保留 `width_expr` 字串與 `dim_params`）、`from_dict` 展開。Verilog 把群組收合成一條 bus
  （`[k-1:0]` 或公式 `[(EXPR)-1:0]` + 單一 `PSEQCELL WIDTH`），但 condition assign 逐 bit 索引展開
  （`assign base_hi[i] = …`，每 bit 渲染自己的條件）；C 收合成陣列 `pwrcell_t base[N]`（2 維為 `base[NR][NC]`，大小一律用維度參數名，不展開成數字）
  並以索引 `base[r]`（2 維 `base[r][c]`）引用；`pwrcell_handle` 收成「腳位指標表（`volatile uint32_t* const base_gpio[N]`，2 維 `[NR][NC]`）+ `for`
  迴圈」；條件賦值收成 `for (UINT8 r …)` 迴圈（2 維為巢狀 `for (r…) for (c…)`），以 head（bit0）條件為準、整組共用（非 head bit 的條件不生效）。
- **C 的初始化**：結構變數宣告不帶初值；`cycle_hi`／`cycle_lo`／`polar` 由 `xxx_Init()` 呼叫
  `pwrcell_Init(&cell, cycle_hi, cycle_lo, polar)` 傳入（`src/reference/pwrcell.h` 的 `cycle`、`polar` 因此不是 `const`），
  所以 `xxx_Init()` 必須在 `xxx_mainLoop()` 之前呼叫。純量逐行；vector 依第一維併成一個迴圈，2 維在內層跑第二維。
- **C 的腳位寫法**：output 腳位叫 `o_NAME`、input 叫 `i_NAME`（名稱轉大寫；已帶同樣前綴就不重複；1 維向量元素
  `o_NAME_i`、2 維 `o_NAME_row_col`），定義成
  腳位資料暫存器（Nuvoton M2354：`#define o_VAUX_EN PB9`）。產出的 C 直接讀寫（`i_X`、`o_X = 1;`），`pwrcell_handle` 傳
  `&o_X`（`src/reference/pwrcell.c` 的參數是 `volatile uint32_t* pin`）。只適用晶片本身的 GPIO；腳位方向的初始化
  （`GPIO_SetMode`）仍由韌體負責。兩個訊號會產生同一個腳位名（`EN` 與 `o_EN` 兩個 output）時 `validate()` 會擋。
- **同名 `.h`**：匯出 `x.c` 時同資料夾產生 `x.h`（`.c` 會 include 它），列出所有 `o_`／`i_` 腳位（定義值留空，由使用者填
  腳位 `PB9` 或專案既有的名稱），以及 `x_Init`／`x_timer_*_ISR`／`x_mainLoop` 的宣告供其他檔案呼叫。
  新建的 `.h` 版面比照 `src/reference/pwrcell.h`：Include File（`_user.h`）／Definitions（腳位）／Function Declaration。
  重新匯出**只插入缺的東西**：缺的定義與宣告補到檔尾，舊版面缺的區塊標題（含 `#include "_user.h"`）插到對應位置；
  已寫的內容一個位元組都不動（編碼與換行保留）。沒有本工具 include guard 的檔案不補標題；
  註解掉的定義視為已處理（專案已定義同名腳位時用）；刪掉的訊號、改名前的舊定義會留著。留空的腳位只要有用到就
  一定編不過（`.c` 的純量讀取寫成 `(i_X)`，空定義變 `()`）；沒有任何條件引用的純量 input 不會報錯。
- **Parameter**：`PowerSeqConfig.parameters` 是有序的 `Parameter(name, value)` 清單；vector 寬度公式可引用
  （Verilog 產生 `#(parameter NAME = VAL, ...)`、C 產生 `#define`）。`width_expr` 一律存字串（整數期 `"2"`、
  公式期如 `"NUM_CPU*2"`）。
  **C 調整維度**：陣列宣告、GPIO 表與迴圈（含 `_Init`）都引用維度參數，所以不重新匯出、直接把 `#define <參數>`
  改小即可重新編譯（只能寫純數字，1 到匯出時的值；展開巨集只產生到匯出時的大小，要加大請重新匯出）。
  腳位名帶下標（2 維 `o_BASE_row_col`），調小任一維都不用改腳位定義。
  超出目前大小的讀取固定為 0（腳位與條件欄位），範圍歸約只算到目前大小（範圍內沒有元素時 OR＝0、AND＝1）。
  改小前請檢查 `[r+1]` 這類相對引用（最後一顆會讀到 0，可能卡住上電流程）與 active-low 訊號（讀到 0 等於有效）。
  只影響 C，Verilog／Draw.io／模擬不變。
  **已知限制（parameter 覆寫）**：Verilog 的 `parameter` 可在實例化時覆寫；validator 與
  所有範圍檢查只看專案內宣告的值。All 歸約的範圍（如 `[NUM_CPU-1:1]`）以 parameter 運算式輸出，若實例化時把 parameter
  覆寫成比宣告值小的數（例如 `NUM_CPU` 覆寫成 1，範圍變成 `[0:1]` 而反向），工具不會警告，模擬器／合成器可能報錯或行為不符預期。
  請讓宣告值維持實際會用到的最小值，或在條件中自行加上 `NUM_CPU >= 2` 之類的保護（目前不支援以 parameter 做條件分支）。
- **全域維度（dimensions）**：`PowerSeqConfig.dimensions` 是 0～2 個 parameter 名稱（維度1＝row、維度2＝col），
  該 parameter 的值即該維度最大值。`to_dict` 僅在非空時輸出 `"dimensions"` 鍵（空則省略，舊檔 byte 不變）、
  `from_dict` 做型別正規化並最多取前 2 個。validator 檢查個數 0～2、名稱需存在於 `parameters`、不重複、最大值 ≥ 1。
  這是「維度＋slice」條件模型的地基（取代已移除的 parametric）；向量 take 以 `core.take_rules` 定義合法取法。
- **Signal 維度（`dim_params`）**：vector 群組可帶 0～2 個維度名（`PowerRail.dim_params`，row＝`dim_params[0]`、
  col＝`dim_params[1]`）。GUI 宣告頁用「維度 [0/1/2]」下拉＋Bits 維度下拉決定 `width_expr`（0→`"1"`、1→`P1`、
  2→`P1*P2`，沿用 `eval_width`），`dim_params` 隨群組收合進 `to_dict`（非空才輸出）/`from_dict` round-trip，
  2D flat bus 的 Verilog 宣告即公式路徑 `[(P1*P2)-1:0]`。沒有 `dim_params` 的向量已不再支援：載入時直接報錯，請為它指定維度或改為純量節點。
- **Input Timing 向量引用**：1D/2D input 的 Hi／Lo `Signal cond.` 可用與 output 相同的 take 選擇器；`hi_take_groups`／
  `lo_take_groups` 隨 input rail 與 Timing Scenario JSON 保存。這些 take 僅供時序模擬，不進 Verilog/C 條件；Excel 尚不支援，
  因此含 input take 的設定不能匯出成 Excel。
- **舊檔相容**：`to_dict` / `from_dict` 就是存檔格式本身，無版本號。舊 JSON 缺欄位給預設——
  **無群組 metadata = 單一節點（`width_expr` 預設 `"1"`）**、**無 `parameters` = 空清單**；且 `to_dict` 僅在
  `parameters` 非空時才輸出該鍵，確保無 parameter 的舊檔產生的輸出 byte 不變（由 `tests/golden/` 鎖定）。
- **Vector 參照語意的破壞性變更（需遷移）**：以下舊檔在本版起不再直接載入或匯出，請先遷移：
  1. **沒有維度的向量**（無 `dim_params`）：載入時報錯；請為它指定維度，或改為純量節點。
  2. **元素名引用**（依賴寫成 `VOUT[0]`）：驗證器報錯；改存 base 名 `VOUT` 加取法。`scripts/migrate_vector_refs.py` 可自動轉換（有 Take 只改名，無 Take 補等價固定索引 Take）。
  3. **Excel**：匯入 Width/Bits 大於 1 的節點報錯（Width 填 1 或留空＝純量）；匯出含向量的專案被阻擋（請改用 JSON）。
  4. **Width 為 1** 的節點一律視為純量。

  遷移腳本用法：`python scripts/migrate_vector_refs.py`（預設 dry-run，只報告）；加 `--write` 才寫回。寫回前會比對遷移前後的 Verilog assign 行，不同即拒寫；重跑冪等。未指定檔案時處理 `output/*.json` 與根目錄 `powerseq.json`，也可直接傳入檔案路徑。

## 術語

圖層、走線通道等專案術語請參考 `.cursor/rules/pwrseq-terminology.mdc`。

## 授權

Copyright © 2026 Haru. All rights reserved.

內附的 Fira Sans 與 IBM Plex Mono 字型採 SIL Open Font License 1.1，授權全文在 `src/gui/assets/fonts/`，打包的程式也會一併附上。
