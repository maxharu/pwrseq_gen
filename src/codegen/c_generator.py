"""
從 PowerSeqConfig 產生 firmware C（power.c 風格）
- pwrcell_t 結構、power_var 初始化、條件式、pwrcell_handle
- 腳位：直接讀寫 `i_NAME`／`o_NAME`；輸出依賴：power_var.<sig>.<hi|lo|force>.condition
"""
from __future__ import annotations

import os
import re
from datetime import datetime

from codegen.c_size_macros import size_macro_lines
from core.cond_ir import (
    CondVisitor,
    TakeRef,
    resolve_condition,
)
from core.config_models import PowerRail, PowerSeqConfig, SliceGroup, eval_width, pulse_suffix, rail_index
from core.group_logic import c_intra_expr
from core.naming import internal_sig, pin_macro, safe_name
from core.take_expr import ALL, SAME
from core.vector_lower import rail_pin_macro, unflatten


def _subscript(*terms: object) -> str:
    """下標串：`_subscript("r", 1)` → `[r][1]`。"""
    return "".join(f"[{t}]" for t in terms)


def _dims(rail: PowerRail, params) -> list[str]:
    """C 陣列各軸的大小：取 dim_params 的參數名；無維度資訊的群組退回 width_expr 的數值。"""
    return list(rail.dim_params) or [str(eval_width(rail.width_expr, params))]


def _c_member(rail: PowerRail, params) -> str:
    """rail 在 C 結構裡的引用名（甲案）：群組 bit → 陣列索引；非群組 → 成員名。

    C 把 vector 收合成 `pwrcell_t base[N]`（2 維為 `base[NR][NC]`），所以 init / handle / 條件賦值、
    以及條件式裡引用另一個 bit 的 `.condition`，一律走索引（1 維 `base[r]`、2 維 `base[r][c]`，
    row-major）而非舊的 `base_i` 成員名。宣告那一行（含大小）另外處理。
    """
    if rail.group_base is not None:
        row, col = unflatten(rail.bit_index, list(rail.dim_params), params)
        return internal_sig(rail.group_base) + _subscript(*(t for t in (row, col) if t is not None))
    return internal_sig(rail.name)


def _is_no_cell_output(rail: PowerRail) -> bool:
    """沒有 Power Cell 的 output：每拍依 Hi 條件直接驅動腳位（見 generate_c 結尾）。"""
    return rail.seq_type == "output" and not rail.has_pseqcell


def _has_struct_member(rail: PowerRail) -> bool:
    """C 結構需要成員的 rail：有 Power Cell 的 output（pwrcell_t）或 internal（UINT8）。"""
    return rail.has_pseqcell or rail.seq_type == "internal"


def _decl_parts(rail: PowerRail, params) -> tuple[str, str, str]:
    """結構成員宣告的 (型別, 名稱, 大小下標)：群組 head 為 `base` + `[N]`（2 維 `[NR][NC]`）。"""
    type_name = "pwrcell_t" if rail.has_pseqcell else "UINT8"
    if rail.group_base is not None:
        return type_name, internal_sig(rail.group_base), _subscript(*_dims(rail, params))
    return type_name, internal_sig(rail.name), ""


def _filename_to_c_names(filepath: str) -> tuple[str, str, str]:
    """
    從檔名產生 guard、函式前綴、全域變數名。
    power.c -> (POWER_C, power, power_var)
    x15snw_pseq.c -> (X15SNW_PSEQ_C, x15snw_pseq, x15snw_pseq_var)
    """
    base = os.path.basename(filepath)
    stem = base[:-2] if base.lower().endswith(".c") else base
    stem = safe_name(stem) or "power"
    guard = f"{stem.upper()}_C"
    var_name = f"{stem}_var" if stem != "power" else "power_var"
    return guard, stem, var_name


def _pulse_time_field(pulse_name: str) -> str | None:
    """Pulse_1ms / iPulse_1ms -> t_1ms；High/default/空則 None（呼叫端用常數 1）。"""
    suffix = pulse_suffix(pulse_name)
    return f"t_{suffix}" if suffix else None


def _pulse_time_expr(pulse_name: str, var_name: str, *, isr: bool = False) -> str:
    field = _pulse_time_field(pulse_name)
    if field is None:
        return "1"
    bucket = "time_isr" if isr else "time"
    return f"{var_name}.{bucket}.{field}"


def _isr_name(prefix: str, time_field: str) -> str:
    """time 欄位 t_1ms → `<prefix>_timer_1ms_ISR`。"""
    return f"{prefix}_timer_{time_field.removeprefix('t_')}_ISR"


def _collect_used_time_fields(config: PowerSeqConfig, sequenced: list[PowerRail]) -> list[str]:
    """收集 pwrcell_handle 會用到的 time 欄位名（排序、去重）。"""
    seen: set[str] = set()
    order: list[str] = []
    for r in sequenced:
        for pulse in (
            getattr(r, "pulse_hi", "default") or "default",
            getattr(r, "pulse_lo", "default") or "default",
        ):
            field = _pulse_time_field(pulse)
            if field and field not in seen:
                seen.add(field)
                order.append(field)
    # 保留 config.pulses 順序中出現的欄位
    pulse_order = [_pulse_time_field(p) for p in (config.pulses or [])]
    pulse_order = [f for f in pulse_order if f]
    result = [f for f in pulse_order if f in seen]
    for f in order:
        if f not in result:
            result.append(f)
    return result


def _elem_read(var_name: str, name_to_rail: dict[str, PowerRail], base: str, use: str,
               sub: str) -> str:
    """vector base 的某個元素（sub 為下標串，如 `[r]`、`[r][c]`）在 use 下的讀法。

    level：internal → struct 成員（UINT8 陣列）；其餘 → 腳位指標表 `*base_gpio<sub>`。
    hi/lo/force → 該元素 pwrcell 的 `.condition`。
    """
    member = internal_sig(base)
    if use == "level":
        head = name_to_rail.get(base)
        if head is not None and head.seq_type == "internal":
            return f"{var_name}.{member}{sub}"
        return f"*{member}_gpio{sub}"
    return f"{var_name}.{member}{sub}.{use}.condition"


def _reduce_helper_lines(name: str, op: str, elem: str, ndim: int, limits: list[str]) -> list[str]:
    """All 歸約的 static 輔助函式：對元素逐一取 and／or。

    1 維：`(row_start, row_n)` 走 [row_start, row_start+row_n)；2 維：矩形視窗 `(row_start, row_n, col_start, col_n)`，
    內部以 `[r][c]` 巢狀迴圈（elem 為該下標的讀法）。limits 為各軸目前大小的參數名，改小後超出的元素不計
    （整段超出時 and＝1、or＝0）。
    """
    row_stop = f" && r < {limits[0]}" if limits else ""
    col_stop = f" && c < {limits[1]}" if len(limits) > 1 else ""
    if op == "and":
        test, tail = f"if (!({elem})) return 0;", "return 1;"
    else:
        test, tail = f"if ({elem}) return 1;", "return 0;"
    if ndim == 1:
        return [
            f"static UINT8 {name}(UINT8 row_start, UINT8 row_n)",
            "{",
            "    UINT8 r;",
            "",
            f"    for (r = row_start; r < row_start + row_n{row_stop}; r++)",
            "    {",
            f"        {test}",
            "    }",
            f"    {tail}",
            "}",
        ]
    return [
        f"static UINT8 {name}(UINT8 row_start, UINT8 row_n, UINT8 col_start, UINT8 col_n)",
        "{",
        "    UINT8 r, c;",
        "",
        f"    for (r = row_start; r < row_start + row_n{row_stop}; r++)",
        "    {",
        f"        for (c = col_start; c < col_start + col_n{col_stop}; c++)",
        "        {",
        f"            {test}",
        "        }",
        "    }",
        f"    {tail}",
        "}",
    ]


class _CCond(CondVisitor):
    """把 CondTree 渲染成 firmware C 運算式。

    準位一律讀回 GPIO（output 也是），只有 use=hi/lo/force 才讀 pwrcell 的條件欄位。
    row_c／col_c：vector 元素迴圈中 gv_row／gv_col 的 C 運算式（純量為 None）。
    bounds：迴圈變數 → 其上限（參數名或數字），用來判斷索引是否可能超出被引用陣列的目前大小。
    helpers：All 歸約用到的 static 輔助函式（名 → 函式本文），由呼叫端在 mainLoop 前輸出。
    """

    def __init__(self, var_name: str, name_to_rail: dict[str, PowerRail] | None = None, *,
                 params=None, row_c: str | None = None, col_c: str | None = None,
                 helpers: dict[str, list[str]] | None = None, bounds: dict[str, str] | None = None):
        self.var_name = var_name
        self.name_to_rail = name_to_rail or {}
        self.params = params or []
        self.row_c = row_c
        self.col_c = col_c
        self.helpers = helpers if helpers is not None else {}
        self.bounds = bounds or {}

    def const(self, value: int) -> str:
        return "1" if value else "0"

    def level(self, name: str) -> str:
        # internal 沒有 GPIO，準位即其 struct 成員的值（上一拍寫入，見 ROADMAP 已知差異）。
        rail = self.name_to_rail.get(name)
        if rail is not None and rail.dim_params:
            # 走 GPIO 表：與 take 的元素讀取同一路徑
            return self._by_name(rail, lambda sub: _elem_read(
                self.var_name, self.name_to_rail, rail.group_base, "level", sub))
        if rail is not None and rail.seq_type == "internal":
            return f"{self.var_name}.{_c_member(rail, self.params)}"
        # 括號：.h 裡的腳位留空時變成 `()`，一定是語法錯誤（`!X & Y` 否則會默默編成常數 0）
        return f"({pin_macro(name, rail.seq_type if rail is not None else 'input')})"

    def cond(self, name: str, kind: str) -> str:
        # vector bit 的 .condition 要走陣列索引（base[r]／base[r][c]），與結構宣告一致
        rail = self.name_to_rail.get(name)
        if rail is not None and rail.dim_params:
            return self._by_name(rail, lambda sub: _elem_read(
                self.var_name, self.name_to_rail, rail.group_base, kind, sub))
        member = _c_member(rail, self.params) if rail is not None else internal_sig(name)
        return f"{self.var_name}.{member}.{kind}.condition"

    def _by_name(self, rail: PowerRail, read) -> str:
        """直接寫元素名：依它在匯出大小下的 row／col 讀取，超出目前大小為 0。read(下標串) 回傳讀法。"""
        index = [i for i in unflatten(rail.bit_index, rail.dim_params, self.params) if i is not None]
        return self._guarded(rail.dim_params, read(_subscript(*index)), [(str(i), None) for i in index])

    def invert(self, operand: str) -> str:
        return f"!{operand}"

    def group(self, op: str, items: list[str], inv: bool) -> str:
        expr = c_intra_expr(items, op)
        return f"!({expr})" if inv else expr

    def any_group(self, groups: list[str]) -> str:
        return " | ".join(groups)

    def _index(self, take, gv_name: str, gv_c: str | None) -> str:
        """單軸取法的 C 索引運算式：Same → gv 的 C 運算式；Specific → 索引式代入 gv。"""
        if take.kind == SAME:
            if gv_c is None:
                raise ValueError(f"take 的 {gv_name} 需要 vector 元素迴圈（純量引用不可用）")
            return gv_c
        expr = take.index
        for name, c in (("gv_row", self.row_c), ("gv_col", self.col_c)):
            if re.search(rf"\b{name}\b", expr):
                if c is None:
                    raise ValueError(f"take 索引 '{take.index}' 含 {name}，但此處沒有該 genvar")
                expr = re.sub(rf"\b{name}\b", c, expr)
        return expr

    def _count(self, size: str, lower: int, upper: int | None) -> str:
        """All 軸的元素個數：整條軸（lower=0、無上界）用參數名 size，其餘為數字。"""
        if lower == 0 and upper is None:
            return size
        hi = eval_width(size, self.params) - 1 if upper is None else upper
        return str(hi - lower + 1)

    def _reduce(self, node: TakeRef, op: str, args: list[str]) -> str:
        """All 歸約 → 呼叫 static 輔助函式；同名只輸出一次。

        1 維 args＝(row_start, row_n)；2 維 args＝(row_start, row_n, col_start, col_n)。
        """
        name = f"pwrseq_{op}_{internal_sig(node.base)}_{node.use}"
        if name not in self.helpers:
            sub = "[r]" if node.ref_ndim == 1 else "[r][c]"
            elem = _elem_read(self.var_name, self.name_to_rail, node.base, node.use, sub)
            self.helpers[name] = _reduce_helper_lines(name, op, elem, node.ref_ndim, self._limits(node))
        return f"{name}({', '.join(args)})"

    def _limits(self, node: TakeRef) -> list[str]:
        """被引用 vector 各軸的大小參數名（無維度資訊 → 空）。"""
        head = self.name_to_rail.get(node.base)
        return list(head.dim_params) if head is not None else []

    def _guarded(self, sizes: list[str], expr: str, terms: list[tuple[str, str | None]]) -> str:
        """索引可能超出目前大小時加上範圍條件，超出即為 0。terms 為各軸 (索引式, 迴圈變數)。

        0，以及上限就是該軸參數的「迴圈變數（或減常數）」一定在範圍內，不加。
        """
        guards = []
        for (idx, loop_var), size in zip(terms, sizes):
            in_loop = loop_var and re.fullmatch(rf"{loop_var}(\s*-\s*\d+)?", idx)
            if idx == "0" or (in_loop and self.bounds.get(loop_var, size) == size):
                continue
            guards.append(f"{size} > {idx}" if idx.isdigit() else f"{idx} < {size}")
        return f"({' && '.join(guards)} && {expr})" if guards else expr

    def _element(self, node: TakeRef, terms: list[tuple[str, str | None]]) -> str:
        """單一元素讀取（腳位或 struct 成員），超出目前大小為 0。"""
        read = _elem_read(self.var_name, self.name_to_rail, node.base, node.use,
                          _subscript(*(idx for idx, _ in terms)))
        return self._guarded(self._limits(node), read, terms)

    def take_ref(self, node: TakeRef) -> str:
        """維度 vector 的 take 引用葉：單一元素直接索引，All 歸約走輔助函式（連續區間／矩形視窗）。"""
        if node.ref_ndim == 1:
            row = node.row
            if row.kind == ALL:
                count = self._count(node.row_size, row.lower, row.upper)
                return self._reduce(node, row.op, [str(row.lower), count])
            idx = self._index(row, "gv_row", self.row_c)
            return self._element(node, [(idx, self.row_c)])

        row, col = node.row, node.col
        if row.kind == ALL and col.kind == ALL:
            if row.op != col.op:
                raise ValueError("All row 與 All col 的歸約 op 需一致")
            return self._reduce(node, row.op, ["0", node.row_size, "0", node.col_size])
        if row.kind == ALL:
            raise ValueError("All row 搭配逐 col 為跨步歸約（strided），此步尚不支援")
        row_term = self._index(row, "gv_row", self.row_c)
        if col.kind == ALL:  # row 單點 + col 範圍 → 同一列內的視窗
            count = self._count(node.col_size, col.lower, col.upper)
            call = self._reduce(node, col.op, [row_term, "1", str(col.lower), count])
            return self._guarded(self._limits(node), call, [(row_term, self.row_c)])
        col_term = self._index(col, "gv_col", self.col_c)
        return self._element(node, [(row_term, self.row_c), (col_term, self.col_c)])


def _loop_renderer(r: PowerRail, var_name: str, name_to_rail: dict[str, PowerRail],
                   params, helpers: dict[str, list[str]]) -> _CCond:
    """vector 元素迴圈內的渲染器：gv_row／gv_col 以迴圈變數代入（1 維 `r`；2 維 `r`／`c`）。"""
    col_c = "c" if len(r.dim_params) >= 2 else None
    return _CCond(var_name, name_to_rail, params=params, row_c="r", col_c=col_c, helpers=helpers,
                  bounds=dict(_loop_axes(r, params)))


def _slice_pred(rail: PowerRail, sg: SliceGroup, renderer: _CCond, params) -> str | None:
    """slice 群組的 C 述詞（如 `r == 0 || r == 2`）；代表 N 下不可達的索引去掉，全不可達回 None。"""
    on_col = getattr(sg, "axis", "row") == "col"
    dims = list(rail.dim_params)
    if len(dims) < (2 if on_col else 1):
        raise ValueError(f"'{rail.group_base}' 的 slice 軸 {'col' if on_col else 'row'} 需要對應維度")
    size = eval_width(dims[1] if on_col else dims[0], params)
    term = renderer.col_c if on_col else renderer.row_c
    if term is None:
        raise ValueError(f"'{rail.group_base}' 的 slice 只適用於維度向量的元素迴圈")
    rows = [k for k in sg.rows if k < size]
    if not rows:
        return None
    return " || ".join(f"{term} == {k}" for k in rows)


def _slice_branches(rail: PowerRail, kinds: tuple[str, ...], name_to_rail: dict[str, PowerRail],
                    renderer: _CCond, params) -> list[tuple[str | None, dict[str, str]]]:
    """rail 的分支清單 [(pred, {kind: C 運算式}), ..., (None, else)]；else 恆在最後。

    無可達 slice 時只剩 else（與不切片的輸出相同）。三個 kind 共用同一組述詞（slices 跨 kind 共用）。
    """
    branches: list[tuple[str | None, dict[str, str]]] = []
    for sg in getattr(rail, "slices", None) or []:
        pred = _slice_pred(rail, sg, renderer, params)
        if pred is not None:
            branches.append((pred, {k: resolve_condition(sg.cond, k, name_to_rail).accept(renderer)
                                    for k in kinds}))
    branches.append((None, {k: resolve_condition(rail, k, name_to_rail).accept(renderer)
                            for k in kinds}))
    return branches


def _loop_axes(rail: PowerRail, params) -> list[tuple[str, str]]:
    """vector 元素迴圈的各軸 (迴圈變數, 上限)：1 維 `r`；2 維 `r`、`c`（上限為參數名）。"""
    dims = _dims(rail, params)
    names = ("r", "c")
    return list(zip(names, dims))


def _emit_loop(lines: list[str], indent: str, axes: list[tuple[str, str]], body,
               *, braces: bool = True) -> None:
    """輸出（巢狀）for 迴圈；body(內層縮排) 在最內層呼叫。braces=False 時迴圈本體為單一陳述式。"""
    for depth, (var, bound) in enumerate(axes):
        pad = indent + "    " * depth
        lines.append(f"{pad}for (UINT8 {var} = 0; {var} < {bound}; {var}++)")
        if braces:
            lines.append(f"{pad}{{")
    body(indent + "    " * len(axes))
    if braces:
        for depth in reversed(range(len(axes))):
            lines.append(f"{indent}{'    ' * depth}}}")


def _emit_branches(lines: list[str], indent: str, branches, stmts) -> None:
    """分支清單 → C 陳述式。只有 else（無可達 slice）→ 扁平輸出；否則 if / else if / else 鏈。

    stmts(payload) 回傳不含縮排的陳述式清單。
    """
    if len(branches) == 1:
        lines.extend(indent + s for s in stmts(branches[0][1]))
        return
    for idx, (pred, payload) in enumerate(branches):
        if pred is None:
            lines.append(f"{indent}else")
        else:
            lines.append(f"{indent}{'if' if idx == 0 else 'else if'} ({pred})")
        lines.append(f"{indent}{{")
        lines.extend(f"{indent}    {s}" for s in stmts(payload))
        lines.append(f"{indent}}}")


_C_BANNER_INNER = 56  # power.c：// 與結尾 // 之間固定 56 字元


def _c_banner_sep() -> str:
    """//********************************************************//"""
    return f"//{'/' * _C_BANNER_INNER}//"


def _c_banner_text(text: str = "") -> str:
    """//     power.c                                            //（左對齊，非置中）"""
    return f"//{text.ljust(_C_BANNER_INNER)}//"


def _c_file_banner(filename: str) -> list[str]:
    """檔頭：檔名與版權宣告。"""
    texts = [f"     {filename}", "", "     Supermicro Computer Confidential", "",
             f"     Copyright (c) {datetime.now().year} by Supermicro Computer", "     All rights reserved", ""]
    return [_c_banner_sep(), *(_c_banner_text(t) for t in texts), _c_banner_sep()]


def _header_name(output_filename: str | None) -> str:
    """與 .c 同名的 .h 檔名。"""
    return os.path.splitext(os.path.basename(output_filename or "power.c"))[0] + ".h"


def _c_banner_title_block(title: str) -> list[str]:
    """Include File / Global Veriables Declare 等三行區塊。"""
    return [_c_banner_sep(), _c_banner_text(title), _c_banner_sep()]


def _c_assign_zero(lhs: str, width: int) -> str:
    """單行賦值 0，= 欄對齊（對齊 power.c Init）。"""
    return f"    {lhs.ljust(width)} = 0;"


_C_HANDLER_BEGIN = (
    "    // Power cell handlers begin ////////////////////////////////////////////////////"
)
_C_HANDLER_END = (
    "    // Power cell handlers end //////////////////////////////////////////////////////"
)


def _c_time_init_lines(var_name: str, time_fields: list[str]) -> list[str]:
    """Init 內 time 清零：每個 pulse 先 time_isr 再 time（交錯）；= 對齊。"""
    if not time_fields:
        return []
    pairs = []
    for f in time_fields:
        pairs.append(f"{var_name}.time_isr.{f}")
        pairs.append(f"{var_name}.time.{f}")
    w = max(len(s) for s in pairs)
    out: list[str] = []
    for f in time_fields:
        out.append(_c_assign_zero(f"{var_name}.time_isr.{f}", w))
        out.append(_c_assign_zero(f"{var_name}.time.{f}", w))
    return out


def _c_time_clear_lines(var_name: str, time_fields: list[str]) -> list[str]:
    """mainLoop 結尾 time.* 清零（簡單賦值，不強制 = 欄對齊）。"""
    return [f"    {var_name}.time.{f} = 0;" for f in time_fields]


def _c_banner_doc_block(title: str, body_lines: list[str]) -> list[str]:
    """power_Init() 註解區：標題、空行、內文各行間空行、結尾 ***。"""
    out = [_c_banner_sep(), _c_banner_text(title), _c_banner_text("")]
    for line in body_lines:
        out.append(_c_banner_text(line))
        out.append(_c_banner_text(""))
    out.pop()  # 最後一則 body 後不要空行，改接 ***
    out.append(_c_banner_sep())
    return out


def _c_init_cell_lines(var_name: str, sequenced: list[PowerRail], params) -> list[str]:
    """Init 內的 pwrcell_Init：純量逐行，vector 依第一維併成一個迴圈（2 維在內層再依第二維分）。

    cycle／polar 隨呼叫傳入，vector 整組用 head 的值。各 cell 彼此獨立，呼叫順序不影響結果。
    """
    w_hi = max((len(str(r.cycle_hi)) for r in sequenced), default=1)
    w_lo = max((len(str(r.cycle_lo)) for r in sequenced), default=1)
    w_polar = max((len(str(r.force_val)) for r in sequenced), default=1)
    scalars: list[tuple[str, PowerRail]] = []
    # {第一維: {第二維（1 維為 None）: [(成員, head), ...]}}
    loops: dict[str, dict[str | None, list[tuple[str, PowerRail]]]] = {}
    seen: set[str] = set()
    for r in sequenced:
        if r.group_base is None:
            scalars.append((_c_member(r, params), r))
        elif r.group_base not in seen:
            seen.add(r.group_base)
            axes = _loop_axes(r, params)
            cols = axes[1][1] if len(axes) > 1 else None
            member = internal_sig(r.group_base) + _subscript(*(v for v, _ in axes))
            loops.setdefault(axes[0][1], {}).setdefault(cols, []).append((member, r))

    def calls(items: list[tuple[str, PowerRail]], indent: str) -> list[str]:
        width = max((len(m) for m, _ in items), default=0) + 1
        return [f"{indent}pwrcell_Init(&{var_name}.{(m + ',').ljust(width)} "
                f"{str(r.cycle_hi).rjust(w_hi)}, {str(r.cycle_lo).rjust(w_lo)}, "
                f"{str(r.force_val).rjust(w_polar)});" for m, r in items]

    def loop(var: str, bound: str, indent: str, body: list[str], count: int) -> list[str]:
        head = f"{indent}for (UINT8 {var} = 0; {var} < {bound}; {var}++)"
        if count == 1:
            return [head, *body]
        return [head, f"{indent}{{", *body, f"{indent}}}"]

    out = calls(scalars, "    ")
    for rows, by_cols in loops.items():
        count = sum(len(items) for items in by_cols.values())
        body = calls(by_cols.pop(None, []), "        ")
        for cols, items in by_cols.items():
            body += loop("c", cols, "        ", calls(items, "            "), len(items))
        if out:
            out.append("")
        out += loop("r", rows, "    ", body, count)
    return out


def _c_resize_notes(node_order: list[PowerRail]) -> list[str]:
    """改小維度前要知道的事；沒有維度向量就不輸出。"""
    if not any(r.group_base is not None and r.dim_params for r in node_order):
        return []
    return [
        "// A dimension above may be lowered (plain number, 1 up to the exported value).",
        "// Reads beyond the current size return 0: check [r+1] references and active-low signals.",
        "",
    ]


def _c_size_macro_block(node_order: list[PowerRail], params) -> list[str]:
    """依各 vector 匯出時的大小，輸出 GPIO 表要用的展開巨集。"""
    pins = grid_rows = grid_cols = 0
    for r in node_order:
        if r.group_base is None or r.bit_index != 0 or not r.dim_params:
            continue
        sizes = [eval_width(d, params) for d in r.dim_params]
        if r.seq_type in ("output", "input"):
            if len(sizes) > 1:
                grid_rows, grid_cols = max(grid_rows, sizes[0]), max(grid_cols, sizes[1])
            else:
                pins = max(pins, sizes[0])
    body = size_macro_lines(pins=pins, grid_rows=grid_rows, grid_cols=grid_cols)
    if not body:
        return []
    return [*_c_banner_title_block(" Array Size Helpers"), *body, ""]


def _add_section_titles(header: str, guard: str, names: list[str]) -> str:
    """舊版面的 .h 補上缺少的區塊（比照 pwrcell.h）：只插入，原有內容不動。

    沒有本工具 include guard 的檔案不碰。
    """
    opening = re.search(rf"(?m)^[ \t]*#[ \t]*ifndef[ \t]+{guard}\b[^\n]*\n"
                        rf"[ \t]*#[ \t]*define[ \t]+{guard}\b[^\n]*\n", header)
    if not opening:
        return header
    newline = "\r\n" if "\r\n" in header else "\n"
    body = opening.end()
    first = body + re.match(r"(?:[ \t]*\r?\n)*", header[body:]).end()  # guard 後第一個非空行
    inserts: dict[int, str] = {}

    def add(title: str, anchor: str, *, default: int | None = None, extra: str = "") -> None:
        if re.search(rf"(?m)^//[ \t]*{title}\b", header):
            return
        found = re.compile(anchor, re.M).search(header, body)
        at, tail = (found.start(), "") if found else (default, extra)
        if at is not None:
            banner = "".join(line + newline for line in _c_banner_title_block(f" {title}"))
            inserts[at] = inserts.get(at, "") + banner + tail

    add("Include File", r'^#include "_user\.h"', default=first,
        extra='#include "_user.h"' + newline * 2)
    add("Definitions", r"^(?:// Fill in each pin|/{60}\r?\n// (?:Output|Input) Pins"
                       r"|[ \t]*(?://|/\*)?[ \t]*#[ \t]*define[ \t]+[io]_)")
    add("Function Declaration", r"^(?:// Added by re-export\r?\n)?[ \t]*(?://)?[ \t]*"
                                rf"void[ \t]+(?:{'|'.join(names)})[ \t]*\(")
    for at in sorted(inserts, reverse=True):
        header = header[:at] + inserts[at] + header[at:]
    return header


def generate_c_header(
    config: PowerSeqConfig,
    output_filename: str | None = None,
    existing: str | None = None,
) -> tuple[str | None, int, int]:
    """與 .c 同名的 .h：腳位定義（值留空由使用者填，留空時 .c 一定編不過）與函式宣告。

    existing 為目前的 .h 內容：只補還沒有的定義與宣告（註解掉的也算有）及區塊標題，原內容不動。
    回傳 (新內容, 補上的腳位數, 補上的宣告數)；沒有要補的時候內容為 None。
    """
    name = _header_name(output_filename)
    guard_c, prefix, _ = _filename_to_c_names(output_filename or "power.c")
    guard = guard_c[:-2] + "_H"
    defined = set(re.findall(r"(?m)^[ \t]*(?://|/\*)?[ \t]*#[ \t]*define[ \t]+(\w+)", existing or ""))
    sections = []
    for title, seq_type in ((" Output Pins", "output"), (" Input Pins", "input")):
        pins = [rail_pin_macro(r, config.parameters) for r in config.rails if r.seq_type == seq_type]
        pins = [pin for pin in pins if pin not in defined]
        if pins:
            sections.append((title, pins))
    count = sum(len(pins) for _, pins in sections)
    width = max((len(pin) for _, pins in sections for pin in pins), default=0)
    time_fields = _collect_used_time_fields(config, [r for r in config.rails if r.has_pseqcell])
    names = [f"{prefix}_Init", *(_isr_name(prefix, f) for f in time_fields), f"{prefix}_mainLoop"]
    declared = set(re.findall(r"\bvoid[ \t]+(\w+)[ \t]*\(", existing or ""))
    functions = [f"void {n}(void);" for n in names if n not in declared]

    if existing is None:
        lines = _c_file_banner(name)
        # 區塊順序比照 src/reference/pwrcell.h
        lines += [f"#ifndef {guard}", f"#define {guard}", "",
                  *_c_banner_title_block(" Include File"), '#include "_user.h"', "",
                  *_c_banner_title_block(" Definitions"),
                  "// Fill in each pin, e.g. `#define o_X PB9`. Re-export only adds missing names;",
                  "// comment a line out if the project already defines that name.", ""]
        for title, pins in sections:
            lines += [f"//{title}", *(f"#define {pin.ljust(width)}" for pin in pins), ""]
        lines += [*_c_banner_title_block(" Function Declaration"), *functions, ""]
        lines.append(f"#endif  //{guard}")
        return "\n".join(lines) + "\n", count, len(functions)

    text = existing
    if count or functions:
        newline = "\r\n" if "\r\n" in existing else "\n"
        defines = (f"#define {pin.ljust(width)}" for _, pins in sections for pin in pins)
        block = ["// Added by re-export", *defines, *functions, ""]
        at = len(existing)
        ends = [m.start() for m in re.finditer(r"(?m)^[ \t]*#[ \t]*endif", existing)]
        if ends and re.search(rf"(?m)^[ \t]*#[ \t]*ifndef[ \t]+{guard}\b", existing):
            at = ends[-1]  # 放在 include guard 裡面
        head = existing[:at]
        if head and not head.endswith("\n"):
            head += newline
        text = head + newline.join(block) + newline + existing[at:]
    text = _add_section_titles(text, guard, names)
    return (None if text == existing else text), count, len(functions)


def generate_c(
    config: PowerSeqConfig,
    output_filename: str | None = None,
    *,
    include_file: str = "_user.h",
    var_name: str | None = None,
) -> str:
    """
    產生 power.c 風格韌體 C 原始碼。
    output_filename 決定 #ifndef guard 與函式前綴；未提供時用 power / POWER_C。
    """
    if output_filename:
        guard, prefix, default_var = _filename_to_c_names(output_filename)
    else:
        guard, prefix, default_var = "POWER_C", "power", "power_var"

    var_name = var_name or default_var
    type_name = f"_{var_name}" if var_name.endswith("_var") else f"_{prefix}_var"
    if var_name == "power_var":
        type_name = "_power_var"

    node_order = list(config.rails)
    name_to_rail = rail_index(node_order)
    sequenced = [r for r in node_order if r.has_pseqcell]
    time_fields = _collect_used_time_fields(config, sequenced)

    lines: list[str] = []

    lines.extend(_c_file_banner(f"{prefix}.c"))
    lines.append(f"#ifndef {guard}")
    lines.append(f"#define {guard}")
    lines.append("")
    lines.extend(_c_banner_title_block(" Include File"))
    lines.append(f'#include "{include_file}"')
    lines.append(f'#include "{_header_name(output_filename)}"')  # 腳位定義
    lines.append("")
    params = getattr(config, "parameters", None) or []
    if params:
        lines.extend(_c_banner_title_block(" Parameter Define"))
        w_pname = max(len(p.name) for p in params)
        for p in params:
            lines.append(f"#define {p.name.ljust(w_pname)} {p.value}")
        lines.append("")
        lines.extend(_c_resize_notes(node_order))
    lines.extend(_c_size_macro_block(node_order, params))
    lines.extend(_c_banner_title_block(" Global Veriables Declare"))
    lines.append("typedef struct")
    lines.append("{")

    # 群組（vector）收合成一行陣列宣告（在 bit 0 處），其餘 bit 不再各自宣告。
    # internal 只有 Hi 條件，宣告為 UINT8 純值；no-cell output 不進結構。
    heads = [r for r in node_order
             if _has_struct_member(r) and (r.group_base is None or r.bit_index == 0)]
    # 型別、名稱、[大小] 各佔一欄
    decls = [_decl_parts(r, config.parameters) for r in heads]
    w_type, w_name, w_sub = (max((len(d[i]) for d in decls), default=0) for i in range(3))
    for member_type, name, sub in decls:
        lines.append(f"    {member_type.ljust(w_type)} {name.ljust(w_name)}{sub.ljust(w_sub)};")

    if time_fields:
        w_tf = max(len(f) for f in time_fields)
        lines.append("    struct")
        lines.append("    {")
        for f in time_fields:
            lines.append(f"        UINT8 {f.ljust(w_tf)}:1;")
        lines.append("    }time_isr;")
        lines.append("    struct")
        lines.append("    {")
        for f in time_fields:
            lines.append(f"        UINT8 {f.ljust(w_tf)}:1;")
        lines.append("    }time;")

    lines.append(f"}}{type_name};")
    lines.append("")

    lines.append(f"{type_name} {var_name};")
    lines.append("")

    # Init function
    lines.extend(_c_banner_doc_block(
        f" {prefix}_Init()",
        [
            " Description: Variable Initialization",
            " Input:     None",
            " Return:    None",
        ],
    ))
    lines.append(f"void {prefix}_Init(void)")
    lines.append("{")
    lines.extend(_c_init_cell_lines(var_name, sequenced, config.parameters))
    if time_fields:
        lines.append("")
        lines.extend(_c_time_init_lines(var_name, time_fields))
    lines.append("}")
    lines.append("")

    # Timer ISRs
    for f in time_fields:
        lines.append(f"void {_isr_name(prefix, f)}(void)")
        lines.append("{")
        lines.append(f"    {var_name}.time_isr.{f} = 1;")
        lines.append("}")
        lines.append("")

    # vector 群組（依序、去重）：base → 該群組的 bit rails（按 bit_index）。供 GPIO 表、handle 迴圈
    # 與 take 的逐元素讀取共用。有腳位的 output／input 才需要表；internal 沒有腳位。
    pinned = [r for r in node_order if r.seq_type in ("output", "input")]
    vector_groups: list[tuple[str, list[PowerRail]]] = []
    seen_bases: set[str] = set()
    for r in pinned:
        if r.group_base is not None and r.group_base not in seen_bases:
            seen_bases.add(r.group_base)
            bits = sorted(
                (x for x in pinned if x.group_base == r.group_base),
                key=lambda x: x.bit_index,
            )
            vector_groups.append((r.group_base, bits))

    # GPIO 參考表（僅在有 vector 時輸出）：把 vector handle 從 N 行收成「表 + for」。
    # 每 bit 是指向腳位資料暫存器的指標（&o_NAME_i／&i_NAME_i，定義在 firmware header）。
    if vector_groups:
        lines.extend(_c_banner_title_block(" GPIO Reference Table"))
        # 表名、[大小]、`=` 與結尾 `};` 各自對齊
        tables = []
        for base, bits in vector_groups:
            dims = _dims(bits[0], config.parameters)
            macro_init = None
            if bits[0].dim_params:
                family = "PWRSEQ_GRID" if len(dims) > 1 else "PWRSEQ_PINS"
                macro_init = f"{family}({', '.join(dims)}, {pin_macro(base, bits[0].seq_type)})"
            tables.append((f"{internal_sig(base)}_gpio", _subscript(*dims), dims, bits, macro_init))
        w_tbl = max(len(tbl) for tbl, *_ in tables)
        w_decl = max(len(decl) for _, decl, *_ in tables)
        w_init = max((len(init) for *_, init in tables if init), default=0)
        for tbl, decl, dims, bits, macro_init in tables:
            head = f"static volatile uint32_t* const {tbl.ljust(w_tbl)}{decl.ljust(w_decl)} = "
            if macro_init:
                lines.append(f"{head}{{ {macro_init.ljust(w_init)} }};")
                continue
            entries = [f"&{pin_macro(b.name, b.seq_type)}" for b in bits]  # 無維度參數＝1 維
            lines.append(f"{head}{{ {', '.join(entries)} }};")
        lines.append("")

    # mainLoop（All 歸約的輔助函式於渲染完畢後插在此行之前，見下方）
    helper_at = len(lines)
    lines.append(f"void {prefix}_mainLoop(void)")
    lines.append("{")
    lines.append("UINT32 IRQ = m_oemsys_getIrq();")
    lines.append("")

    for f in time_fields:
        lines.append(f"    if ({var_name}.time_isr.{f})")
        lines.append("    {")
        lines.append("        m_oemsys_IrqDis();")
        lines.append(f"        {var_name}.time_isr.{f} = 0;")
        lines.append("        m_oemsys_setIrq(IRQ);")
        lines.append(f"        {var_name}.time.{f} = 1;")
        lines.append("    }")
        lines.append("")

    lines.append(_C_HANDLER_BEGIN)

    w_cell = max((len(_c_member(r, config.parameters)) for r in sequenced), default=0)
    helpers: dict[str, list[str]] = {}
    scalar_renderer = _CCond(var_name, name_to_rail, params=config.parameters, helpers=helpers)

    def _renderer_for(r: PowerRail) -> _CCond:
        """純量 → 無迴圈的渲染器；vector 元素 → 迴圈內（for r）的渲染器。"""
        if r.group_base is None:
            return scalar_renderer
        return _loop_renderer(r, var_name, name_to_rail, config.parameters, helpers)

    # 依 rails 順序寫入（不做拓撲排序；後寫者被讀取時為上一拍值，見 ROADMAP 已知差異）。
    # 維度向量的條件只取 head（bit0），整組以 for 迴圈輸出（其餘 bit 的條件不生效）。
    for r in node_order:
        if not _has_struct_member(r) or (r.group_base is not None and r.bit_index != 0):
            continue
        renderer = _renderer_for(r)
        kinds = ("hi", "lo", "force") if r.has_pseqcell else ("hi",)
        branches = _slice_branches(r, kinds, name_to_rail, renderer, config.parameters)
        if r.has_pseqcell and r.group_base is None:
            s = _c_member(r, config.parameters)
            _emit_branches(lines, "    ", branches, lambda p: [
                f"{var_name}.{s.ljust(w_cell)}.hi.condition    = {p['hi']};",
                f"{var_name}.{s.ljust(w_cell)}.lo.condition    = {p['lo']};",
                f"{var_name}.{s.ljust(w_cell)}.force.condition = {p['force']};",
            ])
            lines.append("")
        elif r.has_pseqcell:
            base = internal_sig(r.group_base)
            axes = _loop_axes(r, config.parameters)
            sub = _subscript(*(v for v, _ in axes))
            _emit_loop(lines, "    ", axes, lambda pad: _emit_branches(lines, pad, branches, lambda p: [
                f"{var_name}.{base}{sub}.hi.condition    = {p['hi']};",
                f"{var_name}.{base}{sub}.lo.condition    = {p['lo']};",
                f"{var_name}.{base}{sub}.force.condition = {p['force']};",
            ]))
            lines.append("")
        elif r.group_base is None:
            _emit_branches(lines, "    ", branches,
                           lambda p: [f"{var_name}.{_c_member(r, config.parameters)} = {p['hi']};"])
            lines.append("")
        else:
            base = internal_sig(r.group_base)
            axes = _loop_axes(r, config.parameters)
            sub = _subscript(*(v for v, _ in axes))
            _emit_loop(lines, "    ", axes, lambda pad: _emit_branches(
                lines, pad, branches, lambda p: [f"{var_name}.{base}{sub} = {p['hi']};"]))
            lines.append("")

    # pwrcell_handle：非 vector 逐行（引數對齊，維持原樣）；vector 收成 GPIO 表 + for 迴圈。
    # 迴圈 body 同構、只差 GPIO：time 引數（arg_hi/arg_lo）全 bit 共用，取 bit 0 代表整組。
    scalar_specs = [
        {
            "member": _c_member(r, config.parameters),
            "arg_hi": _pulse_time_expr(getattr(r, "pulse_hi", "default") or "default", var_name),
            "arg_lo": _pulse_time_expr(getattr(r, "pulse_lo", "default") or "default", var_name),
            "gpio": f"&{pin_macro(r.name, r.seq_type)}",
        }
        for r in sequenced
        if r.group_base is None
    ]
    w_m = max((len(h["member"]) for h in scalar_specs), default=0)
    w_ah = max((len(h["arg_hi"]) for h in scalar_specs), default=0)
    w_al = max((len(h["arg_lo"]) for h in scalar_specs), default=0)
    w_g = max((len(h["gpio"]) for h in scalar_specs), default=0)

    scalar_iter = iter(scalar_specs)
    emitted_bases: set[str] = set()
    for r in sequenced:
        if r.group_base is None:
            h = next(scalar_iter)
            lines.append(
                f"    pwrcell_handle(&{var_name}.{h['member'].ljust(w_m)}, "
                f"{h['arg_hi'].ljust(w_ah)}, {h['arg_lo'].ljust(w_al)}, {h['gpio'].ljust(w_g)});"
            )
        elif r.group_base not in emitted_bases:
            emitted_bases.add(r.group_base)
            base = internal_sig(r.group_base)
            axes = _loop_axes(r, config.parameters)
            sub = _subscript(*(v for v, _ in axes))
            arg_hi = _pulse_time_expr(getattr(r, "pulse_hi", "default") or "default", var_name)
            arg_lo = _pulse_time_expr(getattr(r, "pulse_lo", "default") or "default", var_name)
            _emit_loop(lines, "    ", axes, lambda pad: lines.append(
                f"{pad}pwrcell_handle(&{var_name}.{base}{sub}, "
                f"{arg_hi}, {arg_lo}, {base}_gpio{sub});"
            ), braces=False)

    lines.append(_C_HANDLER_END)
    lines.append("")

    # no-cell output：每拍依 Hi 條件直接驅動腳位（不經 pwrcell、不做邊緣偵測）。
    for r in node_order:
        if not _is_no_cell_output(r) or (r.group_base is not None and r.bit_index != 0):
            continue
        renderer = _renderer_for(r)
        branches = _slice_branches(r, ("hi",), name_to_rail, renderer, config.parameters)
        if r.group_base is None:
            macro = pin_macro(r.name, r.seq_type)
            _emit_branches(lines, "    ", branches, lambda p: [
                f"if ({p['hi']}) {macro} = 1; else {macro} = 0;",
            ])
        else:
            base = internal_sig(r.group_base)
            axes = _loop_axes(r, config.parameters)
            sub = _subscript(*(v for v, _ in axes))
            _emit_loop(lines, "    ", axes, lambda pad: _emit_branches(lines, pad, branches, lambda p: [
                f"if ({p['hi']}) *{base}_gpio{sub} = 1;",
                f"else *{base}_gpio{sub} = 0;",
            ]))
            lines.append("")

    # All 歸約輔助函式：只在有用到時輸出，位於 mainLoop 之前（此時才知道用到哪些）。
    if helpers:
        block = _c_banner_title_block(" Take Reduction Helpers")
        for body in helpers.values():
            block.extend(body)
            block.append("")
        lines[helper_at:helper_at] = block
    lines.extend(_c_time_clear_lines(var_name, time_fields))
    lines.append("}")
    lines.append(f"#endif  //{guard}")
    lines.append("")

    return "\n".join(lines)
