"""
Cell-centric Draw.io export: one grid cell per output rail.

Each block is self-contained (inputs / cond labels → local AND/OR → PSEQCELL → output name).
Cross-cell references use Verilog-style cond signal names ({internal_sig}_{hi|lo}).
Force cond is not drawn.
"""
from __future__ import annotations

import math
import random
import string
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.dom import minidom

from core.cond_ir import AnyGroup, CondVisitor, Group, Not, TakeRef, resolve_condition
from core.config_models import PowerRail, PowerSeqConfig
from core.naming import internal_sig
from core.take_expr import ALL, SAME
from core.vector_lower import elem_label, materialize_take, take_reduction, tree_for_rail
from drawio.drawio_export_options import DrawioExportOptions
from drawio.drawio_geometry import (
    _GATE_STYLE_OR,
    _PSEQCELL_STYLE_H_DEB,
    _PSEQCELL_STYLE_INNER,
    _PSEQCELL_STYLE_L_DEB,
    _PSEQCELL_STYLE_O,
    AND_GATE_H,
    AND_GATE_W,
    CELL_GROUP_H,
    CELL_GROUP_W,
    CELL_H_DEB_H,
    CELL_H_DEB_W,
    CELL_H_DEB_Y,
    CELL_INNER_H,
    CELL_INNER_W,
    CELL_L_DEB_H,
    CELL_L_DEB_W,
    CELL_L_DEB_Y,
    CELL_O_H,
    CELL_O_W,
    CELL_O_X,
    CELL_O_Y,
    GAP,
    GRID,
    INPUT_LABEL_H,
    OR_GATE_H,
    OR_GATE_W,
    STROKE_DEFAULT,
    STROKE_HI,
    STROKE_LO,
    _deb_port_label,
    _escape_xml,
    _intra_child_gate_style,
    _intra_merge_gate_style,
)

LABEL_W = 100
LABEL_H = INPUT_LABEL_H
COND_COLOR = "rgb(166, 128, 184)"
BLOCK_PAD = GRID
BLOCK_MIN_H = 0
COL_GAP = 0
ROW_GAP = 0
OUT_LABEL_W = 100
GATE_CELL_GAP = GAP
LABEL_STACK_STEP = 20
GROUP_STACK_GAP = 0
AND_TREE_THRESHOLD = 8
EXPORT_CHAR_PT = 8.0
EXPORT_WIRE_PAD = 0
EXPORT_WIRE_MIN = 0


def _snap_grid(value: float, step: int = GRID) -> int:
    """Snap coordinate to step grid (Cell top-left aligns to 40pt)."""
    return int(round(value / step) * step)


def _snap_grid_up(value: float, step: int = GRID) -> int:
    """Round up to step grid (export wire reserve must not shrink below formula)."""
    return int(math.ceil(float(value) / step) * step)


def _display_lines(display: str) -> list[str]:
    """輸出/網名顯示字串切行：維度向量的範圍後綴（以兩空白＋'(' 起）移到第二行；純量/無後綴單行。"""
    sep = "  ("
    i = display.find(sep)
    if i < 0:
        return [display]
    return [display[:i], "(" + display[i + len(sep):]]


def _out_label_w(display: str) -> int:
    """輸出名／網名標籤寬度：依顯示字串放大避免長名在 whiteSpace=wrap 下折行。
    多行（範圍後綴換行）只需容得下較長那行。放得進 OUT_LABEL_W 的短名原樣回傳
    （既有 golden byte 不變），超過才向上對齊格線。"""
    text_w = max(
        int(math.ceil(len(line) * EXPORT_CHAR_PT + EXPORT_WIRE_PAD))
        for line in _display_lines(display)
    )
    if text_w <= OUT_LABEL_W:
        return OUT_LABEL_W
    return _snap_grid_up(text_w)


def _term_label_w(text: str) -> int:
    """詞項（輸入/條件）標籤寬：短名維持 LABEL_W、長名向上對齊格線，避免 whiteSpace=wrap 折行。"""
    text_w = int(math.ceil(len(text) * EXPORT_CHAR_PT + EXPORT_WIRE_PAD))
    if text_w <= LABEL_W:
        return LABEL_W
    return _snap_grid_up(text_w)


def _leftmost_label_w(terms: list["_Term"]) -> int:
    """一個群組最左側標籤欄的寬：單項直連＝該項；單閘（<門檻）＝全項最大；串接＝左 lane 最大。"""
    n = len(terms)
    if n == 0:
        return LABEL_W
    lane = terms if n < AND_TREE_THRESHOLD else terms[: (n + 1) // 2]
    return max(_term_label_w(t.text) for t in lane)


_STYLE_LABEL = (
    "text;html=1;whiteSpace=wrap;strokeColor=none;fillColor=none;"
    "align=right;verticalAlign=middle;rounded=0;"
)
_STYLE_OUTPUT = (
    "text;html=1;whiteSpace=wrap;strokeColor=none;fillColor=none;"
    "align=left;verticalAlign=middle;rounded=0;"
)
_STYLE_EDGE = (
    "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;"
    "html=1;exitX=1;exitY=0.5;exitDx=0;exitDy=0;"
    "entryX=0;entryY=0.5;entryDx=0;entryDy=0;entryPerimeter=0;"
    "strokeColor=%s;endArrow=classic;endFill=1;"
)
_STYLE_O_OUT = (
    "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;"
    "html=1;exitX=1;exitY=0.5;exitDx=0;exitDy=0;endArrow=classic;endFill=1;"
)


def _cond_html(name: str) -> str:
    return (
        f'<b><font style="color: {COND_COLOR};">'
        f"{_escape_xml(name)}</font></b>"
    )


def _export_edge_label(name: str) -> str:
    return (
        '<b style="font-size: 12px; text-align: right; white-space: normal;">'
        f'<font style="color: {COND_COLOR};">{_escape_xml(name)}</font></b>'
    )


def _input_html(name: str) -> str:
    return f'<span style="text-align: left;">{_escape_xml(name)}</span>'


@dataclass
class _Term:
    text: str
    is_cond: bool = False


@dataclass
class _Builder:
    root: ET.Element
    next_id: int = 2

    def vid(self) -> str:
        i = self.next_id
        self.next_id += 1
        return str(i)

    def vertex(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        style: str,
        value: str = "",
        parent: str = "1",
    ) -> str:
        eid = self.vid()
        cell = ET.SubElement(
            self.root,
            "mxCell",
            {
                "id": eid,
                "parent": parent,
                "style": style,
                "value": value,
                "vertex": "1",
            },
        )
        ET.SubElement(
            cell,
            "mxGeometry",
            {
                "x": str(x),
                "y": str(y),
                "width": str(w),
                "height": str(h),
                "as": "geometry",
            },
        )
        return eid

    def edge(
        self,
        src: str,
        tgt: str,
        *,
        stroke: str = STROKE_DEFAULT,
        value: str = "",
    ) -> str:
        eid = self.vid()
        attrs: dict[str, str] = {
            "id": eid,
            "parent": "1",
            "style": _STYLE_EDGE % stroke,
            "edge": "1",
            "source": src,
            "target": tgt,
        }
        if value:
            attrs["value"] = value
        cell = ET.SubElement(self.root, "mxCell", attrs)
        ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        return eid


@dataclass
class _GroupPlan:
    """一個 group 要怎麼畫：閘的種類（`op`）、整組要不要反相（`inv`）、以及輸入項。

    `op` / `inv` 跟著樹一起傳下去，而不是讓版面那層拿 group 索引回查 `PowerRail`：
    `any_group` 會丟掉畫不出來的整組，丟掉之後索引就對不回原始模型了。
    """

    op: str
    inv: bool
    terms: list[_Term]


@dataclass(frozen=True)
class _ReduceRef:
    """Draw.io-local 葉：`use=level` 的 ALL take 歸約，以匯流排範圍記法呈現。

    row=None → 1D／2D 整條 `[hi:lo]`；row=int → 2D row 固定 `[row][hi:lo]`。
    只有 Draw.io 的 handler 會產生它、只有 `_DrawioCond`／`_CondSignalKeys` 會收到它。
    """
    base: str
    row: int | None
    lo: int
    hi: int
    op: str

    def accept(self, visitor):
        return visitor.reduce_ref(self)


def _drawio_take_handler(ref, params, gv_row, gv_col):
    """Draw.io 的 TakeRef 降階：ALL 歸約（use=level）→ `_ReduceRef`，其餘回退攤開。"""
    desc = take_reduction(ref, params, gv_row, gv_col)
    if desc is None:
        return materialize_take(ref, params, gv_row, gv_col)
    base, row, lo, hi, op = desc
    return _ReduceRef(base, row, lo, hi, op)


def _elem_display(name: str, name_to_rail: dict[str, PowerRail], params) -> str:
    """節點顯示名：維度向量元素 → base[row][col]/base[i]（反扁平）；否則原 name。"""
    r = name_to_rail.get(name)
    if r is not None and r.group_base is not None and r.dim_params:
        return elem_label(r.group_base, r.bit_index, r.dim_params, params)
    return name


def _cond_signal_display(
    name: str, kind: str, name_to_rail: dict[str, PowerRail], params
) -> str:
    """hi/lo 條件訊號顯示字串：向量元素 → bus[row][col]_hi；否則 internal_sig(name)_hi。

    匯出端（被引用 rail 的紫標）與消費端（引用者的輸入標籤）共用此函式，兩側字串一致——
    Draw.io 的 block 自足、靠標籤文字對應，不靠跨 cell 走線。
    """
    r = name_to_rail.get(name)
    if r is not None and r.group_base is not None and r.dim_params:
        return f"{elem_label(r.group_base, r.bit_index, r.dim_params, params).lower()}_{kind}"
    return f"{internal_sig(name)}_{kind}"


_REDUCE_SYM = {"and": "&", "or": "|"}


def _axis_index_token(t, gv: str) -> str:
    """單軸索引 token：SAME→gv（row/col）；SPECIFIC→index 內 gv_row/gv_col 換成 row/col。"""
    if t.kind == SAME:
        return gv
    return t.index.replace("gv_row", "row").replace("gv_col", "col")


def _all_hi_token(axis, size_token: str) -> str:
    """All 軸的上界 token：有設 upper 用數字，缺省為 size-1（不限上界）。"""
    return size_token + "-1" if axis.upper is None else str(axis.upper)


def _take_symbol_label(node: TakeRef) -> str:
    """維度向量 TakeRef → Draw.io 符號索引標籤（row/col 當 genvar、2D 用 [row][col]）。

    use=hi/lo → base 小寫加後綴（vccvnn_en_hi[row]）；use=level → base 原樣（VCCVNN_PG[row]）。
    ALL 歸約沿用匯流排記法 {&,|}base[hi:lower]（尺寸符號化，hi 缺省為 size-1）；2D 無歸約用雙中括號、不扁平化。
    """
    base = f"{node.base.lower()}_{node.use}" if node.use in ("hi", "lo") else node.base
    row, col = node.row, node.col
    if node.ref_ndim == 1:
        if row.kind == ALL:
            return f"{_REDUCE_SYM[row.op]}{base}[{_all_hi_token(row, str(node.row_size))}:{row.lower}]"
        return f"{base}[{_axis_index_token(row, 'row')}]"
    # 2D
    if row.kind == ALL and col.kind == ALL:
        return f"{_REDUCE_SYM[row.op]}{base}[{node.row_size}*{node.col_size}-1:0]"
    if col.kind == ALL:
        rowtok = _axis_index_token(row, "row")
        return f"{_REDUCE_SYM[col.op]}{base}[{rowtok}][{_all_hi_token(col, str(node.col_size))}:{col.lower}]"
    return f"{base}[{_axis_index_token(row, 'row')}][{_axis_index_token(col, 'col')}]"


class _DrawioCond(CondVisitor):
    """把 CondTree 渲染成每個 group 的 `_GroupPlan`。

    畫不出來的葉節點一律回 None，由 `group` 濾掉：常數不需要閘輸入、不在 config 裡的
    依賴沒有對應元件、Force 條件則整個不畫。
    """

    def __init__(self, valid: set[str], name_to_rail: dict[str, PowerRail], params):
        self.valid = valid
        self.name_to_rail = name_to_rail
        self.params = params

    def const(self, value: int) -> _Term | None:
        return None

    def level(self, name: str) -> _Term | None:
        if name not in self.valid:
            return None
        dep = self.name_to_rail.get(name)
        # internal 以準位形（無後綴）呈現，但用 cond 紫色（與 xxx_hi/lo 同一套樣式）。
        is_cond = dep is not None and dep.seq_type == "internal"
        return _Term(_elem_display(name, self.name_to_rail, self.params), is_cond=is_cond)

    def cond(self, name: str, kind: str) -> _Term | None:
        if kind == "force":
            return None
        return _Term(
            _cond_signal_display(name, kind, self.name_to_rail, self.params),
            is_cond=True,
        )

    def invert(self, operand: _Term | None) -> _Term | None:
        if operand is None:
            return None
        if not isinstance(operand, _Term):
            raise NotImplementedError(
                "Draw.io 僅支援 2 層閘：反相巢狀閘（take 與其他依賴混用）尚未支援"
            )
        if operand.text.startswith("~"):
            # ¬¬A = A：單項 group 的整組反相會疊在單項 inv 上，不摺掉就會畫出 `~~A`
            return _Term(operand.text[1:], operand.is_cond)
        return _Term(f"~{operand.text}", operand.is_cond)

    def group(self, op: str, items: list[_Term | None], inv: bool) -> _GroupPlan:
        if any(it is not None and not isinstance(it, _Term) for it in items):
            raise NotImplementedError(
                "Draw.io 僅支援 2 層閘：take 與其他依賴混用產生的巢狀閘尚未支援"
            )
        terms = [t for t in items if t is not None]
        if inv and len(terms) == 1:
            # 只剩一項時沒有 merge 閘可以掛反相泡泡，而且 ¬(op(A)) 對 and/or/xor 都等於 ¬A，
            # 所以把反相下推到該項的標籤（`~` 前綴，與單項 inv 同一套畫法）。
            return _GroupPlan(op, False, [self.invert(terms[0])])
        return _GroupPlan(op, inv, terms)

    def any_group(self, groups: list[_GroupPlan]) -> list[_GroupPlan]:
        return [g for g in groups if g.terms]

    def reduce_ref(self, node: _ReduceRef) -> _Term:
        sym = "|" if node.op == "or" else "&"
        idx = (f"[{node.hi}:{node.lo}]" if node.row is None
               else f"[{node.row}][{node.hi}:{node.lo}]")
        # 引用 internal 以 cond 紫色呈現（與 xxx_hi/lo 同一套樣式）。
        is_cond = any(
            r.seq_type == "internal" and (r.group_base == node.base or r.name == node.base)
            for r in self.name_to_rail.values()
        )
        return _Term(f"{sym}{node.base}{idx}", is_cond=is_cond)

    def take_ref(self, node: TakeRef) -> _Term:
        # 維度向量收合：直接以符號索引渲染（row/col 當 genvar），不先材質化。
        is_cond = node.use in ("hi", "lo") or any(
            r.seq_type == "internal" and r.group_base == node.base
            for r in self.name_to_rail.values()
        )
        return _Term(_take_symbol_label(node), is_cond=is_cond)


class _CondSignalKeys(CondVisitor):
    """蒐集條件樹引用到的 (節點, hi|lo)，用來決定哪些 xxx_hi / xxx_lo 要拉線出來。"""

    def const(self, value: int) -> list[tuple[str, str]]:
        return []

    def level(self, name: str) -> list[tuple[str, str]]:
        return []

    def cond(self, name: str, kind: str) -> list[tuple[str, str]]:
        return [(name, kind)] if kind in ("hi", "lo") else []

    def invert(self, operand: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return operand

    def group(
        self, op: str, items: list[list[tuple[str, str]]], inv: bool
    ) -> list[tuple[str, str]]:
        return [key for item in items for key in item]

    def reduce_ref(self, node: _ReduceRef) -> list[tuple[str, str]]:
        return []  # 歸約記法只在 use=level，無 hi/lo 條件訊號要匯出

    def take_ref(self, node):
        raise NotImplementedError(
            "dim-vector take 已由 vector_lower 材質化，不應抵達 Draw.io visitor（安全網）"
        )

    def any_group(
        self, groups: list[list[tuple[str, str]]]
    ) -> list[tuple[str, str]]:
        return [key for group in groups for key in group]


def _exported_hilo_keys(config: PowerSeqConfig) -> set[tuple[str, str]]:
    """(dep_rail, hi|lo) referenced as cond by any consumer output."""
    name_to_rail = {r.name: r for r in config.rails}
    params = config.parameters
    collector = _CondSignalKeys()
    keys: set[tuple[str, str]] = set()
    for tgt in config.rails:
        if tgt.seq_type != "output":
            continue
        for hl in ("hi", "lo"):
            tree = tree_for_rail(tgt, hl, name_to_rail, params, _drawio_take_handler)
            keys.update(tree.accept(collector))
    return keys


def _and_columns(n: int) -> int:
    if n < 2:
        return 0
    if n < AND_TREE_THRESHOLD:
        return 1
    return 2


def _effective_stack_inputs(n: int) -> int:
    if n <= 0:
        return 0
    if n < AND_TREE_THRESHOLD:
        return n
    left = (n + 1) // 2
    right = n // 2
    return max(left, right + 1)


def _or_columns(n: int) -> int:
    if n < 2:
        return 0
    if n < AND_TREE_THRESHOLD:
        return 1
    return 2


def _gate_depth(groups: list[list[str]]) -> int:
    """Horizontal gate columns: widest intra-group tree + inter-group OR (not summed per group)."""
    nonempty = [g for g in groups if g]
    if not nonempty:
        return 0
    max_and = max(_and_columns(len(g)) for g in nonempty)
    return max_and + _or_columns(len(nonempty))


def _group_vertical_extents(hl: str, n_terms: int) -> tuple[int, int]:
    """(extent_above, extent_below) from anchor center — above = −Y, below = +Y."""
    if n_terms <= 0:
        return 0, 0
    label_half = LABEL_H // 2
    gate_half = AND_GATE_H // 2
    if n_terms == 1:
        return label_half, label_half
    if n_terms < AND_TREE_THRESHOLD:
        stack = label_half + max(0, n_terms - 1) * LABEL_STACK_STEP
        gate = max(gate_half, label_half)
        if hl == "hi":
            return stack, gate
        return gate, stack
    stack = label_half + max(0, _effective_stack_inputs(n_terms) - 1) * LABEL_STACK_STEP
    if hl == "hi":
        return stack, gate_half
    return gate_half, stack


def _stacked_groups_extent(hl: str, group_sizes: list[int]) -> int:
    """Extra vertical span for groups 1..n-1 stacked beyond group 0 (touching bboxes)."""
    if len(group_sizes) <= 1:
        return 0
    extra = 0
    for n in group_sizes[1:]:
        above, below = _group_vertical_extents(hl, n)
        extra += above + below
    return extra


def _group_branch_attach_right(gate_right: float, n_groups: int) -> float:
    """Right edge of each group's merge / single gate column (OR is GAP further right)."""
    if n_groups < 2:
        return gate_right
    return gate_right - OR_GATE_W - GAP


def _merge_lane_label_w(right_terms: list[_Term]) -> int:
    """Label column width for inputs wired directly into merge (40pt grid)."""
    if not right_terms:
        return LABEL_W
    max_len = max(len(t.text) for t in right_terms)
    text_w = max_len * EXPORT_CHAR_PT + EXPORT_WIRE_PAD
    return _snap_grid_up(max(LABEL_W, int(math.ceil(text_w))))


def _child_merge_channel(right_terms: list[_Term]) -> int:
    """Horizontal gap child output → merge input: GAP + label column + GAP (40pt grid)."""
    label_w = _merge_lane_label_w(right_terms)
    return _snap_grid_up(GAP + label_w + GAP)


def _drawio_normalize(node):
    """把材質化後可能出現的巢狀 group 壓成 Draw.io 的 2 層形式（OR-of-ANDs）。

    - 同 op 的子 group 併入父 group（OR∘OR、AND∘AND 皆可攤平）。
    - 父未反相且只剩單一子 group → 以子取代父（op 對單一運算元是 identity）；
      take 的 All 歸約（如 col-All OR）材質化成 `Group(or, leaves)`，單獨當依賴時即屬此例。
    其餘（不同 op 的真巢狀，例如 AND 群組同時含一般依賴與 OR take）維持原樣，
    交由 `_DrawioCond` 以明確錯誤擋下（Draw.io 閘佈局僅支援 2 層）。
    """
    if isinstance(node, AnyGroup):
        return AnyGroup(tuple(_drawio_normalize(g) for g in node.groups))
    if isinstance(node, Not):
        return Not(_drawio_normalize(node.operand))
    if isinstance(node, Group):
        items = [_drawio_normalize(i) for i in node.items]
        flat: list = []
        for it in items:
            if isinstance(it, Group) and it.op == node.op and not it.inv:
                flat.extend(it.items)
            else:
                flat.append(it)
        if len(flat) == 1 and not node.inv and isinstance(flat[0], (Group, AnyGroup)):
            return flat[0]
        return Group(node.op, tuple(flat), node.inv)
    return node


def _parse_path_group_terms(
    rail: PowerRail,
    hl: str,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
) -> list[_GroupPlan]:
    raw = (cond_trees[hl] if cond_trees is not None
           else tree_for_rail(rail, hl, name_to_rail, params, _drawio_take_handler))
    tree = _drawio_normalize(raw)
    if not isinstance(tree, AnyGroup):
        return []  # 完全沒有 group（條件退化成常數），沒有閘要畫
    return tree.accept(_DrawioCond(valid, name_to_rail, params))


def _intra_group_gate_width(terms: list[_Term]) -> int:
    n = len(terms)
    if n < 2:
        return 0
    if n < AND_TREE_THRESHOLD:
        return AND_GATE_W
    mid = (n + 1) // 2
    return AND_GATE_W + _child_merge_channel(terms[mid:]) + AND_GATE_W


def _max_leftmost_label_w(
    rail: PowerRail,
    kinds: tuple[str, ...],
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
) -> int:
    """區塊最左側標籤欄要預留的寬：取 hi/lo 各群組 `_leftmost_label_w` 的最大值（下限 LABEL_W）。"""
    w = LABEL_W
    for hl in kinds:
        for p in _parse_path_group_terms(rail, hl, name_to_rail, valid, params, cond_trees):
            w = max(w, _leftmost_label_w(p.terms))
    return w


def _path_horizontal_gate_width(
    rail: PowerRail,
    hl: str,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
) -> int:
    parsed = _parse_path_group_terms(rail, hl, name_to_rail, valid, params, cond_trees)
    if not parsed:
        return 0
    intra = max(_intra_group_gate_width(p.terms) for p in parsed)
    if len(parsed) < 2:
        return intra
    or_cols = _or_columns(len(parsed))
    or_w = or_cols * OR_GATE_W + max(0, or_cols - 1) * GAP
    return intra + GAP + or_w


def _group_left_x(
    branch_attach_right: float,
    n_terms: int,
    *,
    child_merge_channel: int = 2 * GAP,
) -> float:
    if n_terms <= 1:
        return branch_attach_right - LABEL_W
    if n_terms < AND_TREE_THRESHOLD:
        return branch_attach_right - AND_GATE_W - GAP - LABEL_W
    merge_gx = branch_attach_right - AND_GATE_W
    child_gx = merge_gx - AND_GATE_W - child_merge_channel
    return child_gx - GAP - LABEL_W


def _export_wire_extra_for_name(export_name: str) -> int:
    """Horizontal segment gate→Deb must fit the purple export label (40pt grid)."""
    text_w = len(export_name) * EXPORT_CHAR_PT + EXPORT_WIRE_PAD
    raw = max(EXPORT_WIRE_MIN, int(math.ceil(text_w - GATE_CELL_GAP)))
    return _snap_grid_up(raw)


def _max_export_wire_extra(
    rail: PowerRail,
    exported_hilo: set[tuple[str, str]],
    name_to_rail: dict[str, PowerRail],
    params,
) -> int:
    extra = 0
    for hl in ("hi", "lo"):
        if (rail.name, hl) not in exported_hilo:
            continue
        name = _cond_signal_display(rail.name, hl, name_to_rail, params)
        extra = max(extra, _export_wire_extra_for_name(name))
    return extra


def _effective_group_sizes(
    rail: PowerRail,
    hl: str,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
) -> list[int]:
    """垂直排版用的「有效群組大小」。

    收合分支（cond_trees 提供）：用符號 `_GroupPlan` 項數。
    維度向量元素（舊路徑）：用材質化後的 `_GroupPlan` 項數。
    其餘 rail：沿用原始 `get_hi/lo_groups()` 的大小（與既有 golden byte 完全一致）。
    """
    if cond_trees is not None:
        parsed = _parse_path_group_terms(rail, hl, name_to_rail, valid, params, cond_trees)
        return [len(p.terms) for p in parsed]
    if rail.group_base is not None and rail.dim_params:
        parsed = _parse_path_group_terms(rail, hl, name_to_rail, valid, params)
        return [len(p.terms) for p in parsed]
    groups = rail.get_hi_groups() if hl == "hi" else rail.get_lo_groups()
    return [len(g) for g in groups]


def _max_stack_from_sizes(sizes: list[int]) -> int:
    return max((_effective_stack_inputs(s) for s in sizes), default=0)


def _block_vertical_layout(
    hi_count: int,
    lo_count: int,
    *,
    hi_group_sizes: list[int] | None = None,
    lo_group_sizes: list[int] | None = None,
) -> tuple[int, int, int]:
    """Return (top_extent, bottom_extent, block_height). Hi stacks up, Lo stacks down."""
    h_deb_center = CELL_H_DEB_Y + CELL_H_DEB_H // 2
    l_deb_center = CELL_L_DEB_Y + CELL_L_DEB_H // 2
    hi_sizes = hi_group_sizes or []
    lo_sizes = lo_group_sizes or []

    top_extent = 0
    if hi_count > 0:
        top_extent = (
            _stacked_groups_extent("hi", hi_sizes)
            + h_deb_center
            - LABEL_H // 2
            + max(0, hi_count - 1) * LABEL_STACK_STEP
        )

    bottom_extent = 0
    if lo_count > 0:
        bottom_extent = (
            _stacked_groups_extent("lo", lo_sizes)
            + CELL_GROUP_H
            - l_deb_center
            + LABEL_H // 2
            + max(0, lo_count - 1) * LABEL_STACK_STEP
        )

    block_h = max(
        BLOCK_MIN_H,
        BLOCK_PAD * 2 + top_extent + CELL_GROUP_H + bottom_extent,
    )
    return top_extent, bottom_extent, block_h


def _cell_y_in_block(
    oy: float,
    hi_count: int,
    hi_group_sizes: list[int] | None = None,
) -> float:
    if hi_count <= 0:
        return oy + BLOCK_PAD
    h_deb_center = CELL_H_DEB_Y + CELL_H_DEB_H // 2
    return (
        oy
        + BLOCK_PAD
        + _stacked_groups_extent("hi", hi_group_sizes or [])
        - h_deb_center
        + LABEL_H // 2
        + max(0, hi_count - 1) * LABEL_STACK_STEP
    )


def _path_has_gate(groups: list[list[str]]) -> bool:
    return len(groups) >= 2 or any(len(g) >= 2 for g in groups)


def _is_gate_only(rail: PowerRail) -> bool:
    """gate-only block（無 Power Cell）：internal 與 no-cell output 皆屬此類。"""
    return rail.seq_type in ("internal", "output") and not rail.has_pseqcell


def _cell_left_region(
    rail: PowerRail,
    exported_hilo: set[tuple[str, str]],
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None,
) -> int:
    """Power Cell 左側（標籤欄＋閘＋匯出走線）佔寬；cell 左緣 = ox + BLOCK_PAD + 此值。"""
    gate_w = max(
        _path_horizontal_gate_width(rail, "hi", name_to_rail, valid, params, cond_trees),
        _path_horizontal_gate_width(rail, "lo", name_to_rail, valid, params, cond_trees),
    )
    # 收合分支 block 自足、不畫匯出紫標，不需保留匯出走線寬度。
    wire_extra = (0 if cond_trees is not None
                  else _max_export_wire_extra(rail, exported_hilo, name_to_rail, params))
    label_col = _max_leftmost_label_w(
        rail, ("hi", "lo"), name_to_rail, valid, params, cond_trees)
    return label_col + (GAP + gate_w if gate_w > 0 else 0) + GATE_CELL_GAP + wire_extra


def _estimate_block_size(
    rail: PowerRail,
    exported_hilo: set[tuple[str, str]],
    *,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
    display: str | None = None,
) -> tuple[int, int]:
    out_label = display if display is not None else _elem_display(rail.name, name_to_rail, params)
    if _is_gate_only(rail):
        return _estimate_internal_block_size(
            rail, name_to_rail, valid, params, cond_trees=cond_trees, display=out_label)
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params, cond_trees)
    lo_sizes = _effective_group_sizes(rail, "lo", name_to_rail, valid, params, cond_trees)
    hi_count = _max_stack_from_sizes(hi_sizes)
    lo_count = _max_stack_from_sizes(lo_sizes)
    left = _cell_left_region(rail, exported_hilo, name_to_rail, valid, params, cond_trees)
    _, _, block_h = _block_vertical_layout(
        hi_count,
        lo_count,
        hi_group_sizes=hi_sizes,
        lo_group_sizes=lo_sizes,
    )
    w = (
        BLOCK_PAD
        + left
        + CELL_GROUP_W
        + GAP
        + _out_label_w(out_label)
        + BLOCK_PAD
    )
    return w, block_h


@dataclass
class _BlockSpec:
    """一個要畫的 block。

    rail：Power Cell 物理屬性來源（純量＝該 rail；維度向量＝head/bit0）。
    display：輸出名標籤文字（None → 由 `_elem_display(rail.name)` 推，維持純量既有行為）。
    cond_trees：None → 走既有材質化路徑（純量 byte 不變）；dict{hi,lo} → 維度向量收合分支的
                符號條件樹（含 TakeRef），由 `_parse_path_group_terms` 等直接吃、不再材質化。
    """
    rail: PowerRail
    display: str | None = None
    cond_trees: dict[str, object] | None = None


def _int_set_str(vals: list[int]) -> str:
    """具體索引集合 → 字串：單一 k；連續 a..b；非連續列舉 i,j,k。"""
    idx = sorted(set(vals))
    if len(idx) == 1:
        return str(idx[0])
    if idx == list(range(idx[0], idx[-1] + 1)):
        return f"{idx[0]}..{idx[-1]}"
    return ",".join(str(i) for i in idx)


def _axis_range_label(cov: tuple[str, list[int] | None], size_sym: str) -> str:
    """一根維度軸涵蓋範圍的字串（slice 與 else 共用）。

    ("full", None)  → 整軸 0..SIZE-1
    ("only", ints)  → slice 綁定的具體索引（連續縮範圍、單一直接、非連續列舉）
    ("except", ints)→ else：整軸扣掉 slice 索引；能折成 `k..SIZE-1`（移除前綴）就折，否則 except 式
    """
    kind, vals = cov
    if kind == "full" or not vals:
        return f"0..{size_sym}-1"
    if kind == "only":
        return _int_set_str(vals)
    excl = sorted(set(vals))
    if excl == list(range(len(excl))):  # 移除開頭連續段 {0..k-1} → k..SIZE-1
        return f"{len(excl)}..{size_sym}-1"
    return f"0..{size_sym}-1 except {{{','.join(str(i) for i in excl)}}}"


def _branch_display(
    head: PowerRail, *, sliced_axis: str | None, axis_indices: list[int] | None, is_else: bool
) -> str:
    """收合 block 的輸出名：維度軸一律符號 [row]/[row][col]＋範圍後綴（slice 與 else 同格式）。"""
    dims = head.dim_params
    slices = getattr(head, "slices", None) or []
    axis_names = ("row", "col")
    tokens, ranges = [], []
    for ax in range(len(dims)):
        axname = axis_names[ax]
        if not is_else:
            cov = (("only", list(axis_indices)) if axname == sliced_axis else ("full", None))
        else:
            excl = sorted({i for sg in slices
                           if getattr(sg, "axis", "row") == axname for i in sg.rows})
            cov = ("except", excl) if excl else ("full", None)
        tokens.append(f"[{axname}]")
        ranges.append(f"{axname}: {_axis_range_label(cov, dims[ax])}")
    return f"{head.group_base}{''.join(tokens)}  ({'; '.join(ranges)})"


def _vector_branch_specs(head: PowerRail, name_to_rail: dict[str, PowerRail]) -> list[_BlockSpec]:
    """維度向量 head → 每個 slice 分支一個 _BlockSpec（slice 群組們＋else）。"""
    specs: list[_BlockSpec] = []
    for sg in getattr(head, "slices", None) or []:
        trees = {hl: resolve_condition(sg.cond, hl, name_to_rail) for hl in ("hi", "lo")}
        display = _branch_display(head, sliced_axis=getattr(sg, "axis", "row"),
                                  axis_indices=sg.rows, is_else=False)
        specs.append(_BlockSpec(head, display, trees))
    trees = {hl: resolve_condition(head, hl, name_to_rail) for hl in ("hi", "lo")}
    display = _branch_display(head, sliced_axis=None, axis_indices=None, is_else=True)
    specs.append(_BlockSpec(head, display, trees))
    return specs


def _block_specs(config: PowerSeqConfig) -> list[_BlockSpec]:
    """宣告序的 block spec：純量/非維度照舊（cond_trees=None）；維度向量 head 展開成分支。"""
    name_to_rail = {r.name: r for r in config.rails}
    specs: list[_BlockSpec] = []
    for rail in config.rails:
        if rail.seq_type not in ("output", "internal"):
            continue
        if rail.group_base is not None and rail.dim_params:
            if rail.bit_index != 0:
                continue  # 非 head 的扁平元素不各自成塊（收合）
            specs.extend(_vector_branch_specs(rail, name_to_rail))
        else:
            specs.append(_BlockSpec(rail))
    return specs


def _declaration_order_outputs(config: PowerSeqConfig) -> list[PowerRail]:
    return [r for r in config.rails if r.seq_type == "output"]


def _label_y_for_input(hl: str, anchor_y: float, index: int) -> float:
    """First label aligns with gate/deb input; later labels stack ±20pt (Hi up, Lo down)."""
    base = anchor_y - LABEL_H / 2
    step = LABEL_STACK_STEP if hl == "lo" else -LABEL_STACK_STEP
    return base + index * step


def _add_term_label(
    b: _Builder,
    label_x: float,
    y: float,
    term: _Term,
    *,
    w: float = LABEL_W,
) -> str:
    val = _cond_html(term.text) if term.is_cond else _input_html(term.text)
    return b.vertex(label_x, y, w, LABEL_H, style=_STYLE_LABEL, value=val)


def _place_gate(
    b: _Builder,
    gate_right: float,
    gy: float,
    w: int,
    h: int,
    style: str,
) -> tuple[str, float]:
    gx = gate_right - w
    gid = b.vertex(gx, gy, w, h, style=style, value="")
    return gid, gx


def _wire_and_branch(
    b: _Builder,
    hl: str,
    plan: _GroupPlan,
    deb_anchor_y: float,
    attach_right: float,
) -> tuple[str, float]:
    """Wire one group (intra AND/OR/XOR); attach_right is the right edge to abut."""
    terms = plan.terms
    if len(terms) == 1:
        # Direct label→Deb: same clearance as gate output→Cell (GATE_CELL_GAP only).
        label_right = attach_right
        lw = _term_label_w(terms[0].text)
        label_x = label_right - lw
        lid = _add_term_label(
            b, label_x, _label_y_for_input(hl, deb_anchor_y, 0), terms[0], w=lw
        )
        return lid, label_x

    gy = deb_anchor_y - AND_GATE_H / 2
    merge_style = _intra_merge_gate_style(plan.op, plan.inv)

    if len(terms) < AND_TREE_THRESHOLD:
        gid, gx = _place_gate(b, attach_right, gy, AND_GATE_W, AND_GATE_H, merge_style)
        lw = max(_term_label_w(t.text) for t in terms)
        label_x = gx - GAP - lw
        for ii, term in enumerate(terms):
            ly = _label_y_for_input(hl, deb_anchor_y, ii)
            lid = _add_term_label(b, label_x, ly, term, w=lw)
            b.edge(lid, gid, stroke=STROKE_DEFAULT)
        return gid, label_x

    # 2-level cascade: child gate (left, 不反相) → merge gate (right；group_inv 時 XNOR/NAND/NOR)。
    mid = (len(terms) + 1) // 2
    left_terms, right_terms = terms[:mid], terms[mid:]

    merge_id, merge_gx = _place_gate(b, attach_right, gy, AND_GATE_W, AND_GATE_H, merge_style)
    merge_lane_w = _merge_lane_label_w(right_terms)
    merge_channel = _child_merge_channel(right_terms)
    child_id, child_gx = _place_gate(
        b,
        merge_gx - merge_channel,
        gy,
        AND_GATE_W,
        AND_GATE_H,
        _intra_child_gate_style(plan.op),
    )

    left_lane_w = max(_term_label_w(t.text) for t in left_terms)
    left_label_x = child_gx - GAP - left_lane_w
    for ii, term in enumerate(left_terms):
        ly = _label_y_for_input(hl, deb_anchor_y, ii)
        lid = _add_term_label(b, left_label_x, ly, term, w=left_lane_w)
        b.edge(lid, child_id, stroke=STROKE_DEFAULT)
    b.edge(child_id, merge_id, stroke=STROKE_DEFAULT)

    right_label_x = merge_gx - GAP - merge_lane_w
    for ii, term in enumerate(right_terms):
        # merge 閘 input 0 保留給 child 輸出（example (2).xml）。
        ly = _label_y_for_input(hl, deb_anchor_y, ii + 1)
        lid = _add_term_label(b, right_label_x, ly, term, w=merge_lane_w)
        b.edge(lid, merge_id, stroke=STROKE_DEFAULT)

    return merge_id, left_label_x


def _wire_or_fanin(
    b: _Builder,
    branch_ids: list[str],
    deb_id: str,
    deb_anchor_y: float,
    gate_right: float,
    stroke: str,
    edge_val: str,
) -> None:
    """Wire OR groups: single OR, or 2-level tree (child OR → merge OR).

    根閘永遠是 OR：`AnyGroup` 沒有 `inv` 欄位，沒有任何資料能讓它變成 NOR。整組反相是
    `Group` 的事，畫在該組自己的閘（或單項時的標籤）上。
    """
    if len(branch_ids) == 1:
        b.edge(branch_ids[0], deb_id, stroke=stroke, value=edge_val)
        return

    gy = deb_anchor_y - OR_GATE_H / 2
    merge_style = _GATE_STYLE_OR

    if len(branch_ids) < AND_TREE_THRESHOLD:
        or_id, _ = _place_gate(b, gate_right, gy, OR_GATE_W, OR_GATE_H, merge_style)
        for bid in branch_ids:
            b.edge(bid, or_id, stroke=STROKE_DEFAULT)
        b.edge(or_id, deb_id, stroke=stroke, value=edge_val)
        return

    # 2-level: child OR (left) → merge OR (right).
    mid = (len(branch_ids) + 1) // 2
    left_ids, right_ids = branch_ids[:mid], branch_ids[mid:]

    merge_id, merge_gx = _place_gate(
        b, gate_right, gy, OR_GATE_W, OR_GATE_H, merge_style
    )
    child_id, _ = _place_gate(
        b,
        merge_gx - OR_GATE_W - 2 * GAP,
        gy,
        OR_GATE_W,
        OR_GATE_H,
        _GATE_STYLE_OR,
    )
    for bid in left_ids:
        b.edge(bid, child_id, stroke=STROKE_DEFAULT)
    b.edge(child_id, merge_id, stroke=STROKE_DEFAULT)
    for bid in right_ids:
        b.edge(bid, merge_id, stroke=STROKE_DEFAULT)
    b.edge(merge_id, deb_id, stroke=stroke, value=edge_val)


def _wire_path_v2(
    b: _Builder,
    rail: PowerRail,
    hl: str,
    deb_id: str,
    deb_anchor_y: float,
    cell_x: float,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    exported_hilo: set[tuple[str, str]],
    params,
    cond_trees: dict[str, object] | None = None,
) -> None:
    """Labels (right-aligned) → gates (OR nearest cell, ANDs left) → Deb."""
    # gate-only（internal 與 no-cell output）只有一條組合路徑、無 Hi/Lo 之分 → 箭頭用黑色而非 Hi 紅。
    if _is_gate_only(rail):
        stroke = STROKE_DEFAULT
    else:
        stroke = STROKE_HI if hl == "hi" else STROKE_LO
    gate_right = cell_x - GATE_CELL_GAP

    parsed_groups: list[_GroupPlan] = _parse_path_group_terms(
        rail, hl, name_to_rail, valid, params, cond_trees
    )

    if not parsed_groups:
        return

    # 收合分支（符號）block 自足、以可讀符號標籤呈現，不畫跨 block 的匯出紫標。
    has_export = cond_trees is None and (rail.name, hl) in exported_hilo
    if has_export:
        gate_right -= _export_wire_extra_for_name(
            _cond_signal_display(rail.name, hl, name_to_rail, params)
        )

    multi_group = len(parsed_groups) >= 2
    branch_attach = _group_branch_attach_right(gate_right, len(parsed_groups))

    branch_ids: list[str] = []
    stack_edge: float | None = None
    for gi, plan in enumerate(parsed_groups):
        terms = plan.terms
        if gi == 0:
            anchor_y = deb_anchor_y
        elif hl == "hi":
            assert stack_edge is not None
            _, below = _group_vertical_extents(hl, len(terms))
            anchor_y = stack_edge - below
        else:
            assert stack_edge is not None
            above, _ = _group_vertical_extents(hl, len(terms))
            anchor_y = stack_edge + above

        attach = branch_attach if multi_group else gate_right
        out_id, _ = _wire_and_branch(b, hl, plan, anchor_y, attach)
        branch_ids.append(out_id)

        above, below = _group_vertical_extents(hl, len(terms))
        if hl == "hi":
            stack_edge = anchor_y - above
        else:
            stack_edge = anchor_y + below

    edge_val = ""
    if has_export:
        edge_val = _export_edge_label(
            _cond_signal_display(rail.name, hl, name_to_rail, params)
        )

    if multi_group:
        _wire_or_fanin(
            b,
            branch_ids,
            deb_id,
            deb_anchor_y,
            gate_right,
            stroke,
            edge_val,
        )
    else:
        b.edge(branch_ids[0], deb_id, stroke=stroke, value=edge_val)


def _add_pseqcell_group(
    b: _Builder,
    rail: PowerRail,
    cell_x: float,
    cell_y: float,
) -> tuple[str, str, str, str]:
    """PSEQCELL.xml geometry; returns (group_id, h_deb_id, l_deb_id, o_id)."""
    group_id = b.vid()
    gcell = ET.SubElement(
        b.root,
        "mxCell",
        {
            "id": group_id,
            "parent": "1",
            "style": "group;points=[[0,0.25,0,0,0],[0,0.75,0,0,0],[1,0.25,0,0,0],[1,0.75,0,0,0]];",
            "value": "",
            "vertex": "1",
            "connectable": "0",
        },
    )
    ET.SubElement(
        gcell,
        "mxGeometry",
        {
            "x": str(cell_x),
            "y": str(cell_y),
            "width": str(CELL_GROUP_W),
            "height": str(CELL_GROUP_H),
            "as": "geometry",
        },
    )

    def part(style: str, val: str, px: float, py: float, pw: float, ph: float) -> str:
        eid = b.vid()
        c = ET.SubElement(
            b.root,
            "mxCell",
            {"id": eid, "parent": group_id, "style": style, "value": val, "vertex": "1"},
        )
        ET.SubElement(
            c,
            "mxGeometry",
            {"x": str(px), "y": str(py), "width": str(pw), "height": str(ph), "as": "geometry"},
        )
        return eid

    part(_PSEQCELL_STYLE_INNER, "", 0, 0, CELL_INNER_W, CELL_INNER_H)
    h_deb_id = part(
        _PSEQCELL_STYLE_H_DEB,
        _deb_port_label("H", rail.cycle_hi, rail.pulse_hi),
        0,
        CELL_H_DEB_Y,
        CELL_H_DEB_W,
        CELL_H_DEB_H,
    )
    l_deb_id = part(
        _PSEQCELL_STYLE_L_DEB,
        _deb_port_label("L", rail.cycle_lo, rail.pulse_lo),
        0,
        CELL_L_DEB_Y,
        CELL_L_DEB_W,
        CELL_L_DEB_H,
    )
    o_id = part(_PSEQCELL_STYLE_O, "O", CELL_O_X, CELL_O_Y, CELL_O_W, CELL_O_H)
    return group_id, h_deb_id, l_deb_id, o_id


def _build_cell_block(
    b: _Builder,
    rail: PowerRail,
    ox: float,
    oy: float,
    bw: int,
    bh: int,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    exported_hilo: set[tuple[str, str]],
    params,
    cond_trees: dict[str, object] | None = None,
    display: str | None = None,
    cell_x: float | None = None,
    cell_y: float | None = None,
) -> None:
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params, cond_trees)
    lo_sizes = _effective_group_sizes(rail, "lo", name_to_rail, valid, params, cond_trees)
    hi_count = _max_stack_from_sizes(hi_sizes)
    out_display = display if display is not None else _elem_display(rail.name, name_to_rail, params)
    out_w = _out_label_w(out_display)
    # cell_x 由格線層給（同欄對齊到一條垂直線）；未給則沿用舊的靠右對齊。
    if cell_x is None:
        cell_x = ox + bw - BLOCK_PAD - out_w - GAP - CELL_GROUP_W
    cell_x = _snap_grid(cell_x)
    # cell_y 由格線層給（同列對齊到一條水平線）；未給則沿用舊的依堆疊推導。
    if cell_y is None:
        cell_y = _cell_y_in_block(oy, hi_count, hi_sizes)
    cell_y = _snap_grid(cell_y)
    h_deb_y = cell_y + CELL_H_DEB_Y + CELL_H_DEB_H / 2
    l_deb_y = cell_y + CELL_L_DEB_Y + CELL_L_DEB_H / 2

    _, h_deb_id, l_deb_id, o_id = _add_pseqcell_group(b, rail, cell_x, cell_y)

    out_lines = _display_lines(out_display)
    out_h = LABEL_H * len(out_lines)
    out_x = cell_x + CELL_O_X + CELL_O_W + GAP
    out_y = cell_y + CELL_O_Y + CELL_O_H / 2 - out_h / 2
    out_id = b.vertex(
        out_x, out_y, out_w, out_h,
        style=_STYLE_OUTPUT,
        value="<br>".join(_escape_xml(ln) for ln in out_lines),
    )
    eid = b.vid()
    ec = ET.SubElement(
        b.root,
        "mxCell",
        {
            "id": eid,
            "parent": "1",
            "style": _STYLE_O_OUT,
            "edge": "1",
            "source": o_id,
            "target": out_id,
        },
    )
    ET.SubElement(ec, "mxGeometry", {"relative": "1", "as": "geometry"})

    if hi_sizes:
        _wire_path_v2(
            b, rail, "hi", h_deb_id, h_deb_y, cell_x,
            name_to_rail, valid, exported_hilo, params, cond_trees,
        )
    if lo_sizes:
        _wire_path_v2(
            b, rail, "lo", l_deb_id, l_deb_y, cell_x,
            name_to_rail, valid, exported_hilo, params, cond_trees,
        )


def _estimate_internal_block_size(
    rail: PowerRail,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
    cond_trees: dict[str, object] | None = None,
    display: str | None = None,
) -> tuple[int, int]:
    """Gate-only block：無 Power Cell、無 Lo；Hi 閘 → 準位形紫色網名標籤。"""
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params, cond_trees)
    hi_count = _max_stack_from_sizes(hi_sizes)
    gate_w = _path_horizontal_gate_width(rail, "hi", name_to_rail, valid, params, cond_trees)
    out_label = display if display is not None else _elem_display(rail.name, name_to_rail, params)
    label_col = _max_leftmost_label_w(rail, ("hi",), name_to_rail, valid, params, cond_trees)
    _, _, block_h = _block_vertical_layout(
        hi_count, 0, hi_group_sizes=hi_sizes, lo_group_sizes=[]
    )
    w = (
        BLOCK_PAD
        + label_col
        + (GAP + gate_w if gate_w > 0 else 0)
        + GATE_CELL_GAP
        + _out_label_w(out_label)
        + BLOCK_PAD
    )
    return w, block_h


def _build_internal_block(
    b: _Builder,
    rail: PowerRail,
    ox: float,
    oy: float,
    bw: int,
    bh: int,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    exported_hilo: set[tuple[str, str]],
    params,
    cond_trees: dict[str, object] | None = None,
    display: str | None = None,
    cell_x: float | None = None,
    cell_y: float | None = None,
    label_cond: bool = True,
) -> None:
    """Gate-only block：Hi 閘 → 名稱標籤（無 Power Cell、無 Lo 路徑）。

    label_cond=True（internal）→ 準位形紫色網名；False（no-cell output）→ output 樣式名稱。"""
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params, cond_trees)
    hi_count = _max_stack_from_sizes(hi_sizes)
    # 以最後一級閘為基準，跟 Power Cell 一致：cell_y 由格線層給（同列水平對齊），
    # 未給則沿用舊的依堆疊推導。網名 Y 中心＝該基準再加 Hi_Deb 錨點偏移。
    if cell_y is None:
        cell_y = _cell_y_in_block(oy, hi_count, hi_sizes)
    net_cy = _snap_grid(cell_y) + CELL_H_DEB_Y + CELL_H_DEB_H / 2
    net_text = display if display is not None else _elem_display(rail.name, name_to_rail, params)
    net_lines = _display_lines(net_text)
    net_w = _out_label_w(net_text)
    net_h = LABEL_H * len(net_lines)
    # net_x（網名左緣）＝ cell_x_col：使最後一級閘右緣對齊同欄 Power Cell 的最後一級閘。
    # 未給則沿用舊的靠右對齊。
    if cell_x is None:
        cell_x = ox + bw - BLOCK_PAD - net_w
    net_x = _snap_grid(cell_x)
    net_y = net_cy - net_h / 2
    label_html = _cond_html if label_cond else _escape_xml
    net_id = b.vertex(
        net_x, net_y, net_w, net_h,
        style=_STYLE_OUTPUT,
        value="<br>".join(label_html(ln) for ln in net_lines),
    )
    if hi_sizes:
        _wire_path_v2(
            b, rail, "hi", net_id, net_cy, net_x,
            name_to_rail, valid, exported_hilo, params, cond_trees,
        )


def _grid_columns(n: int, options: DrawioExportOptions) -> int:
    if options.grid_columns is not None:
        return max(1, min(6, options.grid_columns))
    return max(2, min(6, math.ceil(math.sqrt(n))))


def _random_diagram_id() -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=20))


def generate_drawio(
    config: PowerSeqConfig,
    *,
    options: DrawioExportOptions | None = None,
) -> str:
    """Generate cell-centric Draw.io XML (single page, multi-column grid)."""
    opts = options or DrawioExportOptions.defaults()
    params = config.parameters
    name_to_rail = {r.name: r for r in config.rails}
    valid = set(name_to_rail)
    exported_hilo = _exported_hilo_keys(config)
    # output（Power Cell）先排、internal（gate-only）集中排在下方：internal 另起新的一列。
    all_specs = _block_specs(config)
    out_specs = [s for s in all_specs if s.rail.seq_type == "output"]
    int_specs = [s for s in all_specs if s.rail.seq_type == "internal"]
    specs = out_specs + int_specs

    n = len(specs)
    n_cols = _grid_columns(n, opts) if n else 1
    out_rows = math.ceil(len(out_specs) / n_cols) if out_specs else 0
    slots = list(range(len(out_specs))) + [
        out_rows * n_cols + j for j in range(len(int_specs))
    ]
    cols = [s % n_cols for s in slots]
    rows = [s // n_cols for s in slots]
    n_rows = (slots[-1] // n_cols + 1) if slots else 1

    sizes = [
        _estimate_block_size(
            s.rail, exported_hilo, name_to_rail=name_to_rail, valid=valid, params=params,
            cond_trees=s.cond_trees, display=s.display,
        )
        for s in specs
    ]
    col_widths: list[int] = [0] * n_cols
    row_heights: list[int] = [0] * n_rows
    # 同欄「最後一級閘」對齊一條垂直線（Power Cell 與 internal 一致）：
    # col_max_left = 該欄所有 block 的左側佔寬最大值（含 internal，以其末級閘＋GATE_CELL_GAP 為界）。
    col_max_left: list[int] = [0] * n_cols
    col_max_out: list[int] = [0] * n_cols   # 該欄 output 的最大輸出名寬（cell 右側）
    col_max_net: list[int] = [0] * n_cols   # 該欄 internal 的最大網名寬（net_x 右側）
    # 同列水平對齊：該列各 block 的 cell_y 偏移（相對 oy）最大值。
    row_cell_dy: list[int] = [0] * n_rows
    for s, (w, h), col, row in zip(specs, sizes, cols, rows):
        col_widths[col] = max(col_widths[col], w)
        row_heights[row] = max(row_heights[row], h)
        left = _cell_left_region(
            s.rail, exported_hilo, name_to_rail, valid, params, s.cond_trees)
        col_max_left[col] = max(col_max_left[col], left)
        disp = s.display if s.display is not None else _elem_display(
            s.rail.name, name_to_rail, params)
        if s.rail.has_pseqcell:
            col_max_out[col] = max(col_max_out[col], _out_label_w(disp))
        else:
            # gate-only（internal 與 no-cell output）以 net_x 右側的名寬計
            col_max_net[col] = max(col_max_net[col], _out_label_w(disp))
        hi_sizes = _effective_group_sizes(s.rail, "hi", name_to_rail, valid, params, s.cond_trees)
        dy = _cell_y_in_block(0, _max_stack_from_sizes(hi_sizes), hi_sizes)
        row_cell_dy[row] = max(row_cell_dy[row], int(dy))
    # 欄寬要容得下對齊後版面：cell 左緣 + max(output: CELL+GAP+名寬, internal: 網名寬)。
    for col in range(n_cols):
        right = max(
            CELL_GROUP_W + GAP + col_max_out[col] if col_max_out[col] else 0,
            col_max_net[col],
        )
        if right:
            col_widths[col] = max(
                col_widths[col], BLOCK_PAD + col_max_left[col] + right + BLOCK_PAD)

    col_x = [_snap_grid(opts.margin)]
    for c in range(1, n_cols):
        col_x.append(_snap_grid(col_x[c - 1] + col_widths[c - 1] + COL_GAP))
    row_y = [_snap_grid(opts.margin)]
    for r in range(1, n_rows):
        row_y.append(_snap_grid(row_y[r - 1] + row_heights[r - 1] + ROW_GAP))
    # 同欄 cell/末級閘左緣對齊；同列 cell 水平對齊（cell_y 取該列偏移最大值）。
    cell_x_col = [col_x[c] + BLOCK_PAD + col_max_left[c] for c in range(n_cols)]
    cell_y_row = [row_y[r] + row_cell_dy[r] for r in range(n_rows)]

    page_w = col_x[-1] + col_widths[-1] + opts.margin if n else 827
    page_h = row_y[-1] + row_heights[-1] + opts.margin if n else 1169

    diagram_id = _random_diagram_id()
    mxfile = ET.Element(
        "mxfile",
        {"host": "app.diagrams.net", "agent": "pwrseq_gen", "version": "1.0"},
    )
    diagram = ET.SubElement(
        mxfile,
        "diagram",
        {"name": config.module_name or "Page-1", "id": diagram_id},
    )
    model = ET.SubElement(
        diagram,
        "mxGraphModel",
        {
            "dx": "1200",
            "dy": "800",
            "grid": "1",
            "gridSize": "10",
            "guides": "1",
            "tooltips": "1",
            "connect": "1",
            "arrows": "1",
            "fold": "1",
            "page": "1",
            "pageScale": "1",
            "pageWidth": str(int(page_w)),
            "pageHeight": str(int(page_h)),
            "math": "0",
            "shadow": "0",
        },
    )
    root_el = ET.SubElement(model, "root")
    ET.SubElement(root_el, "mxCell", {"id": "0"})
    ET.SubElement(root_el, "mxCell", {"id": "1", "parent": "0"})

    builder = _Builder(root_el)

    for spec, col, row in zip(specs, cols, rows):
        if _is_gate_only(spec.rail):
            _build_internal_block(
                builder, spec.rail, col_x[col], row_y[row],
                col_widths[col], row_heights[row],
                name_to_rail, valid, exported_hilo, params,
                spec.cond_trees, spec.display, cell_x_col[col], cell_y_row[row],
                label_cond=(spec.rail.seq_type == "internal"),
            )
        else:
            _build_cell_block(
                builder, spec.rail, col_x[col], row_y[row],
                col_widths[col], row_heights[row],
                name_to_rail, valid, exported_hilo, params,
                spec.cond_trees, spec.display, cell_x_col[col], cell_y_row[row],
            )

    rough = ET.tostring(mxfile, encoding="unicode")
    dom = minidom.parseString(rough)
    pretty = dom.documentElement.toprettyxml(indent="  ", encoding=None)
    decl = '<?xml version="1.0" encoding="UTF-8"?>\n'
    if pretty.strip().startswith("<?xml"):
        out = decl + pretty.split("\n", 1)[-1]
    else:
        out = decl + pretty
    return out.replace('"/>', '" />')
