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

from core.cond_ir import AnyGroup, CondVisitor, Group, Not
from core.config_models import PowerRail, PowerSeqConfig
from core.naming import internal_sig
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


def _out_label_w(display: str) -> int:
    """輸出名／網名標籤寬度：依顯示字串長度放大，避免長名（如 2D base[row][col]）
    在 whiteSpace=wrap 下折成兩行。放得進 OUT_LABEL_W 的短名原樣回傳（既有 golden byte 不變），
    超過才向上對齊格線。"""
    text_w = int(math.ceil(len(display) * EXPORT_CHAR_PT + EXPORT_WIRE_PAD))
    if text_w <= OUT_LABEL_W:
        return OUT_LABEL_W
    return _snap_grid_up(text_w)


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

    def take_ref(self, node):
        raise NotImplementedError(
            "dim-vector take 已由 vector_lower 材質化，不應抵達 Draw.io visitor（安全網）"
        )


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
) -> list[_GroupPlan]:
    tree = _drawio_normalize(
        tree_for_rail(rail, hl, name_to_rail, params, _drawio_take_handler)
    )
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


def _path_horizontal_gate_width(
    rail: PowerRail,
    hl: str,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
) -> int:
    parsed = _parse_path_group_terms(rail, hl, name_to_rail, valid, params)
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
) -> list[int]:
    """垂直排版用的「有效群組大小」。

    維度向量元素：用材質化後的 `_GroupPlan` 項數（非 head 的原始群組是空的，必須取材質化結果）；
    其餘 rail：沿用原始 `get_hi/lo_groups()` 的大小（與既有 golden byte 完全一致）。
    """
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


def _estimate_block_size(
    rail: PowerRail,
    exported_hilo: set[tuple[str, str]],
    *,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
) -> tuple[int, int]:
    if rail.seq_type == "internal":
        return _estimate_internal_block_size(rail, name_to_rail, valid, params)
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params)
    lo_sizes = _effective_group_sizes(rail, "lo", name_to_rail, valid, params)
    hi_count = _max_stack_from_sizes(hi_sizes)
    lo_count = _max_stack_from_sizes(lo_sizes)
    gate_w = max(
        _path_horizontal_gate_width(rail, "hi", name_to_rail, valid, params),
        _path_horizontal_gate_width(rail, "lo", name_to_rail, valid, params),
    )
    wire_extra = _max_export_wire_extra(rail, exported_hilo, name_to_rail, params)
    _, _, block_h = _block_vertical_layout(
        hi_count,
        lo_count,
        hi_group_sizes=hi_sizes,
        lo_group_sizes=lo_sizes,
    )
    w = (
        BLOCK_PAD
        + LABEL_W
        + (GAP + gate_w if gate_w > 0 else 0)
        + GATE_CELL_GAP
        + wire_extra
        + CELL_GROUP_W
        + GAP
        + _out_label_w(_elem_display(rail.name, name_to_rail, params))
        + BLOCK_PAD
    )
    return w, block_h


def _declaration_order_outputs(config: PowerSeqConfig) -> list[PowerRail]:
    return [r for r in config.rails if r.seq_type == "output"]


def _declaration_order_blocks(config: PowerSeqConfig) -> list[PowerRail]:
    """宣告序的可畫 block：output（Power Cell）與 internal（gate-only）。"""
    return [r for r in config.rails if r.seq_type in ("output", "internal")]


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
        label_x = label_right - LABEL_W
        lid = _add_term_label(
            b, label_x, _label_y_for_input(hl, deb_anchor_y, 0), terms[0]
        )
        return lid, label_x

    gy = deb_anchor_y - AND_GATE_H / 2
    merge_style = _intra_merge_gate_style(plan.op, plan.inv)

    if len(terms) < AND_TREE_THRESHOLD:
        gid, gx = _place_gate(b, attach_right, gy, AND_GATE_W, AND_GATE_H, merge_style)
        label_x = gx - GAP - LABEL_W
        for ii, term in enumerate(terms):
            ly = _label_y_for_input(hl, deb_anchor_y, ii)
            lid = _add_term_label(b, label_x, ly, term)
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

    left_label_x = child_gx - GAP - LABEL_W
    for ii, term in enumerate(left_terms):
        ly = _label_y_for_input(hl, deb_anchor_y, ii)
        lid = _add_term_label(b, left_label_x, ly, term)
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
) -> None:
    """Labels (right-aligned) → gates (OR nearest cell, ANDs left) → Deb."""
    stroke = STROKE_HI if hl == "hi" else STROKE_LO
    gate_right = cell_x - GATE_CELL_GAP

    parsed_groups: list[_GroupPlan] = _parse_path_group_terms(
        rail, hl, name_to_rail, valid, params
    )

    if not parsed_groups:
        return

    has_export = (rail.name, hl) in exported_hilo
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
) -> None:
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params)
    lo_sizes = _effective_group_sizes(rail, "lo", name_to_rail, valid, params)
    hi_count = _max_stack_from_sizes(hi_sizes)
    out_display = _elem_display(rail.name, name_to_rail, params)
    out_w = _out_label_w(out_display)
    cell_x = _snap_grid(ox + bw - BLOCK_PAD - out_w - GAP - CELL_GROUP_W)
    cell_y = _snap_grid(_cell_y_in_block(oy, hi_count, hi_sizes))
    h_deb_y = cell_y + CELL_H_DEB_Y + CELL_H_DEB_H / 2
    l_deb_y = cell_y + CELL_L_DEB_Y + CELL_L_DEB_H / 2

    _, h_deb_id, l_deb_id, o_id = _add_pseqcell_group(b, rail, cell_x, cell_y)

    out_x = cell_x + CELL_O_X + CELL_O_W + GAP
    out_y = cell_y + CELL_O_Y + CELL_O_H / 2 - LABEL_H / 2
    out_id = b.vertex(
        out_x, out_y, out_w, LABEL_H,
        style=_STYLE_OUTPUT,
        value=_escape_xml(out_display),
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
            name_to_rail, valid, exported_hilo, params,
        )
    if lo_sizes:
        _wire_path_v2(
            b, rail, "lo", l_deb_id, l_deb_y, cell_x,
            name_to_rail, valid, exported_hilo, params,
        )


def _estimate_internal_block_size(
    rail: PowerRail,
    name_to_rail: dict[str, PowerRail],
    valid: set[str],
    params,
) -> tuple[int, int]:
    """Gate-only block：無 Power Cell、無 Lo；Hi 閘 → 準位形紫色網名標籤。"""
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params)
    hi_count = _max_stack_from_sizes(hi_sizes)
    gate_w = _path_horizontal_gate_width(rail, "hi", name_to_rail, valid, params)
    _, _, block_h = _block_vertical_layout(
        hi_count, 0, hi_group_sizes=hi_sizes, lo_group_sizes=[]
    )
    w = (
        BLOCK_PAD
        + LABEL_W
        + (GAP + gate_w if gate_w > 0 else 0)
        + GATE_CELL_GAP
        + _out_label_w(_elem_display(rail.name, name_to_rail, params))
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
) -> None:
    """Gate-only block：Hi 閘 → 準位形紫色網名標籤（無 Power Cell、無 Lo 路徑）。"""
    hi_sizes = _effective_group_sizes(rail, "hi", name_to_rail, valid, params)
    hi_count = _max_stack_from_sizes(hi_sizes)
    # 網名的 Y 中心沿用 output block 的 Hi 錨點，確保閘的垂直堆疊一致。
    net_cy = (
        _snap_grid(_cell_y_in_block(oy, hi_count, hi_sizes))
        + CELL_H_DEB_Y
        + CELL_H_DEB_H / 2
    )
    net_text = _elem_display(rail.name, name_to_rail, params)
    net_w = _out_label_w(net_text)
    net_x = _snap_grid(ox + bw - BLOCK_PAD - net_w)
    net_y = net_cy - LABEL_H / 2
    net_id = b.vertex(
        net_x, net_y, net_w, LABEL_H,
        style=_STYLE_OUTPUT,
        value=_cond_html(net_text),
    )
    if hi_sizes:
        _wire_path_v2(
            b, rail, "hi", net_id, net_cy, net_x,
            name_to_rail, valid, exported_hilo, params,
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
    outputs = _declaration_order_blocks(config)

    n = len(outputs)
    n_cols = _grid_columns(n, opts) if n else 1
    n_rows = math.ceil(n / n_cols) if n else 1

    sizes = [
        _estimate_block_size(
            r, exported_hilo, name_to_rail=name_to_rail, valid=valid, params=params
        )
        for r in outputs
    ]
    col_widths: list[int] = [0] * n_cols
    row_heights: list[int] = [0] * n_rows
    for i, (w, h) in enumerate(sizes):
        col = i % n_cols
        row = i // n_cols
        col_widths[col] = max(col_widths[col], w)
        row_heights[row] = max(row_heights[row], h)

    col_x = [_snap_grid(opts.margin)]
    for c in range(1, n_cols):
        col_x.append(_snap_grid(col_x[c - 1] + col_widths[c - 1] + COL_GAP))
    row_y = [_snap_grid(opts.margin)]
    for r in range(1, n_rows):
        row_y.append(_snap_grid(row_y[r - 1] + row_heights[r - 1] + ROW_GAP))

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

    for i, rail in enumerate(outputs):
        col, row = i % n_cols, i // n_cols
        bw, bh = sizes[i]
        builder_fn = (
            _build_internal_block if rail.seq_type == "internal" else _build_cell_block
        )
        builder_fn(
            builder,
            rail,
            col_x[col],
            row_y[row],
            col_widths[col],
            row_heights[row],
            name_to_rail,
            valid,
            exported_hilo,
            params,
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
