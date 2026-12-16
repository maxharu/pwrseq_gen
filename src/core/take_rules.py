"""take 取法規則表（對照 PseqGeneratorNewFunction.txt §3.4 / §3.5 / §6）。

單一來源：給定「輸出維度 × 被引用維度」，枚舉合法的取法形狀（UI 下拉選項）、
預設形狀、以及「形狀 + 數字(n/m) ←→ take dict」的雙向映射。

本模組只在 take dict 層工作（dict 格式對齊 core.take_expr.take_from_dict），
不新增節點型別、不碰 emission。非法組合（§3.4 輸出缺軸不得用 gv_col、
§3.5 跨步 All-row）一律不列入 take_forms，等同 UI 隱藏。

genvar 名稱約定需與 codegen.verilog_generator 的 GV_ROW/GV_COL 一致。
"""
from dataclasses import dataclass, field

GV_ROW = "gv_row"
GV_COL = "gv_col"

# ---- 形狀 id ----
REL_ROW = "rel_row"                    # 1 維：相對偏移 gv_row±n
ABS_ROW = "abs_row"                    # 1 維：指定絕對 k
ALL_ROW_AND = "all_row_and"            # 1 維：&oneDim
ALL_ROW_OR = "all_row_or"              # 1 維：|oneDim
ROWOFF_SPEC_COL = "rowoff_spec_col"    # 2 維：row 偏移 + Specific col m
ROWOFF_ALLCOL_OR = "rowoff_allcol_or"  # 2 維：row 偏移 + All col OR
ROWOFF_ALLCOL_AND = "rowoff_allcol_and"  # 2 維：row 偏移 + All col AND
ROWOFF_COLOFF = "rowoff_coloff"        # 2 維(輸出2維)：row 偏移 + col 偏移 gv_col±m
ABS_2D = "abs_2d"                      # 2 維：指定絕對 row 索引 n + col 索引 m（純量 owner 的固定索引）
ABS_ALLCOL_OR = "abs_allcol_or"        # 2 維（純量 owner）：固定 row 索引 n + All col OR
ABS_ALLCOL_AND = "abs_allcol_and"      # 2 維（純量 owner）：固定 row 索引 n + All col AND


@dataclass(frozen=True)
class TakeForm:
    """一個取法形狀：id、顯示標籤、需要哪些數字欄（(欄位名, 標籤) 清單）。"""
    id: str
    label: str
    needs: tuple = field(default_factory=tuple)


_FORMS = {
    REL_ROW: TakeForm(REL_ROW, "Relative offset", (("n", "Offset"),)),
    ABS_ROW: TakeForm(ABS_ROW, "Absolute", (("n", "Index"),)),
    # 1D All 的 n 是 row 下界：|oneDim[NUM_ROW-1 : n]，n=0 即整條 bus
    ALL_ROW_AND: TakeForm(ALL_ROW_AND, "All AND", (("n", "Lower"),)),
    ALL_ROW_OR: TakeForm(ALL_ROW_OR, "All OR", (("n", "Lower"),)),
    ROWOFF_SPEC_COL: TakeForm(ROWOFF_SPEC_COL, "Row + col index",
                              (("n", "Row offset"), ("m", "Col index"))),
    # All col 的 m 是 col 下界：|bus[base*C + C-1 : base*C + m]，m=0 即整列連續窗（複用 m slot）
    ROWOFF_ALLCOL_OR: TakeForm(ROWOFF_ALLCOL_OR, "Row + all col OR",
                               (("n", "Row offset"), ("m", "Col lower"))),
    ROWOFF_ALLCOL_AND: TakeForm(ROWOFF_ALLCOL_AND, "Row + all col AND",
                                (("n", "Row offset"), ("m", "Col lower"))),
    ROWOFF_COLOFF: TakeForm(ROWOFF_COLOFF, "Row + col offset",
                            (("n", "Row offset"), ("m", "Col offset"))),
    ABS_2D: TakeForm(ABS_2D, "Absolute row+col", (("n", "Row index"), ("m", "Col index"))),
    # 純量 owner 沒有 gv_row，row 是固定索引；col 下界複用 m slot（同 ROWOFF_ALLCOL_*）
    ABS_ALLCOL_OR: TakeForm(ABS_ALLCOL_OR, "Abs row + all col OR",
                            (("n", "Row index"), ("m", "Col lower"))),
    ABS_ALLCOL_AND: TakeForm(ABS_ALLCOL_AND, "Abs row + all col AND",
                             (("n", "Row index"), ("m", "Col lower"))),
}


def all_forms() -> list[TakeForm]:
    """全部取法形狀（與 out/dep 維度無關），供 UI 量測下拉的統一寬度。"""
    return list(_FORMS.values())


def take_forms(out_ndim: int, dep_ndim: int) -> list[TakeForm]:
    """回合法取法形狀清單（§3.4/§3.5 已收斂）。dep 0 維回空（直接引用）。"""
    if dep_ndim <= 0:
        return []
    if out_ndim == 0:  # 純量 owner 沒有 gv 迴圈變數：固定索引，或對 All 軸歸約
        ids = [ABS_ROW, ALL_ROW_AND, ALL_ROW_OR] if dep_ndim == 1 else [ABS_2D, ABS_ALLCOL_OR, ABS_ALLCOL_AND]
        return [_FORMS[i] for i in ids]
    if dep_ndim == 1:
        return [_FORMS[i] for i in (REL_ROW, ABS_ROW, ALL_ROW_AND, ALL_ROW_OR)]
    # dep 2 維
    ids = [ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND]
    if out_ndim == 2:  # 輸出有 gv_col 才可 col 偏移（§3.4）
        ids.append(ROWOFF_COLOFF)
    ids.append(ABS_2D)  # 2 維固定索引（Q5：沒有 Take 的絕對引用也轉成此形狀）
    return [_FORMS[i] for i in ids]


def default_form(out_ndim: int, dep_ndim: int) -> tuple[str | None, int, int]:
    """預設形狀 (form_id, n, m)。dep 0 維回 (None, 0, 0)。

    純量 owner（out 0 維）沒有 gv 迴圈變數，預設為固定索引 0（Q3/Q8）。
    有維度 owner：1D 依賴取同位（oneDim[gv_row]）；2D 依賴 owner 為 2D 時取同位
    （twoDim[gv_row*C + gv_col]），owner 為 1D 時維持 col 索引 0（Q4 a）。
    """
    if dep_ndim <= 0:
        return (None, 0, 0)
    if out_ndim == 0:
        return (ABS_ROW, 0, 0) if dep_ndim == 1 else (ABS_2D, 0, 0)
    if dep_ndim == 1:
        return (REL_ROW, 0, 0)            # oneDim[gv_row]
    if out_ndim == 2:
        return (ROWOFF_COLOFF, 0, 0)      # twoDim[gv_row*C + gv_col]
    return (ROWOFF_SPEC_COL, 0, 0)        # twoDim[gv_row*C + 0]


def default_take(out_ndim: int, dep_ndim: int) -> dict | None:
    """預設形狀轉成 take dict（加入引用時寫入，Q4 a）。dep 0 維回 None。"""
    form_id, n, m = default_form(out_ndim, dep_ndim)
    return form_to_take(form_id, n, m)


def _row_expr(n: int) -> str:
    if n == 0:
        return GV_ROW
    return f"{GV_ROW}+{n}" if n > 0 else f"{GV_ROW}{n}"


def _col_expr(m: int) -> str:
    if m == 0:
        return GV_COL
    return f"{GV_COL}+{m}" if m > 0 else f"{GV_COL}{m}"


_UPPER_FORMS = frozenset({ALL_ROW_AND, ALL_ROW_OR, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND,
                          ABS_ALLCOL_OR, ABS_ALLCOL_AND})


def has_upper_bound(form_id: str | None) -> bool:
    """形狀是否有 All 軸的上界（1D 全 AND/OR 的 row、2D row 偏移＋全 col 的 col）。"""
    return form_id in _UPPER_FORMS


def form_to_take(form_id: str | None, n: int = 0, m: int = 0, upper: int | None = None) -> dict | None:
    """形狀 + 數字 → take dict（對齊 take_expr.take_from_dict）。None/直接引用回 None。

    upper 只作用於形狀的 All 軸（1D row、2D col）；None＝不限上界，不寫出 key。
    """
    if form_id is None:
        return None
    if upper is not None and form_id not in _UPPER_FORMS:
        raise ValueError(f"形狀 {form_id!r} 沒有 All 軸，不可設上界")
    if form_id == REL_ROW:
        return {"row": {"kind": "specific", "index": _row_expr(n)}}
    if form_id == ABS_ROW:
        return {"row": {"kind": "specific", "index": str(n)}}
    if form_id in (ALL_ROW_AND, ALL_ROW_OR):
        row = {"kind": "all", "op": "and" if form_id == ALL_ROW_AND else "or"}
        if n:
            row["lower"] = n  # 只在非零時寫入，與未設下界的舊輸出一致
        if upper is not None:
            row["upper"] = upper
        return {"row": row}
    if form_id == ROWOFF_SPEC_COL:
        return {"row": {"kind": "specific", "index": _row_expr(n)},
                "col": {"kind": "specific", "index": str(m)}}
    if form_id in (ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ABS_ALLCOL_OR, ABS_ALLCOL_AND):
        col = {"kind": "all", "op": "or" if form_id in (ROWOFF_ALLCOL_OR, ABS_ALLCOL_OR) else "and"}
        if m:
            col["lower"] = m  # col 下界，只在非零時寫入（m=0 的輸出與舊格式不變）
        if upper is not None:
            col["upper"] = upper
        row_index = str(n) if form_id in (ABS_ALLCOL_OR, ABS_ALLCOL_AND) else _row_expr(n)
        return {"row": {"kind": "specific", "index": row_index}, "col": col}
    if form_id == ROWOFF_COLOFF:
        return {"row": {"kind": "specific", "index": _row_expr(n)},
                "col": {"kind": "specific", "index": _col_expr(m)}}
    if form_id == ABS_2D:
        return {"row": {"kind": "specific", "index": str(n)},
                "col": {"kind": "specific", "index": str(m)}}
    raise ValueError(f"未知的 take 形狀: {form_id!r}")


def _parse_offset(expr: str, gv: str) -> int:
    """'gv_row' → 0；'gv_row-1' → -1；'gv_row+2' → 2。"""
    if expr == gv:
        return 0
    return int(expr[len(gv):])


def take_to_form(take: dict | None) -> tuple[str | None, int, int]:
    """take dict → (form_id, n, m)，供下拉回填。None/空 → (None, 0, 0)。

    舊鍵 `lo` 直接拒絕（回報為無效的已存取法），不靜默讀成 0（Q13 a）。
    """
    if not take:
        return (None, 0, 0)
    row = take.get("row") or {}
    col = take.get("col")
    if "lo" in row or (col is not None and "lo" in col):
        raise ValueError("take 的下界鍵 'lo' 已改名為 'lower'，請改寫舊檔")
    rkind = row.get("kind", "same")
    # row 偏移值 n（same 視為 0；specific 相對解析；absolute 由下方另記）
    if col is None:
        # 1 維 dep
        if rkind == "all":
            lower = int(row.get("lower", 0))
            return (ALL_ROW_AND if row.get("op") == "and" else ALL_ROW_OR, lower, 0)
        idx = str(row.get("index", GV_ROW))
        if rkind == "same" or idx.startswith(GV_ROW):
            return (REL_ROW, _parse_offset(idx or GV_ROW, GV_ROW), 0)
        return (ABS_ROW, int(idx), 0)
    # 2 維 dep：row 為相對偏移，或 ABS_2D 的固定 row 索引（不以 gv_row 開頭）
    ridx = str(row.get("index", GV_ROW)) if rkind != "same" else GV_ROW
    ckind = col.get("kind", "same")
    if rkind == "specific" and not ridx.startswith(GV_ROW):
        if col.get("kind") == "all":  # 純量 owner：固定 row + All col
            lower = int(col.get("lower", 0))
            return (ABS_ALLCOL_AND if col.get("op") == "and" else ABS_ALLCOL_OR, int(ridx), lower)
        cidx = str(col.get("index", ""))
        if ckind != "specific" or cidx.startswith(GV_COL):
            raise ValueError("2 維固定 row 索引需搭配固定 col 索引")
        return (ABS_2D, int(ridx), int(cidx))
    n = _parse_offset(ridx, GV_ROW) if ridx.startswith(GV_ROW) else 0
    if ckind == "all":
        lower = int(col.get("lower", 0))  # col 下界回填 m slot
        return (ROWOFF_ALLCOL_AND if col.get("op") == "and" else ROWOFF_ALLCOL_OR, n, lower)
    cidx = str(col.get("index", GV_COL)) if ckind != "same" else GV_COL
    if ckind == "same" or cidx.startswith(GV_COL):
        return (ROWOFF_COLOFF, n, _parse_offset(cidx, GV_COL))
    return (ROWOFF_SPEC_COL, n, int(cidx))


def take_upper(take: dict | None) -> int | None:
    """All 軸的上界（缺省 None＝不限上界）；非 All 形狀回 None。

    1 維看 row；2 維看 col（row 恆為偏移，不支援上界）。
    """
    if not take:
        return None
    row = take.get("row") or {}
    col = take.get("col")
    axis = row if col is None else col
    if axis.get("kind") != "all" or axis.get("upper") is None:
        return None
    return int(axis["upper"])
