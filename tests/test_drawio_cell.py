"""Cell-centric Draw.io export tests."""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.cond_ir import TakeRef, resolve_item
from core.config_models import Parameter, PowerRail, PowerSeqConfig
from core.take_expr import Take
from drawio import generate_drawio
from drawio.drawio_cell_export import (
    AND_TREE_THRESHOLD,
    EXPORT_CHAR_PT,
    EXPORT_WIRE_MIN,
    LABEL_H,
    LABEL_STACK_STEP,
    LABEL_W,
    _child_merge_channel,
    _cond_signal_display,
    _display_lines,
    _DrawioCond,
    _elem_display,
    _export_wire_extra_for_name,
    _merge_lane_label_w,
    _ReduceRef,
    _take_symbol_label,
    _Term,
    _term_label_w,
)
from drawio.drawio_export_options import DrawioExportOptions
from drawio.drawio_geometry import (
    _PSEQCELL_STYLE_H_DEB,
    _PSEQCELL_STYLE_INNER,
    AND_GATE_H,
    AND_GATE_W,
    GAP,
    GRID,
    STROKE_DEFAULT,
    STROKE_HI,
    STROKE_LO,
)

DEMO_JSON = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "templates",
    "demo_json.json",
)


def _load_demo():
    with open(DEMO_JSON, encoding="utf-8") as f:
        return PowerSeqConfig.from_dict(json.load(f))


def _cell_by_id(root, cid):
    return next(c for c in root.iter("mxCell") if c.get("id") == cid)


class TestCellCentricDrawio:
    def test_each_output_has_cell_group(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        groups = [c for c in root.iter("mxCell") if c.get("connectable") == "0"]
        outputs = [r for r in _load_demo().rails if r.seq_type == "output"]
        assert len(groups) == len(outputs)

    def test_cell_group_contains_h_deb_and_o(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        groups = {c.get("id") for c in root.iter("mxCell") if c.get("connectable") == "0"}
        h_deb_in_group = o_in_group = False
        for c in root.iter("mxCell"):
            if c.get("parent") not in groups:
                continue
            if (c.get("style") or "") == _PSEQCELL_STYLE_H_DEB:
                h_deb_in_group = True
            if (c.get("value") or "").strip() == "O":
                o_in_group = True
        assert h_deb_in_group and o_in_group

    def test_output_edge_from_o_right(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        o_cells = [
            c for c in root.iter("mxCell")
            if (c.get("value") or "").strip() == "O"
        ]
        assert o_cells
        o_id = o_cells[0].get("id")
        edge = next(
            e for e in root.iter("mxCell")
            if e.get("edge") == "1" and e.get("source") == o_id
        )
        assert "exitX=1" in (edge.get("style") or "")
        o_parent = next(c for c in root.iter("mxCell") if c.get("id") == o_cells[0].get("parent"))
        g_grp = o_parent.find("mxGeometry")
        g_o = o_cells[0].find("mxGeometry")
        cell_x = float(g_grp.get("x", 0))
        cell_y = float(g_grp.get("y", 0))
        o_right = cell_x + float(g_o.get("x", 0)) + float(g_o.get("width", 0))
        tgt = next(c for c in root.iter("mxCell") if c.get("id") == edge.get("target"))
        out_x = float(tgt.find("mxGeometry").get("x", 0))
        assert abs(out_x - (o_right + GAP)) < 1.5
        o_cy = cell_y + float(g_o.get("y", 0)) + float(g_o.get("height", 0)) / 2
        out_y = float(tgt.find("mxGeometry").get("y", 0)) + 10
        assert abs(out_y - o_cy) < 1.5

    def test_edges_use_orthogonal_auto_only(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        for c in root.iter("mxCell"):
            if c.get("edge") != "1":
                continue
            sty = c.get("style") or ""
            assert "orthogonalEdgeStyle" in sty
            assert "edgeStyle=none" not in sty

    def test_cell_inner_geometry_matches_pseqcell(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        inners = []
        for c in root.iter("mxCell"):
            if (c.get("style") or "") != _PSEQCELL_STYLE_INNER:
                continue
            g = c.find("mxGeometry")
            inners.append((float(g.get("width", 0)), float(g.get("height", 0))))
        assert inners
        assert all(w == 80 and h == 80 for w, h in inners)

    def test_label_to_gate_gap_40pt(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        for c in root.iter("mxCell"):
            if "logic_gate" not in (c.get("style") or ""):
                continue
            gx = float(c.find("mxGeometry").get("x", 0))
            for e in root.iter("mxCell"):
                if e.get("edge") != "1" or e.get("target") != c.get("id"):
                    continue
                src = e.get("source")
                sc = next(x for x in root.iter("mxCell") if x.get("id") == src)
                if "strokeColor=none" not in (sc.get("style") or ""):
                    continue
                lx = float(sc.find("mxGeometry").get("x", 0))
                lw = float(sc.find("mxGeometry").get("width", 0))
                assert abs(gx - (lx + lw) - 40) < 1.5
                break
            break

    def test_multi_label_stacks_20pt_from_gate_input(self):
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail("IN_B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_hi_groups=[["IN_A", "IN_B"]],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        gate = next(c for c in root.iter("mxCell") if "logic_gate" in (c.get("style") or ""))
        gg = gate.find("mxGeometry")
        gate_cy = float(gg.get("y")) + AND_GATE_H / 2
        labels = []
        for e in root.iter("mxCell"):
            if e.get("edge") != "1" or e.get("target") != gate.get("id"):
                continue
            src = _cell_by_id(root, e.get("source"))
            if "strokeColor=none" not in (src.get("style") or ""):
                continue
            lg = src.find("mxGeometry")
            labels.append((float(lg.get("y")), float(lg.get("x"))))
        labels.sort(key=lambda t: t[0])
        assert len(labels) == 2
        assert labels[0][1] == labels[1][1]
        centers = sorted(y + 10 for y, _ in labels)
        assert abs(centers[-1] - gate_cy) < 1.5
        assert abs(centers[-1] - centers[0] - LABEL_STACK_STEP) < 1.5

    def test_export_wire_longer_than_gate_cell_gap(self):
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail("IN_B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail(
                    "PROD",
                    seq_type="output",
                    depends_on_hi_groups=[["IN_A", "IN_B"]],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
                PowerRail(
                    "CONS",
                    seq_type="output",
                    depends_on_hi_groups=[["PROD"]],
                    depends_on_hi_use_groups=[["hi"]],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        export_edge = next(
            e
            for e in root.iter("mxCell")
            if e.get("edge") == "1"
            and "prod_hi" in (e.get("value") or "").lower()
        )
        gate = _cell_by_id(root, export_edge.get("source"))
        deb = _cell_by_id(root, export_edge.get("target"))
        group = _cell_by_id(root, deb.get("parent"))
        cell_x = float(group.find("mxGeometry").get("x"))
        gate_right = float(gate.find("mxGeometry").get("x")) + AND_GATE_W
        gap = cell_x - gate_right
        assert gap >= GAP + EXPORT_WIRE_MIN - 1

    def test_long_export_name_gets_wider_wire(self):
        long_name = "pld_cpu1_mem_ik_pwrgd_od_lo"
        extra = _export_wire_extra_for_name(long_name)
        assert extra > EXPORT_WIRE_MIN
        assert extra % GRID == 0
        assert GAP + extra >= len(long_name) * 7

    def test_export_wire_extra_on_40pt_grid(self):
        for name in ("prod_lo", "a", "pld_cpu1_mem_ik_pwrgd_od_lo"):
            extra = _export_wire_extra_for_name(name)
            assert extra % GRID == 0
            assert (GAP + extra) % GRID == 0

    def test_label_to_deb_direct_gap_40pt(self):
        """Single input, no gate: label right edge → Cell is GATE_CELL_GAP (40pt)."""
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_hi=["IN_A"],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        gates = [c for c in root.iter("mxCell") if "logic_gate" in (c.get("style") or "")]
        assert not gates
        label = next(
            c
            for c in root.iter("mxCell")
            if "strokeColor=none" in (c.get("style") or "")
            and (c.get("value") or "").find("IN_A") >= 0
        )
        deb = next(
            c
            for c in root.iter("mxCell")
            if c.get("parent") != "1" and "fillColor=#f8cecc" in (c.get("style") or "")
        )
        group = next(c for c in root.iter("mxCell") if c.get("id") == deb.get("parent"))
        cell_x = float(group.find("mxGeometry").get("x"))
        lx = float(label.find("mxGeometry").get("x"))
        lw = float(label.find("mxGeometry").get("width"))
        gap = cell_x - (lx + lw)
        assert abs(gap - GAP) < 1.5

    def test_direct_export_wire_long_enough(self):
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail(
                    "PROD",
                    seq_type="output",
                    depends_on_lo=["IN_A"],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
                PowerRail(
                    "CONS",
                    seq_type="output",
                    depends_on_lo=["PROD"],
                    depends_on_lo_use={"PROD": "lo"},
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        export_edge = next(
            e
            for e in root.iter("mxCell")
            if e.get("edge") == "1"
            and "prod_lo" in (e.get("value") or "").lower()
        )
        deb = _cell_by_id(root, export_edge.get("target"))
        group = _cell_by_id(root, deb.get("parent"))
        cell_x = float(group.find("mxGeometry").get("x"))
        src = _cell_by_id(root, export_edge.get("source"))
        src_x = float(src.find("mxGeometry").get("x"))
        src_w = float(src.find("mxGeometry").get("width"))
        gap = cell_x - (src_x + src_w)
        assert gap >= GAP + _export_wire_extra_for_name("prod_lo") - 1
        assert gap % GRID == 0

    def test_two_level_and_tree_for_many_inputs(self):
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD)]
        cfg = PowerSeqConfig(
            rails=[
                *[PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1) for n in deps],
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_hi_groups=[deps],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        and_gates = [
            c for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "") and "operation=and" in (c.get("style") or "")
        ]
        assert len(and_gates) == 2
        merge = max(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        child = min(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        merge_x = float(merge.find("mxGeometry").get("x"))
        child_x = float(child.find("mxGeometry").get("x"))
        assert merge_x > child_x
        child_out = next(
            e for e in root.iter("mxCell")
            if e.get("edge") == "1"
            and e.get("source") == child.get("id")
            and e.get("target") == merge.get("id")
        )
        assert child_out is not None
        left_labels = {
            e.get("source")
            for e in root.iter("mxCell")
            if e.get("edge") == "1" and e.get("target") == child.get("id")
        }
        right_labels = {
            e.get("source")
            for e in root.iter("mxCell")
            if e.get("edge") == "1" and e.get("target") == merge.get("id")
            and "logic_gate" not in (_cell_by_id(root, e.get("source")).get("style") or "")
        }
        assert len(left_labels) == AND_TREE_THRESHOLD // 2 + AND_TREE_THRESHOLD % 2
        assert len(right_labels) == AND_TREE_THRESHOLD // 2
        for lid in left_labels:
            lx = float(_cell_by_id(root, lid).find("mxGeometry").get("x"))
            for rid in right_labels:
                rx = float(_cell_by_id(root, rid).find("mxGeometry").get("x"))
                assert lx < rx
        left_ys = sorted(
            float(_cell_by_id(root, lid).find("mxGeometry").get("y"))
            for lid in left_labels
        )
        right_ys = sorted(
            float(_cell_by_id(root, rid).find("mxGeometry").get("y"))
            for rid in right_labels
        )
        gate_cy = float(child.find("mxGeometry").get("y")) + AND_GATE_H / 2
        assert abs(left_ys[-1] + 10 - gate_cy) < 1.5
        assert abs(right_ys[-1] + 10 - gate_cy) > LABEL_STACK_STEP - 1

    def test_child_merge_channel_on_40pt_grid(self):
        long_name = "PLD_CPU1_MEM_IK_PWRGD_OD"
        right = [_Term(f"IN_{i}") for i in range(4)] + [_Term(long_name)]
        ch = _child_merge_channel(right)
        assert ch % GRID == 0
        assert ch >= GAP + _merge_lane_label_w(right) + GAP - 1

    def test_and_tree_child_merge_gap_fits_long_merge_labels(self):
        long_name = "PLD_CPU1_MEM_IK_PWRGD_OD"
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD - 1)] + [long_name]
        cfg = PowerSeqConfig(
            rails=[
                *[PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1) for n in deps],
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_hi_groups=[deps],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        and_gates = [
            c for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "") and "operation=and" in (c.get("style") or "")
        ]
        merge = max(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        child = min(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        merge_x = float(merge.find("mxGeometry").get("x"))
        child_x = float(child.find("mxGeometry").get("x"))
        channel = merge_x - (child_x + AND_GATE_W)
        assert channel % GRID == 0
        assert channel >= GAP + _merge_lane_label_w([_Term(long_name)]) + GAP - 1
        merge_labels = [
            _cell_by_id(root, e.get("source"))
            for e in root.iter("mxCell")
            if e.get("edge") == "1"
            and e.get("target") == merge.get("id")
            and "logic_gate"
            not in (_cell_by_id(root, e.get("source")).get("style") or "")
        ]
        long_label = next(
            c for c in merge_labels if long_name in (c.get("value") or "")
        )
        lw = float(long_label.find("mxGeometry").get("width"))
        assert lw >= len(long_name) * 7
        assert lw % GRID == 0
        assert child_x + AND_GATE_W + GAP <= float(long_label.find("mxGeometry").get("x")) + 1.5

    def test_group_inv_and_tree_child_and_merge_nand(self):
        """group_inv + ≥8 inputs: child AND, merge NAND (~(child & rights))."""
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD)]
        cfg = PowerSeqConfig(
            rails=[
                *[
                    PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1)
                    for n in deps
                ],
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_lo_groups=[deps],
                    depends_on_lo_group_inv=[True],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        and_gates = [
            c
            for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "")
            and "operation=and" in (c.get("style") or "")
        ]
        assert len(and_gates) == 2
        merge = max(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        child = min(and_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        assert "negating=1" not in (child.get("style") or "")
        assert "negating=1" in (merge.get("style") or "")

    def test_group_inv_xor_tree_child_xor_merge_xnor(self):
        """group_inv + XOR + ≥8 inputs: child XOR, merge XNOR (~(child ^ rights))."""
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD)]
        cfg = PowerSeqConfig(
            rails=[
                *[
                    PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1)
                    for n in deps
                ],
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_lo_groups=[deps],
                    depends_on_lo_group_inv=[True],
                    depends_on_lo_intra_op=["xor"],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        xor_gates = [
            c
            for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "")
            and "operation=xor" in (c.get("style") or "")
        ]
        assert len(xor_gates) == 2
        merge = max(xor_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        child = min(xor_gates, key=lambda c: float(c.find("mxGeometry").get("x")))
        assert "negating=1" not in (child.get("style") or "")
        assert "negating=1" in (merge.get("style") or "")

    def test_single_term_group_inv_lands_on_the_label_not_the_root_or(self):
        """≥8 個單項 group 各自 group_inv：反相掛在標籤上，根 OR 樹維持純 OR。

        單項 group 沒有自己的閘可以掛反相泡泡，但反相是該 group 的事，不是根 OR 的事
        （`AnyGroup` 根本沒有 `inv` 欄位）。把泡泡掛到根 OR 等於畫成 `~(a | b)`，
        而條件其實是 `~a | ~b`。
        """
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD)]
        cfg = PowerSeqConfig(
            rails=[
                *[
                    PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1)
                    for n in deps
                ],
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_lo_groups=[[n] for n in deps],
                    depends_on_lo_group_inv=[True] * len(deps),
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        or_gates = [
            c
            for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "")
            and "operation=or" in (c.get("style") or "")
        ]
        assert len(or_gates) == 2
        assert all("negating=1" not in (c.get("style") or "") for c in or_gates)
        labels = {
            re.sub(r"<[^>]+>", "", c.get("value") or "").strip()
            for c in root.iter("mxCell")
            if c.get("vertex") == "1"
            and (c.get("style") or "").startswith("text;")
            and "align=right" in (c.get("style") or "")
        }
        assert {f"~{n}" for n in deps} <= labels

    def test_multi_group_vertical_stack_same_gate_x(self):
        """Multi-group: OR is GAP right of branch column; groups share X, stack on Y."""
        deps = [f"IN_{i}" for i in range(AND_TREE_THRESHOLD)]
        cfg = PowerSeqConfig(
            rails=[
                *[PowerRail(n, seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1) for n in deps],
                PowerRail("G2", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail("G3A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail("G3B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
                PowerRail(
                    "OUT",
                    seq_type="output",
                    depends_on_hi_groups=[deps, ["G2"], ["G3A", "G3B"]],
                    cycle_hi=1,
                    cycle_lo=1,
                ),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        or_gate = next(
            c
            for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "")
            and "operation=or" in (c.get("style") or "")
        )
        and_gates = [
            c
            for c in root.iter("mxCell")
            if "logic_gate" in (c.get("style") or "")
            and "operation=and" in (c.get("style") or "")
            and "negating=1" not in (c.get("style") or "")
        ]
        og = or_gate.find("mxGeometry")
        or_x = float(og.get("x"))
        or_y = float(og.get("y"))
        merge_right = or_x - GAP
        merge_gates = [
            g
            for g in and_gates
            if abs(float(g.find("mxGeometry").get("x")) + AND_GATE_W - merge_right) < 1.5
        ]
        assert len(merge_gates) >= 2
        merge_xs = {float(g.find("mxGeometry").get("x")) for g in merge_gates}
        assert len(merge_xs) == 1
        merge_y = [float(g.find("mxGeometry").get("y")) for g in merge_gates]
        assert len({round(y) for y in merge_y}) >= 2
        assert min(merge_y) < or_y - 1

    def test_outputs_follow_declaration_order(self):
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("A", seq_type="output", depends_on_hi=["__HIGH__"], cycle_hi=1),
                PowerRail("B", seq_type="output", depends_on_hi=["__HIGH__"], cycle_hi=1),
                PowerRail("C", seq_type="output", depends_on_hi=["__HIGH__"], cycle_hi=1),
            ]
        )
        root = ET.fromstring(generate_drawio(cfg))
        positions = []
        for name in ("A", "B", "C"):
            out = next(
                c for c in root.iter("mxCell")
                if (c.get("value") or "") == name
            )
            g = out.find("mxGeometry")
            positions.append((float(g.get("x")), float(g.get("y"))))
        order = sorted(range(3), key=lambda i: (positions[i][1], positions[i][0]))
        assert order == [0, 1, 2]

    def test_hi_lo_stroke_colors_to_deb(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        counts = {STROKE_HI: 0, STROKE_LO: 0}
        deb_ids = set()
        for c in root.iter("mxCell"):
            sty = c.get("style") or ""
            if "fillColor=#f8cecc" in sty or "fillColor=#d5e8d4" in sty:
                deb_ids.add(c.get("id"))
        for c in root.iter("mxCell"):
            if c.get("edge") != "1" or c.get("target") not in deb_ids:
                continue
            sty = c.get("style") or ""
            for color in counts:
                if color in sty:
                    counts[color] += 1
        assert counts[STROKE_HI] > 0
        assert counts[STROKE_LO] > 0

    def test_cell_top_left_on_40pt_grid(self):
        root = ET.fromstring(generate_drawio(_load_demo()))
        for c in root.iter("mxCell"):
            if c.get("connectable") != "0":
                continue
            g = c.find("mxGeometry")
            x = float(g.get("x", 0))
            y = float(g.get("y", 0))
            assert x % GRID == 0, f"cell x={x} not on {GRID}pt grid"
            assert y % GRID == 0, f"cell y={y} not on {GRID}pt grid"


def test_reduce_ref_bus_notation():
    """_ReduceRef → 匯流排歸約記法：| / &、1D [hi:lo]、2D row 固定 [row][hi:lo]。"""
    v = _DrawioCond(set(), {}, None)
    assert v.reduce_ref(_ReduceRef("BUS", None, 0, 3, "or")).text == "|BUS[3:0]"
    assert v.reduce_ref(_ReduceRef("BUS", None, 2, 3, "and")).text == "&BUS[3:2]"
    assert v.reduce_ref(_ReduceRef("BUS", 1, 0, 3, "or")).text == "|BUS[1][3:0]"
    assert v.reduce_ref(_ReduceRef("BUS", None, 0, 3, "or")).is_cond is False


def test_elem_and_cond_signal_display_unflatten_2d():
    """2D 向量元素的 box 標題與 hi/lo 條件標籤都反扁平；純量維持原樣。"""
    n2r = {
        "B[0]": PowerRail("B[0]", "output", group_base="B", bit_index=0,
                          dim_params=["NR", "NC"], width_expr="NR*NC"),
        "B[3]": PowerRail("B[3]", "output", group_base="B", bit_index=3,
                          dim_params=["NR", "NC"], width_expr="NR*NC"),
    }
    params = {"NR": 2, "NC": 2}
    assert _elem_display("B[3]", n2r, params) == "B[1][1]"
    assert _cond_signal_display("B[3]", "hi", n2r, params) == "b[1][1]_hi"
    # 純量：沿用 internal_sig(name)_kind
    assert _cond_signal_display("SCALAR", "lo", n2r, params) == "scalar_lo"
    assert _elem_display("SCALAR", n2r, params) == "SCALAR"


class TestReferencedCondInversion:
    """引用他人 Hi/Lo 條件時，inv 必須顯示 ~（與 Verilog 一致）。"""

    # 引用條件訊號的前提是該依賴有 PSEQCELL，所以 rail 表必須帶上 output 節點
    OUTPUTS = {
        n: PowerRail(n, seq_type="output") for n in ("P12V_AUX_EN_N", "VDD")
    }

    @staticmethod
    def _term(dep, inv, use, rails):
        return resolve_item(dep, inv, use, rails).accept(_DrawioCond(set(rails), rails, None))

    def test_resolve_term_inverts_referenced_lo_cond(self):
        t = self._term("P12V_AUX_EN_N", True, "lo", self.OUTPUTS)
        assert t.text == "~p12v_aux_en_n_lo"
        assert t.is_cond

    def test_resolve_term_inverts_referenced_hi_cond(self):
        assert self._term("VDD", True, "hi", self.OUTPUTS).text == "~vdd_hi"

    def test_resolve_term_keeps_referenced_cond_plain_when_not_inv(self):
        assert self._term("VDD", False, "lo", self.OUTPUTS).text == "vdd_lo"

    def test_resolve_term_still_inverts_self_dep(self):
        assert self._term("VDD", True, "self", self.OUTPUTS).text == "~VDD"

    def test_resolve_term_reads_level_when_dep_is_input(self):
        """input 沒有 PSEQCELL，帶 use=hi/lo 時要退化為讀準位（對齊 Verilog/C）。"""
        rails = {"PG": PowerRail("PG", seq_type="input")}
        for use in ("hi", "lo", "force"):
            t = self._term("PG", False, use, rails)
            assert t.text == "PG" and not t.is_cond, f"use={use}"

    def test_resolve_term_drops_force_cond_and_unknown_dep(self):
        """Force 不畫；不在 config 裡的依賴沒有對應元件，也不畫。"""
        assert self._term("VDD", False, "force", self.OUTPUTS) is None
        assert self._term("NOBODY", False, "self", self.OUTPUTS) is None

    def test_drawio_label_shows_inverted_referenced_cond(self):
        cfg = PowerSeqConfig(
            rails=[
                PowerRail("PSU_EN", seq_type="input"),
                PowerRail(
                    "P12V_AUX_EN_N",
                    seq_type="output",
                    init=1,
                    depends_on_hi_groups=[["P12V_AUX_EN_N"]],
                    depends_on_hi_inv_groups=[[True]],
                    depends_on_hi_use_groups=[["lo"]],
                    depends_on_lo_groups=[["PSU_EN"]],
                    depends_on_lo_inv_groups=[[False]],
                    depends_on_lo_use_groups=[["self"]],
                ),
            ],
        )
        xml = generate_drawio(cfg)
        assert "~p12v_aux_en_n_lo" in xml
        assert ">p12v_aux_en_n_lo<" not in xml


def _dim2_output_config(base: str) -> PowerSeqConfig:
    """2×2 維度向量 output（base[row][col]），Hi 依賴單一 input。"""
    rails = [PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1)]
    rails.append(PowerRail(
        f"{base}[0]", "output", group_base=base, bit_index=0,
        width_expr="NR*NC", dim_params=["NR", "NC"],
        depends_on_hi_groups=[["IN_A"]], cycle_hi=1, cycle_lo=1))
    rails += [PowerRail(f"{base}[{i}]", "output", group_base=base, bit_index=i,
                        width_expr="NR*NC", dim_params=["NR", "NC"]) for i in range(1, 4)]
    return PowerSeqConfig(
        rails=rails, parameters=[Parameter("NR", 2), Parameter("NC", 2)],
        dimensions=["NR", "NC"])


def test_output_name_range_suffix_on_second_line():
    """收合輸出名：範圍後綴強制換到第二行（<br>），標籤寬只需容較長行、高＝2 行。"""
    base = "LONGSIGNAL"
    name_line = f"{base}[row][col]"
    range_line = "(row: 0..NR-1; col: 0..NC-1)"
    value = f"{name_line}<br>{range_line}"
    root = ET.fromstring(generate_drawio(_dim2_output_config(base)))
    labels = [
        c for c in root.iter("mxCell")
        if (c.get("value") or "") == value and "align=left" in (c.get("style") or "")
    ]
    assert labels, f"找不到換行輸出名標籤 {value!r}"
    geo = labels[0].find("mxGeometry")
    w, h = float(geo.get("width")), float(geo.get("height"))
    longer = max(len(name_line), len(range_line))
    assert w >= longer * EXPORT_CHAR_PT, f"標籤寬 {w} 容不下較長行（{longer} 字）"
    assert w < len(f"{name_line}  {range_line}") * EXPORT_CHAR_PT, (
        "標籤寬不該為整串相加（應只容較長行）")
    assert h == LABEL_H * 2, f"兩行標籤高應為 {LABEL_H * 2}，實得 {h}"


def test_scalar_output_name_single_line_no_break():
    """純量輸出名無範圍後綴 → 單行、無 <br>、高＝1 行。"""
    cfg = PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("VOUT", "output", depends_on_hi=["IN_A"], cycle_hi=1, cycle_lo=1),
    ])
    root = ET.fromstring(generate_drawio(cfg))
    labels = [c for c in root.iter("mxCell")
              if (c.get("value") or "") == "VOUT" and "align=left" in (c.get("style") or "")]
    assert labels, "找不到純量輸出名 VOUT"
    assert float(labels[0].find("mxGeometry").get("height")) == LABEL_H


class TestDisplayLines:
    def test_scalar_single_line(self):
        assert _display_lines("VOUT") == ["VOUT"]

    def test_vector_suffix_second_line(self):
        assert _display_lines("S0_PWR_OK[row]  (row: 0..NUM_CPU-1)") == [
            "S0_PWR_OK[row]", "(row: 0..NUM_CPU-1)"]

    def test_2d_suffix_single_second_line(self):
        assert _display_lines("VV[row][col]  (row: 0..NR-1; col: 0)") == [
            "VV[row][col]", "(row: 0..NR-1; col: 0)"]


class TestTermLabelWidth:
    def test_short_term_keeps_label_w(self):
        assert _term_label_w("BAR") == LABEL_W  # 短名不變 → 既有 golden byte 不動

    def test_long_term_widened_to_grid(self):
        text = "vccvnn_en_hi[row]"  # 17 字 ≈ 136px > 100
        w = _term_label_w(text)
        assert w >= len(text) * EXPORT_CHAR_PT
        assert w % GRID == 0

    def test_long_cond_term_label_not_width_100_in_xml(self):
        """長條件依賴（單項直連 Deb）→ 標籤框寬 > 100，不再 whiteSpace=wrap 折行。"""
        cfg = PowerSeqConfig(rails=[
            PowerRail("A_VERY_LONG_INPUT_NAME", seq_type="input",
                      deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("VOUT", "output",
                      depends_on_hi=["A_VERY_LONG_INPUT_NAME"], cycle_hi=1, cycle_lo=1),
        ])
        root = ET.fromstring(generate_drawio(cfg))
        labels = [c for c in root.iter("mxCell")
                  if "A_VERY_LONG_INPUT_NAME" in (c.get("value") or "")
                  and "align=right" in (c.get("style") or "")]
        assert labels, "找不到長輸入條件標籤"
        w = float(labels[0].find("mxGeometry").get("width"))
        assert w >= len("A_VERY_LONG_INPUT_NAME") * EXPORT_CHAR_PT, (
            f"標籤寬 {w} 容不下長名 → 會折行")


class TestTakeSymbolLabel:
    """維度向量 TakeRef → Draw.io 符號索引標籤（row/col 當 genvar、2D 用 [row][col]）。"""

    def _ref(self, base, use, ndim, row, col=None, row_size="NR", col_size="NC"):
        return TakeRef(base=base, use=use, ref_ndim=ndim, row=row, col=col,
                       row_size=row_size, col_size=col_size)

    def test_1d_level_same(self):
        r = self._ref("VCCVNN_PG", "level", 1, Take("same"))
        assert _take_symbol_label(r) == "VCCVNN_PG[row]"

    def test_1d_hi_same_lowercases_and_suffixes_base(self):
        r = self._ref("VCCVNN_EN", "hi", 1, Take("same"))
        assert _take_symbol_label(r) == "vccvnn_en_hi[row]"

    def test_1d_level_specific_offset_substitutes_genvar(self):
        r = self._ref("FOO", "level", 1, Take("specific", index="gv_row-1"))
        assert _take_symbol_label(r) == "FOO[row-1]"

    def test_1d_level_specific_absolute(self):
        r = self._ref("FOO", "level", 1, Take("specific", index="0"))
        assert _take_symbol_label(r) == "FOO[0]"

    def test_1d_all_reduction_bus_notation(self):
        r = self._ref("FOO", "level", 1, Take("all", op="or", lower=0), row_size="NUM_CPU")
        assert _take_symbol_label(r) == "|FOO[NUM_CPU-1:0]"

    def test_1d_all_with_lower_and_upper_bounds(self):
        r = self._ref("FOO", "level", 1, Take("all", op="or", lower=1, upper=3), row_size="NUM_CPU")
        assert _take_symbol_label(r) == "|FOO[3:1]"

    def test_1d_all_with_upper_only_uses_explicit_hi(self):
        r = self._ref("FOO", "level", 1, Take("all", op="and", upper=2), row_size="NUM_CPU")
        assert _take_symbol_label(r) == "&FOO[2:0]"

    def test_1d_all_upper_none_keeps_symbolic_size(self):
        # 不限上界（upper=None）仍為符號式 NUM_CPU-1，與既有輸出一致
        r = self._ref("FOO", "level", 1, Take("all", op="and", lower=1), row_size="NUM_CPU")
        assert _take_symbol_label(r) == "&FOO[NUM_CPU-1:1]"

    def test_2d_same_same_uses_bracket_pair_not_flat(self):
        r = self._ref("BUS", "level", 2, Take("same"), Take("same"))
        assert _take_symbol_label(r) == "BUS[row][col]"

    def test_2d_row_fixed_col_all_reduction(self):
        r = self._ref("BUS", "level", 2, Take("specific", index="gv_row"),
                      Take("all", op="and", lower=0))
        assert _take_symbol_label(r) == "&BUS[row][NC-1:0]"

    def test_2d_row_fixed_col_all_with_lower_and_upper_bounds(self):
        r = self._ref("BUS", "level", 2, Take("specific", index="gv_row"),
                      Take("all", op="and", lower=1, upper=2))
        assert _take_symbol_label(r) == "&BUS[row][2:1]"


class TestDrawioCondTakeRef:
    """_DrawioCond.take_ref 符號渲染（不再 raise）：cond 用途紫、level 黑。"""

    def _ref(self, base, use):
        return TakeRef(base=base, use=use, ref_ndim=1, row=Take("same"), col=None,
                       row_size="NR", col_size="NC")

    def test_level_is_black(self):
        v = _DrawioCond(valid=set(), name_to_rail={}, params={})
        t = v.take_ref(self._ref("VCCVNN_PG", "level"))
        assert t.text == "VCCVNN_PG[row]"
        assert t.is_cond is False

    def test_hi_cond_is_purple(self):
        v = _DrawioCond(valid=set(), name_to_rail={}, params={})
        t = v.take_ref(self._ref("VCCVNN_EN", "hi"))
        assert t.text == "vccvnn_en_hi[row]"
        assert t.is_cond is True

    def test_internal_level_is_purple(self):
        internal = PowerRail("W[0]", seq_type="internal")
        internal.group_base = "W"
        internal.dim_params = ["N"]
        v = _DrawioCond(valid=set(), name_to_rail={"W[0]": internal}, params={})
        assert v.take_ref(self._ref("W", "level")).is_cond is True


def _outs_plus_internal_config() -> PowerSeqConfig:
    """兩個長短不一的 output ＋ 一個 internal（gate-only）。"""
    return PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("VSHORT", "output", depends_on_hi=["IN_A"], cycle_hi=1, cycle_lo=1),
        PowerRail("VOUT_A_LONG_NAME", "output", depends_on_hi=["IN_A"],
                  cycle_hi=1, cycle_lo=1),
        PowerRail("COMB_NET", "internal", depends_on_hi=["IN_A"]),
    ])


def _cell_group_boxes(root) -> list:
    return [c for c in root.iter("mxCell") if (c.get("style") or "").startswith("group;points")]


class TestInternalPlacementAndAlignment:
    def test_internal_block_placed_below_all_outputs(self):
        """req1：internal（gate-only）集中排在所有 Power Cell 下方（y 大於全部 output 名標籤）。"""
        root = ET.fromstring(generate_drawio(
            _outs_plus_internal_config(), options=DrawioExportOptions(grid_columns=1, margin=40)))
        net = next(c for c in root.iter("mxCell")
                   if "COMB_NET" in (c.get("value") or ""))
        net_y = float(net.find("mxGeometry").get("y"))
        out_ys = [float(c.find("mxGeometry").get("y")) for c in root.iter("mxCell")
                  if "align=left" in (c.get("style") or "")
                  and (c.get("value") or "") in ("VSHORT", "VOUT_A_LONG_NAME")]
        assert out_ys and net_y > max(out_ys), "internal 未排在所有 output 下方"

    def test_power_cells_aligned_in_same_column(self):
        """req3：同欄兩個 Power Cell 的 x 對齊到同一條垂直線（不因輸出名長短而偏移）。"""
        root = ET.fromstring(generate_drawio(
            _outs_plus_internal_config(), options=DrawioExportOptions(grid_columns=1, margin=40)))
        xs = {float(b.find("mxGeometry").get("x")) for b in _cell_group_boxes(root)}
        assert len(xs) == 1, f"同欄 Power Cell x 未對齊：{xs}"

    def test_power_cells_aligned_in_same_row(self):
        """req1：同一列、Hi group 數不同的兩個 Power Cell 對齊到同一條水平線（同 y）。"""
        cfg = PowerSeqConfig(rails=[
            PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("IN_B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("OUT1", "output", depends_on_hi_groups=[["IN_A"]],
                      cycle_hi=1, cycle_lo=1),
            PowerRail("OUT2", "output", depends_on_hi_groups=[["IN_A"], ["IN_B"]],
                      cycle_hi=1, cycle_lo=1),
        ])
        root = ET.fromstring(generate_drawio(
            cfg, options=DrawioExportOptions(grid_columns=2, margin=40)))
        ys = {float(b.find("mxGeometry").get("y")) for b in _cell_group_boxes(root)}
        assert len(ys) == 1, f"同列 Power Cell y 未對齊：{ys}"

    def test_internal_last_gate_aligned_with_power_cell_column(self):
        """req2：internal 網名左緣（= 末級閘基準）對齊同欄 Power Cell 的 cell 左緣。"""
        cfg = PowerSeqConfig(rails=[
            PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("IN_B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("OUT1", "output", depends_on_hi_groups=[["IN_A"]],
                      cycle_hi=1, cycle_lo=1),
            PowerRail("COMB", "internal", depends_on_hi_groups=[["IN_A"], ["IN_B"]]),
        ])
        root = ET.fromstring(generate_drawio(
            cfg, options=DrawioExportOptions(grid_columns=1, margin=40)))
        cell_x = float(_cell_group_boxes(root)[0].find("mxGeometry").get("x"))
        net = next(c for c in root.iter("mxCell") if "COMB" in (c.get("value") or ""))
        assert float(net.find("mxGeometry").get("x")) == cell_x, (
            "internal 末級閘未與同欄 Power Cell 對齊")

    def test_internal_output_arrow_is_black(self):
        """req2：internal 的輸出箭頭用黑色（STROKE_DEFAULT），不是 Hi 的紅色。"""
        root = ET.fromstring(generate_drawio(PowerSeqConfig(rails=[
            PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
            PowerRail("COMB_NET", "internal", depends_on_hi=["IN_A"]),
        ])))
        net_id = next(c.get("id") for c in root.iter("mxCell")
                      if "COMB_NET" in (c.get("value") or ""))
        edges = [c for c in root.iter("mxCell")
                 if c.get("edge") == "1" and c.get("target") == net_id]
        assert edges, "找不到進 internal 網名的箭頭"
        for e in edges:
            assert f"strokeColor={STROKE_DEFAULT}" in (e.get("style") or "")
            assert f"strokeColor={STROKE_HI}" not in (e.get("style") or "")
