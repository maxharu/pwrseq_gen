"""維度向量的降階材質化（階段F，模擬器先行）。

Verilog 靠 generate-for + genvar 保持符號化；純量後端（模擬器／之後的 C／Draw.io／Excel）
沒有 genvar，必須在具體維度尺寸下把向量**攤成逐元素**。本模組做這件「攤開」：

- slice：依具體元素索引命中分支（否則 else 扁平條件），複用 resolve_condition。
- take：依 take_expr 的 row-major 扁平幾何（`i = row*M + col`）展成具體 Level/Cond/Group。

產出的 CondTree 只含 Const/Level/Cond/Not/Group/AnyGroup（無 TakeRef），現有純量
`_SimCond` 可直接求值。元素索引幾何與 Verilog 共用 take 模型（條件語意單一來源）。
"""
from __future__ import annotations

from core.cond_ir import (
    CONDITION_KINDS,
    AnyGroup,
    Cond,
    Const,
    Group,
    Level,
    Not,
    TakeRef,
    resolve_condition,
)
from core.naming import pin_macro
from core.param_expr import eval_width
from core.take_expr import ALL, SAME


def elem_name(base: str, index: int) -> str:
    """向量元素的扁平名：base[i]（2D 的 i 為 row-major row*M+col）。"""
    return f"{base}[{index}]"


def _size(name: str, params) -> int:
    """維度大小符號 → 具體整數（複用 width 公式求值）。"""
    return eval_width(name, params)


def _eval_index(expr: str, gv_row: int | None, gv_col: int | None) -> int:
    """take 的索引算式（如 gv_row-1、gv_col+2、絕對 0）在具體 genvar 下求值。

    純量 owner 沒有迴圈變數，只有固定索引，因此 gv 為 None 時不放進環境。
    """
    env = {}
    if gv_row is not None:
        env["gv_row"] = gv_row
    if gv_col is not None:
        env["gv_col"] = gv_col
    return eval_width(expr, env)


def _leaf(ref: TakeRef, index: int):
    """被引用 bus 的單一元素葉：use=level→Level，否則→Cond。"""
    name = elem_name(ref.base, index)
    if ref.use in CONDITION_KINDS:
        return Cond(name, ref.use)
    return Level(name)


def _all_hi(axis, size: int) -> int:
    """All 軸的上界索引（含）：有設 upper 用 upper，缺省為 size-1（不限上界）。"""
    return size - 1 if axis.upper is None else axis.upper


def materialize_take(ref: TakeRef, params, gv_row: int | None, gv_col: int | None):
    """把一個 TakeRef 在具體 genvar 下攤成具體 CondTree。

    偏移/指定索引越界 → Const(0)（低）；All 歸約的範圍由尺寸界定、不會越界。
    """
    if ref.ref_ndim == 1:
        n = _size(ref.row_size, params)
        row = ref.row
        if row.kind == ALL:
            idxs = range(row.lower, _all_hi(row, n) + 1)
            return Group(row.op, tuple(_leaf(ref, i) for i in idxs))
        idx = gv_row if row.kind == SAME else _eval_index(row.index, gv_row, gv_col)
        if 0 <= idx < n:
            return _leaf(ref, idx)
        return Const(0)

    if ref.ref_ndim == 2:
        r_size = _size(ref.row_size, params)
        m = _size(ref.col_size, params)
        row, col = ref.row, ref.col
        row_all = row.kind == ALL
        col_all = col.kind == ALL
        if row_all and col_all:
            if row.op != col.op:
                raise ValueError("All row 與 All col 的歸約 op 需一致")
            leaves = tuple(
                _leaf(ref, rr * m + cc) for rr in range(r_size) for cc in range(m)
            )
            return Group(row.op, leaves)
        if row_all and not col_all:
            raise ValueError("All row 搭配逐 col 為跨步歸約，尚不支援")
        base_r = gv_row if row.kind == SAME else _eval_index(row.index, gv_row, gv_col)
        if col_all:
            leaves = tuple(_leaf(ref, base_r * m + cc) for cc in range(col.lower, _all_hi(col, m) + 1))
            return Group(col.op, leaves)
        c_idx = gv_col if col.kind == SAME else _eval_index(col.index, gv_row, gv_col)
        if 0 <= base_r < r_size and 0 <= c_idx < m:
            return _leaf(ref, base_r * m + c_idx)
        return Const(0)

    raise ValueError(f"ref_ndim 僅支援 1/2: {ref.ref_ndim}")


def take_reduction(ref: TakeRef, params, gv_row: int | None, gv_col: int | None):
    """`use=level` 的 ALL 取法 → 匯流排歸約描述 `(base, row, lo, hi, op)`；否則 None。

    供純量後端（Draw.io）用 `|base[hi:lo]` 記法取代攤開的 N 葉：
    - row=None → 1D 或 2D 雙 All 的扁平整條 `[hi:lo]`（hi=N-1）。
    - row=int  → 2D row 固定（Same/Specific）+ col All，`[row][hi:lo]`（hi=col 維度-1）。
    回 None 的情形（交回 `materialize_take` 攤開）：use≠level、單一元素（Same/Specific）、
    跨步歸約（All row + 逐 col）、或 2D 雙 All 兩軸 op 不一致。
    """
    if ref.use != "level":
        return None
    if ref.ref_ndim == 1:
        if ref.row.kind != ALL:
            return None
        n = _size(ref.row_size, params)
        return (ref.base, None, ref.row.lower, _all_hi(ref.row, n), ref.row.op)
    if ref.ref_ndim == 2:
        row, col = ref.row, ref.col
        if row.kind == ALL and col.kind == ALL:
            if row.op != col.op:
                return None
            n = _size(ref.row_size, params) * _size(ref.col_size, params)
            return (ref.base, None, 0, n - 1, row.op)
        if row.kind == ALL or col.kind != ALL:
            return None  # 跨步歸約 / 單一元素
        m = _size(ref.col_size, params)
        base_r = gv_row if row.kind == SAME else _eval_index(row.index, gv_row, gv_col)
        return (ref.base, base_r, col.lower, _all_hi(col, m), col.op)
    return None


def materialize_tree(tree, params, gv_row: int | None, gv_col: int | None, take_handler=None):
    """遞迴重建 CondTree，把每個 TakeRef 葉換成具體材質化結果；其餘節點原樣保留。

    take_handler：可選的 TakeRef 降階器（簽名 `(ref, params, gv_row, gv_col)`）。預設 None →
    用 `materialize_take` 攤成具體 Level/Cond/Group。純量後端可傳入自訂器（如 Draw.io 的歸約記法）。
    """
    if isinstance(tree, TakeRef):
        if take_handler is not None:
            return take_handler(tree, params, gv_row, gv_col)
        return materialize_take(tree, params, gv_row, gv_col)
    if isinstance(tree, Group):
        return Group(tree.op, tuple(materialize_tree(i, params, gv_row, gv_col, take_handler)
                                    for i in tree.items), tree.inv)
    if isinstance(tree, AnyGroup):
        return AnyGroup(tuple(materialize_tree(g, params, gv_row, gv_col, take_handler)
                              for g in tree.groups))
    if isinstance(tree, Not):
        return Not(materialize_tree(tree.operand, params, gv_row, gv_col, take_handler))
    return tree


def branch_source(head, gv_row: int, gv_col: int | None):
    """依具體索引命中 slice 分支的條件來源（ConditionConfig），否則回 head 自己（else 扁平）。"""
    for sg in getattr(head, "slices", None) or []:
        idx = gv_row if getattr(sg, "axis", "row") == "row" else gv_col
        if idx in sg.rows:
            return sg.cond
    return head


def take_out_of_range(ref: TakeRef, params, gv_row: int | None, gv_col: int | None) -> list[str]:
    """單一元素取法（Same／Specific）在具體 genvar 下的越界描述；界內（或 All 範圍）回 []。

    與 materialize_take 同一套索引幾何，但回傳越界原因而非攤成 Const(0)，供 validator 報錯。
    """
    out: list[str] = []
    if ref.ref_ndim == 1:
        if ref.row.kind != ALL:
            n = _size(ref.row_size, params)
            idx = gv_row if ref.row.kind == SAME else _eval_index(ref.row.index, gv_row, gv_col)
            if not 0 <= idx < n:
                out.append(f"row index {idx} out of range 0..{n - 1}")
        return out
    if ref.ref_ndim == 2:
        if ref.row.kind != ALL:
            r_size = _size(ref.row_size, params)
            r_idx = gv_row if ref.row.kind == SAME else _eval_index(ref.row.index, gv_row, gv_col)
            if not 0 <= r_idx < r_size:
                out.append(f"row index {r_idx} out of range 0..{r_size - 1}")
        if ref.col.kind != ALL:
            c_size = _size(ref.col_size, params)
            c_idx = gv_col if ref.col.kind == SAME else _eval_index(ref.col.index, gv_row, gv_col)
            if not 0 <= c_idx < c_size:
                out.append(f"col index {c_idx} out of range 0..{c_size - 1}")
    return out


def resolve_elem_condition(head, kind: str, name_to_rail: dict, params,
                           gv_row: int, gv_col: int | None, take_handler=None):
    """維度向量 head 的 kind 條件在元素 (gv_row, gv_col) 的具體 CondTree。

    先依 slice 命中分支（否則 else），走 resolve_condition（語意單一來源），
    再把結果樹內的 TakeRef 以此元素的 genvar 材質化（take_handler 可改寫降階方式）。
    """
    src = branch_source(head, gv_row, gv_col)
    tree = resolve_condition(src, kind, name_to_rail)
    return materialize_tree(tree, params, gv_row, gv_col, take_handler)


def unflatten(bit_index: int, dim_params: list[str], params) -> tuple[int, int | None]:
    """扁平 bit 索引 → (gv_row, gv_col)：2D 為 row-major（gv_row=i//M、gv_col=i%M）。"""
    if len(dim_params) >= 2:
        m = eval_width(dim_params[1], params)
        return (bit_index // m, bit_index % m)
    return (bit_index, None)


def rail_pin_macro(rail, params) -> str:
    """rail 的腳位巨集名；2 維向量元素為 `o_BASE_row_col`（改小第 2 維不會重新編號）。"""
    if rail.group_base is not None and len(rail.dim_params) >= 2:
        row, col = unflatten(rail.bit_index, rail.dim_params, params)
        return f"{pin_macro(rail.group_base, rail.seq_type)}_{row}_{col}"
    return pin_macro(rail.name, rail.seq_type)


def elem_label(base: str, bit_index: int, dim_params: list[str], params) -> str:
    """向量元素的反扁平顯示名：1D → base[i]、2D → base[row][col]（row-major、0-based）。

    純量後端（schemdraw／drawio）共用的顯示格式器，讓括號式標籤只有一份邏輯、不漂移。
    """
    gv_row, gv_col = unflatten(bit_index, dim_params, params)
    if gv_col is None:
        return f"{base}[{gv_row}]"
    return f"{base}[{gv_row}][{gv_col}]"


def tree_for_rail(rail, kind: str, name_to_rail: dict, params, take_handler=None):
    """任一 rail 的 kind 條件的具體 CondTree（純量後端共用的降階入口，單一來源）。

    維度向量元素 base[i]：以 head（bit0）的符號條件在 (gv_row,gv_col) 材質化（含 slice/take）；
    其餘 rail：resolve_condition 後 materialize_tree（無 take 時恆等，與既有行為 byte 相同）。
    take_handler：可選的 TakeRef 降階器（見 materialize_tree）；None → 預設攤開。
    """
    if getattr(rail, "group_base", None) is not None and getattr(rail, "dim_params", None):
        head = name_to_rail.get(f"{rail.group_base}[0]", rail)
        gv_row, gv_col = unflatten(rail.bit_index, rail.dim_params, params)
        return resolve_elem_condition(head, kind, name_to_rail, params, gv_row, gv_col,
                                      take_handler)
    return materialize_tree(resolve_condition(rail, kind, name_to_rail), params,
                            None, None, take_handler)
