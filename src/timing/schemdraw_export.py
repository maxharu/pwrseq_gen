"""
Render power-sequence timing diagrams with Schemdraw (SVG / PNG / PDF).

Schemdraw cannot use WaveDrom single-character edge nodes (XML issues with
``&`` etc.).  Extended edges ``[lane:step]-~>[lane:step]`` are built directly
from simulation steps — never via node-letter lookup, which breaks when the
WaveDrom node pool is exhausted (duplicate ``z`` letters map to the wrong lane).
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass

from core.config_edit import group_rails_into_nodes
from core.config_models import PowerRail, PowerSeqConfig, rail_index
from core.slice_assign import (
    ELSE_GROUP,
    format_index_ranges,
    slice_axis_size,
    slice_group_label,
    slice_group_of,
    slice_group_title,
)
from core.timing_models import TimingScenario, norm_hscale
from core.vector_lower import unflatten
from timing.timing_export import (
    TIMING_AUTHOR,
    TIMING_EDGE_BOTH,
    TIMING_EDGE_HI_ONLY,
    TIMING_EDGE_LO_ONLY,
    ConditionEdgePending,
    TimingExportOptions,
    _build_export_lanes,
    _collect_condition_edge_pending,
    _head_every,
    _head_title_from_filename,
    _port_for_rail,
    validate_timing_doc,
)
from timing.timing_sim import (
    default_scenario_for_config,
    simulate,
)

_SCHEMDRAW_OUTPUT_EXTS = frozenset({".svg", ".png", ".pdf"})
_SCHEMDRAW_MPL_EXTS = frozenset({".png", ".pdf"})
_SCHEMDRAW_EDGE_RE = re.compile(
    r"^\[(\d+):(\d+)\]-~>\[(\d+):(\d+)\](?:\{[^}]*\})?(?:\s+(.*))?$",
)
# 箭頭依「來源訊號」上色：16 色，白底可辨，避開淺黃與格線灰；來源超過 16 個時循環。
_EDGE_PALETTE = (
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
    "#9467bd", "#8c564b", "#e377c2", "#17becf",
    "#bcbd22", "#006d77", "#7f0000", "#0b3d91",
    "#6a994e", "#b5651d", "#5e2a84", "#c2185b",
)


def _timing_signals_flat(signals: list) -> list[dict]:
    """Flatten WaveJSON signal tree to individual lane dicts."""
    flat: list[dict] = []
    for item in signals:
        if isinstance(item, dict):
            flat.append(item)
        elif isinstance(item, list):
            flat.extend(_timing_signals_flat(item))
    return flat


def _timing_period_count(signals_flat: list[dict]) -> int:
    try:
        periods = max(len(w.get("wave", [])) for w in signals_flat if "async" not in w)
    except ValueError:
        periods = 0
    if signals_flat:
        async_max = max((w.get("async", [0])[-1] for w in signals_flat), default=0)
        periods = max(periods, async_max)
    return periods


class _TimingDiagramDualLabels:
    """Schemdraw TimingDiagram with signal names on both left and right."""

    @classmethod
    def from_json(cls, wave: str, **kwargs):
        from schemdraw import logic
        from schemdraw.segments import SegmentText

        element = logic.TimingDiagram.from_json(wave, **kwargs)
        signals_flat = _timing_signals_flat(element.wave.get("signal", []))
        periods = _timing_period_count(signals_flat)
        x_right = periods * 2 * element.yheight * element.hscale
        textpad = 0.2
        y0 = 0.0
        namecolors: dict[str, str] = {}
        for signal in signals_flat:
            name = signal.get("name", "")
            color = signal.get("namecolor") or element.namecolor
            if name:
                namecolors[name] = color
                element.segments.append(
                    SegmentText(
                        (x_right + textpad, y0),
                        name,
                        align=("left", "bottom"),
                        fontsize=element.fontsize,
                        color=color,
                    )
                )
            y0 -= element.yheight + element.ygap
        # Schemdraw 在建構時已用單一 namecolor 畫好左側名稱，這裡依 lane 的名稱色覆寫。
        for seg in element.segments:
            if isinstance(seg, SegmentText) and seg.xy[0] < 0 and seg.text in namecolors:
                seg.color = namecolors[seg.text]
        return element




def build_schemdraw_extended_edges(
    signals: list[dict],
    pending: list[ConditionEdgePending],
    source_colors: dict[str, str] | None = None,
) -> list[str]:
    """Map condition edges to Schemdraw extended notation using sim step indices.

    *source_colors* maps a source lane name to its arrow color; an edge whose
    source has no entry keeps Schemdraw's default color.
    """
    name_to_idx = {str(s["name"]): i for i, s in enumerate(signals)}
    colors = source_colors or {}
    edges: list[str] = []
    for dep_step, out_step, dep_lane, out_lane, _kind in pending:
        dsi = name_to_idx[str(dep_lane["name"])]
        osi = name_to_idx[str(out_lane["name"])]
        color = colors.get(str(dep_lane["name"]))
        style = f"{{{color}}}" if color else ""
        edges.append(f"[{dsi}:{dep_step}]-~>[{osi}:{out_step}]{style}")
    return edges


def _rail_edge_colors(config: PowerSeqConfig) -> dict[str, str]:
    """rail 名 -> 箭頭色：依 config.rails 中 input/output 的順序取色，與 lane 篩選與合併無關。"""
    lane_rails = [r for r in config.rails if r.seq_type in ("input", "output")]
    return {r.name: _EDGE_PALETTE[i % len(_EDGE_PALETTE)] for i, r in enumerate(lane_rails)}


def _port_rails(config: PowerSeqConfig) -> dict[str, PowerRail]:
    return {_port_for_rail(r): r for r in config.rails if r.seq_type in ("input", "output")}


@dataclass(frozen=True)
class SelectionRow:
    """Nodes… 清單的一列：一個純量，或一個向量的一個 slice 群組（else 也是一組）。"""

    label: str
    members: tuple[PowerRail, ...]


def _slice_list(head: PowerRail) -> list:
    return head.wave_slices if head.seq_type == "input" else head.slices


def _vector_slice_number(rail: PowerRail, name_to_rail: dict[str, PowerRail], params) -> int:
    """向量元素所屬的 slice 群組編號（1 起算，ELSE_GROUP 為 else）。"""
    head = name_to_rail[rail.group_base]
    gv_row, gv_col = unflatten(rail.bit_index, rail.dim_params, params)
    return slice_group_of(_slice_list(head), gv_row, gv_col)


def _slice_row_label(head: PowerRail, number: int, params) -> str:
    base = head.group_base
    slices = _slice_list(head)
    if not slices:
        return base
    if number == ELSE_GROUP:
        axis = slices[0].axis
        covered = {i for sg in slices if sg.axis == axis for i in sg.rows}
        size = slice_axis_size(head.dim_params, axis, params)
        rest = [i for i in range(size) if i not in covered]
        return f"{base}  {slice_group_title('else', axis, rest)}"
    group = slices[number - 1]
    return f"{base}  {slice_group_title(slice_group_label(number - 1), group.axis, group.rows)}"


def schemdraw_selection_rows(rails: list[PowerRail], parameters) -> list[SelectionRow]:
    """Nodes… 清單的列：純量一列；向量每個 slice 群組一列（依序，else 最後）。"""
    name_to_rail = rail_index(rails)
    rows: list[SelectionRow] = []
    for node in group_rails_into_nodes(rails):
        head = node[0]
        if head.group_base is None:
            rows.append(SelectionRow(head.name, (head,)))
            continue
        numbers = [_vector_slice_number(rail, name_to_rail, parameters) for rail in node]
        slice_count = len(_slice_list(head))
        for number in [*range(1, slice_count + 1), ELSE_GROUP]:
            members = tuple(rail for rail, n in zip(node, numbers) if n == number)
            if members:
                rows.append(SelectionRow(_slice_row_label(head, number, parameters), members))
    return rows


def _arrow_signatures(pending, rail_of_lane: dict[int, PowerRail]):
    """每個 rail 的進出箭頭：(對方 rail, 來源步, 目標步)。"""
    incoming: dict[str, set] = defaultdict(set)
    outgoing: dict[str, set] = defaultdict(set)
    for dep_step, out_step, dep_lane, out_lane, _kind in pending:
        dep = rail_of_lane[id(dep_lane)].name
        out = rail_of_lane[id(out_lane)].name
        incoming[out].add((dep, dep_step, out_step))
        outgoing[dep].add((out, dep_step, out_step))
    return incoming, outgoing


def _is_full_rectangle(head: PowerRail, members: list[PowerRail], params) -> bool:
    coords = [unflatten(m.bit_index, head.dim_params, params) for m in members]
    rows = {r for r, _ in coords}
    cols = {c for _, c in coords}
    return len(members) == len(rows) * len(cols)


def _merged_lane_name(head: PowerRail, members: list[PowerRail], params) -> str:
    """合併 lane 的名稱：每一維列出索引區間，例如 oOUT[0-1]、oOUT[0-1][0-3]。"""
    prefix = "i" if head.seq_type == "input" else "o"
    coords = [unflatten(m.bit_index, head.dim_params, params) for m in members]
    rows = format_index_ranges([r for r, _ in coords])
    if len(head.dim_params) == 1:
        return f"{prefix}{head.group_base}[{rows}]"
    cols = format_index_ranges([c for _, c in coords])
    return f"{prefix}{head.group_base}[{rows}][{cols}]"


def _refined_merge_classes(
    initial: dict[str, object],
    incoming: dict[str, set],
    outgoing: dict[str, set],
) -> dict[str, int]:
    """合併類別：起始類別（base、slice、波形）相同者，再比較箭頭對方所屬的類別，反覆細分直到穩定。

    箭頭以「對方的類別」比較而非對方名字：`IN[i]` 與 `IN[j]` 若各自只驅動類別相同的元素，即視為同一類。
    """
    classes: dict[str, object] = dict(initial)
    while True:
        signature = {
            name: (
                classes[name],
                frozenset((classes[dep], dep_step, out_step) for dep, dep_step, out_step in incoming.get(name, ())),
                frozenset((classes[out], dep_step, out_step) for out, dep_step, out_step in outgoing.get(name, ())),
            )
            for name in classes
        }
        ids: dict[object, int] = {}
        refined = {name: ids.setdefault(sig, len(ids)) for name, sig in signature.items()}
        if len(ids) == len(set(classes.values())):
            return refined
        classes = refined


def _schemdraw_lanes(config, result, include_rails, edge_kinds):
    """Schemdraw 的 lane 與箭頭：同一 slice 內，波形與箭頭都相同的向量元素合併成一條 lane。

    合併判斷用完整資料（不受 include_rails／edge_kinds 影響），名稱與顏色才不會隨篩選改變；
    篩選只決定哪些合併後的 lane 與箭頭要畫。
    """
    params = config.parameters
    signals, lanes = _build_export_lanes(config, result, include_rails)
    pending = _collect_condition_edge_pending(
        config, result, lanes, edge_kinds=edge_kinds, through_internal=True,
    )
    if not lanes:
        return signals, pending, {}
    _, full_lanes = _build_export_lanes(config, result, None)
    full_pending = _collect_condition_edge_pending(config, result, full_lanes, through_internal=True)
    ports = _port_rails(config)
    incoming, outgoing = _arrow_signatures(
        full_pending, {id(lane): ports[port] for port, lane in full_lanes.items()},
    )
    name_to_rail = rail_index(config.rails)

    initial: dict[str, object] = {}
    for rail in config.rails:
        port = _port_for_rail(rail) if rail.seq_type in ("input", "output") else None
        if port is None:
            continue
        if rail.group_base is None or not rail.dim_params:
            initial[rail.name] = ("single", rail.name)
        else:
            initial[rail.name] = (
                rail.group_base,
                _vector_slice_number(rail, name_to_rail, params),
                full_lanes[port]["wave"],
            )
    classes = _refined_merge_classes(initial, incoming, outgoing)

    groups: dict[int, list[PowerRail]] = {}
    for rail in config.rails:
        port = _port_for_rail(rail) if rail.seq_type in ("input", "output") else None
        if port is None or port not in lanes:
            continue
        groups.setdefault(classes[rail.name], []).append(rail)

    member_lists: list[list[PowerRail]] = []
    for members in groups.values():
        head = members[0]
        if len(members) > 1 and len(head.dim_params) == 2 and not _is_full_rectangle(head, members, params):
            member_lists.extend([m] for m in members)  # 非矩形無法用區間命名，逐元素畫
        else:
            member_lists.append(members)
    order = {rail.name: i for i, rail in enumerate(config.rails)}
    member_lists.sort(key=lambda ms: order[ms[0].name])

    colors = _rail_edge_colors(config)
    merged_signals: list[dict] = []
    lane_of_rail: dict[str, dict] = {}
    color_of_lane: dict[str, str] = {}
    for members in member_lists:
        head = members[0]
        base_lane = lanes[_port_for_rail(head)]
        name = base_lane["name"] if len(members) == 1 else _merged_lane_name(head, members, params)
        lane = {**base_lane, "name": name}
        merged_signals.append(lane)
        color_of_lane[name] = colors[head.name]
        for member in members:
            lane_of_rail[member.name] = lane

    filtered_rail = {id(lane): ports[port] for port, lane in lanes.items()}
    remapped: list[ConditionEdgePending] = []
    seen: set[tuple[int, int, str, str]] = set()
    for dep_step, out_step, dep_lane, out_lane, kind in pending:
        dep = lane_of_rail[filtered_rail[id(dep_lane)].name]
        out = lane_of_rail[filtered_rail[id(out_lane)].name]
        key = (dep_step, out_step, dep["name"], out["name"])
        if key in seen:
            continue
        seen.add(key)
        remapped.append((dep_step, out_step, dep, out, kind))
    return merged_signals, remapped, color_of_lane


def generate_schemdraw_doc(
    config: PowerSeqConfig,
    scenario: TimingScenario | None = None,
    *,
    output_filename: str | None = None,
    include_rails: frozenset[str] | None = None,
    edge_kinds: frozenset[str] | None = None,
) -> dict:
    """WaveJSON body for Schemdraw: no node letters, extended edges from sim steps."""
    scenario = scenario or default_scenario_for_config(config)
    result = simulate(config, scenario)
    steps = result.steps
    signals, pending, source_colors = _schemdraw_lanes(
        config, result, include_rails, edge_kinds,
    )
    # 每條 lane 的名稱色 = 它的來源色；箭頭同色，因此字色與它發出的箭頭對齊。
    for lane in signals:
        color = source_colors.get(str(lane["name"]))
        if color:
            lane["namecolor"] = color
    edges = build_schemdraw_extended_edges(signals, pending, source_colors)

    head_title = _head_title_from_filename(output_filename, config.module_name)

    kinds = edge_kinds if edge_kinds is not None else TIMING_EDGE_BOTH
    edge_note = ""
    if kinds == TIMING_EDGE_HI_ONLY:
        edge_note = ", arrows=Hi"
    elif kinds == TIMING_EDGE_LO_ONLY:
        edge_note = ", arrows=Lo"
    lane_note = ""
    if include_rails is not None:
        exportable = sum(
            1 for r in config.rails
            if r.seq_type in ("input", "output")
        )
        lane_note = f", {len(signals)}/{exportable} lanes"

    doc: dict = {
        "head": {
            "text": (
                f"{head_title} ({steps} steps, hscale="
                f"{norm_hscale(scenario.hscale)}, i*=in o*=out{lane_note}{edge_note})\n"
                f"Author: {TIMING_AUTHOR}"
            ),
            "tick": 0,
            "every": _head_every(steps),
        },
        "foot": {
            "text": (
                "Arrows: deps to output GPIO; .hi/.lo on outputs trace to cond inputs. "
                "Logic sim, not RTL."
            ),
        },
        "signal": signals,
        "config": {
            "skin": "narrow",
            "hscale": norm_hscale(scenario.hscale),
        },
    }
    if edges:
        doc["edge"] = edges

    errs = validate_timing_doc(doc, steps)
    if errs:
        doc["foot"]["text"] += " Validation: " + "; ".join(errs[:3])
    return doc


def render_schemdraw_png_bytes(doc: dict, *, dpi: float = 96) -> bytes:
    """Render Schemdraw timing diagram to PNG bytes (for GUI preview)."""
    try:
        from schemdraw import Drawing
    except ImportError as e:
        raise ImportError(
            "Schemdraw is not installed. Run: pip install schemdraw"
        ) from e

    with Drawing(show=False) as drawing:
        _TimingDiagramDualLabels.from_json(json.dumps(doc))
        drawing.draw(show=False)
        return drawing.get_imagedata("png")


def render_schemdraw_svg_bytes(doc: dict) -> bytes:
    """Render Schemdraw timing diagram to SVG bytes without a GUI backend."""
    try:
        from schemdraw import Drawing
    except ImportError as e:
        raise ImportError(
            "Schemdraw is not installed. Run: pip install schemdraw"
        ) from e

    with Drawing(show=False, canvas="svg") as drawing:
        _TimingDiagramDualLabels.from_json(json.dumps(doc))
        drawing.draw(show=False)
        return drawing.get_imagedata("svg")


def render_schemdraw(doc: dict, output_path: str) -> None:
    """Write SVG, PNG, or PDF from a Schemdraw-ready WaveJSON *doc*."""
    try:
        from schemdraw import Drawing
    except ImportError as e:
        raise ImportError(
            "Schemdraw is not installed. Run: pip install schemdraw"
        ) from e

    ext = os.path.splitext(output_path)[1].lower()
    if ext not in _SCHEMDRAW_OUTPUT_EXTS:
        raise ValueError(
            f"Unsupported Schemdraw output format: {ext!r} (use .svg, .png, or .pdf)"
        )

    if ext in _SCHEMDRAW_MPL_EXTS:
        from schemdraw import use
        try:
            use("matplotlib")
        except ValueError as e:
            raise ImportError(
                f"Schemdraw {ext} export requires matplotlib. Run: pip install matplotlib"
            ) from e

    with Drawing(file=output_path, show=False) as _drawing:
        _TimingDiagramDualLabels.from_json(json.dumps(doc))


def export_schemdraw(
    config: PowerSeqConfig,
    scenario: TimingScenario | None = None,
    *,
    output_filename: str,
    include_rails: frozenset[str] | None = None,
    edge_kinds: frozenset[str] | None = None,
) -> None:
    """Simulate, build Schemdraw WaveJSON, render to *output_filename*."""
    doc = generate_schemdraw_doc(
        config,
        scenario,
        output_filename=output_filename,
        include_rails=include_rails,
        edge_kinds=edge_kinds,
    )
    render_schemdraw(doc, output_filename)


def export_schemdraw_from_options(
    config: PowerSeqConfig,
    scenario: TimingScenario | None,
    options: TimingExportOptions,
    output_filename: str,
) -> None:
    export_schemdraw(
        config,
        scenario,
        output_filename=output_filename,
        include_rails=options.include_rails,
        edge_kinds=options.edge_kinds,
    )


def schemdraw_edges_forward_in_time(doc: dict) -> list[tuple[str, int, str, int]]:
    """Return edges where dep period > out period (should be empty)."""
    signals = doc.get("signal", [])
    backward: list[tuple[str, int, str, int]] = []
    for edge in doc.get("edge") or []:
        m = _SCHEMDRAW_EDGE_RE.match(edge)
        if not m:
            continue
        dsi, dp, osi, op = (int(m.group(i)) for i in range(1, 5))
        if dp > op:
            backward.append((signals[dsi]["name"], dp, signals[osi]["name"], op))
    return backward
