"""
時序邏輯模擬：依使用者定義的 input 波形 + output 依賴/cycle 推算各 rail 邏輯值。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from core.cond_ir import CONDITION_KINDS, CondTree, CondVisitor, resolve_item
from core.config_models import (
    DEFAULT_PULSE,
    PowerRail,
    PowerSeqConfig,
    build_timing_scenario,
    parse_pulse_period,
    rail_index,
)
from core.constants import DEP_HIGH, DEP_LOW
from core.group_logic import eval_intra_op
from core.naming import internal_sig
from core.param_expr import eval_width
from core.timing_models import InputWaveSpec, TimingScenario
from core.vector_lower import materialize_tree, tree_for_rail


@dataclass
class SimResult:
    steps: int
    pulse_active: list[set[str]]  # per step which pulses tick
    raw_inputs: dict[str, list[int]]
    output_hi_cond: dict[str, list[int]]
    output_lo_cond: dict[str, list[int]]
    output_force_cond: dict[str, list[int]]
    output_values: dict[str, list[int]]
    output_states: dict[str, list[str]]
    # 組合邏輯每步實際讀到的準位（output 為讀取時的 GPIO、internal／no-cell 為組合值），鍵為 internal_sig。
    level_trace: dict[str, list[int]] = field(default_factory=dict)


def _pulse_scale_units(pulse_name: str) -> int:
    """相對於 1us 的倍率（用於判斷第幾步該 pulse tick）。"""
    parsed = parse_pulse_period(pulse_name)
    if parsed is None:
        return 1
    period, unit = parsed
    return max(1, period * (1000 if unit == "ms" else 1))


def _expand_wave_tokens(
    s: str, i: int, prev: int, cap: int,
) -> tuple[list[int], int, int]:
    """遞迴展開 wave 表達式，直到字串結束或遇到未配對的 ')'。

    支援：0/1（位元）、./|（延續前一位元）、{n}（量詞，重複前一單位至剛好 n 次）、
    (...)（群組，可巢狀與被量化）、裸數字（沿用舊「重複前一電平」相容行為）。
    回傳 (bits, next_index, prev_level)。cap 用來避免巨量展開。
    """
    out: list[int] = []
    last_unit: list[int] | None = None  # 上一個單位的 bits（供 {n} 重複）
    n = len(s)
    while i < n:
        ch = s[i]
        if ch.isspace():
            i += 1
            continue
        if ch == ")":
            break
        if ch in "01":
            prev = int(ch)
            unit = [prev]
            out.extend(unit)
            last_unit = unit
            i += 1
        elif ch in ".|":
            unit = [prev]
            out.extend(unit)
            last_unit = unit
            i += 1
        elif ch == "(":
            sub, ni, prev = _expand_wave_tokens(s, i + 1, prev, cap)
            if ni < n and s[ni] == ")":
                ni += 1
            out.extend(sub)
            last_unit = sub
            i = ni
        elif ch == "{":
            j = i + 1
            while j < n and s[j].isdigit():
                j += 1
            num_str = s[i + 1:j]
            if j < n and s[j] == "}":
                j += 1
            if num_str and last_unit is not None:
                count = int(num_str)
                base = len(out) - len(last_unit)
                if count <= 0:
                    del out[base:]
                    last_unit = None
                else:
                    for _ in range(count - 1):
                        if len(out) >= cap:
                            break
                        out.extend(last_unit)
                    if last_unit:
                        prev = last_unit[-1]
            i = j
        elif ch.isdigit():
            # 舊版裸數字：重複前一電平（向後相容）
            j = i
            while j < n and s[j].isdigit():
                j += 1
            repeat = int(s[i:j])
            for _ in range(repeat):
                if len(out) >= cap:
                    break
                out.append(prev)
            last_unit = [prev] * repeat if repeat > 0 else None
            i = j
        else:
            i += 1
    return out, i, prev


def expand_wave_pattern(pattern: str, length: int) -> list[int]:
    """將 wave 字串展開為 length 個 0/1。

    支援 0/1/./|、量詞 {n} 與群組 (...)（regex 風格），例如 0{29}1、(10){3}。
    不足以 length 時補最後電平、超過則截斷。
    """
    if length <= 0:
        return []
    mode = pattern.strip()
    if mode in ("", "constant_0", "0"):
        return [0] * length
    if mode in ("constant_1", "1"):
        return [1] * length

    bits, _, _ = _expand_wave_tokens(mode, 0, 0, length)
    if not bits:
        return [0] * length
    if len(bits) < length:
        bits = bits + [bits[-1]] * (length - len(bits))
    return bits[:length]


def _get_inv_use(
    gi: int,
    ii: int,
    dep: str,
    inv_groups: list[list[bool]],
    use_groups: list[list[str]],
) -> tuple[bool, str]:
    inv = False
    use = "self"
    try:
        inv = bool(inv_groups[gi][ii])
    except IndexError:
        pass
    try:
        use = use_groups[gi][ii]
    except IndexError:
        pass
    if dep in (DEP_HIGH, DEP_LOW):
        use = "self"
    return inv, use


def _eval_spec_groups(
    groups: list[list[str]],
    inv_groups: list[list[bool]],
    use_groups: list[list[str]],
    kind: str,
    name_to_rail: dict[str, PowerRail],
    raw: dict[str, int],
    out_hi: dict[str, int],
    out_lo: dict[str, int],
    out_force: dict[str, int],
    out_val: dict[str, int],
    group_inv: list[bool] | None = None,
    intra_op: list[str] | None = None,
    take_groups: list[list[dict | None]] | None = None,
    params=None,
    gv_row: int | None = None,
    gv_col: int | None = None,
) -> int:
    """評估 input 的 hi/lo 訊號條件（group 內 Operation、groups 間 OR）。

    注意這不是 `depends_on_*`，而是 InputWaveSpec 的激勵條件，語意也不同：
    空 group 直接略過（不當成 0），且 `use=hi/lo/force` 查不到時 fallback 到該 rail 的
    準位而非 0。無 take 的 output 引用保留舊路徑；帶 take 時透過 `core.cond_ir` 解析並材質化，
    同時保留無條件線時 fallback 到準位的行為。
    """
    if not groups:
        return 0
    group_inv = group_inv or []
    intra_op = intra_op or []
    leaf_eval = _SimCond(name_to_rail, raw, out_hi, out_lo, out_force, out_val)
    take_groups = take_groups or []
    group_results = []
    for gi, group in enumerate(groups):
        if not group:
            continue
        terms = []
        for ii, d in enumerate(group):
            inv, use = _get_inv_use(gi, ii, d, inv_groups, use_groups)
            take = (
                take_groups[gi][ii]
                if gi < len(take_groups) and ii < len(take_groups[gi])
                else None
            )
            dep = name_to_rail.get(d)
            if take is None and dep is not None and dep.seq_type == "output":
                sig = internal_sig(d)
                fallback = out_val.get(sig, 0)
                if use == "hi":
                    v = out_hi.get(sig, fallback)
                elif use == "lo":
                    v = out_lo.get(sig, fallback)
                elif use == "force":
                    v = out_force.get(sig, fallback)
                else:
                    v = fallback
                if inv:
                    v = 1 - v
            else:
                tree = resolve_item(d, inv, use, name_to_rail, take)
                tree = materialize_tree(tree, params, gv_row, gv_col)
                v = tree.accept(leaf_eval)
            terms.append(v)
        if terms:
            op = intra_op[gi] if gi < len(intra_op) else "and"
            gr = eval_intra_op(op, terms)
            if gi < len(group_inv) and group_inv[gi]:
                gr = 1 - gr
            group_results.append(gr)
    return 1 if any(group_results) else 0


def _input_inst_hi_lo(
    spec: InputWaveSpec,
    step: int,
    hi_wave_bits: list[int],
    lo_wave_bits: list[int],
    name_to_rail: dict[str, PowerRail],
    raw: dict[str, int],
    out_hi: dict[str, int],
    out_lo: dict[str, int],
    out_force: dict[str, int],
    out_val: dict[str, int],
    owner: PowerRail,
    params,
) -> tuple[int, int]:
    """當步 hi/lo 條件是否成立（供下一格延遲用）。"""
    has_takes = (
        (spec.hi_mode == "depends" and bool(spec.hi_groups)
         and any(take is not None for group in spec.hi_take_groups for take in group))
        or (spec.lo_mode == "depends" and bool(spec.lo_groups)
            and any(take is not None for group in spec.lo_take_groups for take in group))
    )
    gv_row, gv_col = _input_take_coordinates(owner, params, has_takes)
    if spec.hi_mode == "depends" and spec.hi_groups:
        hi = _eval_spec_groups(
            spec.hi_groups, spec.hi_inv_groups, spec.hi_use_groups, "hi",
            name_to_rail, raw, out_hi, out_lo, out_force, out_val,
            spec.hi_group_inv, spec.hi_intra_op, spec.hi_take_groups,
            params, gv_row, gv_col,
        )
    elif spec.hi_mode == "constant_1":
        hi = 1
    elif spec.hi_mode == "constant_0":
        hi = 0
    elif spec.hi_mode == "custom":
        hi = hi_wave_bits[step] if step < len(hi_wave_bits) else 0
    else:
        hi = 0

    lo = 0
    if spec.lo_mode == "depends" and spec.lo_groups:
        lo = _eval_spec_groups(
            spec.lo_groups, spec.lo_inv_groups, spec.lo_use_groups, "lo",
            name_to_rail, raw, out_hi, out_lo, out_force, out_val,
            spec.lo_group_inv, spec.lo_intra_op, spec.lo_take_groups,
            params, gv_row, gv_col,
        )
    elif spec.lo_mode == "constant_1":
        lo = 1
    elif spec.lo_mode == "custom":
        lo = lo_wave_bits[step] if step < len(lo_wave_bits) else 0
    return hi, lo


def _input_take_coordinates(
    rail: PowerRail, params, required: bool,
) -> tuple[int | None, int | None]:
    """把扁平 input bit index 還原成其 1D/2D take 座標。"""
    if not required:
        return None, None
    dims = rail.dim_params or []
    if not dims:
        return None, None  # 純量 input 沒有座標；固定索引 take 不需要 gv
    if len(dims) == 1:
        return rail.bit_index, None
    if len(dims) == 2:
        col_size = eval_width(dims[1], params)
        if col_size <= 0:
            raise ValueError(f"{rail.name}: input vector col 維度必須大於 0")
        return divmod(rail.bit_index, col_size)
    raise ValueError(f"{rail.name}: input vector take 僅支援 1D/2D")


def _input_permit_hi_c(spec: InputWaveSpec, inst_hi: int) -> int:
    """Hi 用於 hi∧lo permit 衝突（含 constant/custom 的即時 hi）。"""
    if spec.hi_mode == "depends" and spec.hi_groups:
        return 1 if inst_hi else 0
    if spec.hi_mode == "constant_1":
        return 1
    if spec.hi_mode == "custom":
        return 1 if inst_hi else 0
    return 0


def _input_enable_flags(spec: InputWaveSpec) -> tuple[bool, bool]:
    """該 lane 的條件是否可能成立（"High (1)" 恆成立、"Low (0)" 恆不成立）。"""
    enable_hi = (
        (spec.hi_mode == "depends" and bool(spec.hi_groups))
        or spec.hi_mode in ("custom", "constant_1")
    )
    enable_lo = (
        (spec.lo_mode == "depends" and bool(spec.lo_groups))
        or spec.lo_mode in ("custom", "constant_1")
    )
    return enable_hi, enable_lo


def _input_apply_armed(spec: InputWaveSpec, fsm: _PermitGpioFsm) -> int:
    """Phase A：套用上一拍 arm 的邊，回傳當拍 GPIO（不評估條件，順序無關）。"""
    enable_hi, enable_lo = _input_enable_flags(spec)
    if enable_hi or enable_lo:
        fsm.apply_armed(rise_on_hi=enable_hi, fall_on_lo=enable_lo)
    return fsm.gpio


def _input_rearm(
    spec: InputWaveSpec, inst_hi: int, inst_lo: int, fsm: _PermitGpioFsm,
) -> None:
    """Phase B：依當拍條件重新 arm（下一拍才翻轉）。"""
    enable_hi, enable_lo = _input_enable_flags(spec)
    if enable_hi or enable_lo:
        hi_c = _input_permit_hi_c(spec, inst_hi)
        lo_c = (1 if inst_lo else 0) if enable_lo else 0
        fsm.rearm(hi_c, lo_c, rise_on_hi=enable_hi, fall_on_lo=enable_lo)


class _SimCond(CondVisitor):
    """把 CondTree 求值成 0/1。

    準位：input 讀腳位（raw），output 讀該 rail 實際輸出（out_val），對齊 Verilog/C。
    """

    def __init__(
        self,
        name_to_rail: dict[str, PowerRail],
        raw: dict[str, int],
        out_hi: dict[str, int],
        out_lo: dict[str, int],
        out_force: dict[str, int],
        out_val: dict[str, int],
        int_val: dict[str, int] | None = None,
    ):
        self.name_to_rail = name_to_rail
        self.raw = raw
        self.out_hi = out_hi
        self.out_lo = out_lo
        self.out_force = out_force
        self.out_val = out_val
        self.int_val = int_val or {}

    def const(self, value: int) -> int:
        return value

    def level(self, name: str) -> int:
        dep = self.name_to_rail.get(name)
        if dep is not None and dep.has_pseqcell:
            return self.out_val.get(internal_sig(name), 0)
        if dep is not None and dep.seq_type in ("internal", "output"):
            # internal 與 no-cell output 都是組合 wire，讀當拍組合值
            return self.int_val.get(internal_sig(name), 0)
        return self.raw.get(name, 0)

    def cond(self, name: str, kind: str) -> int:
        channel = {"hi": self.out_hi, "lo": self.out_lo, "force": self.out_force}[kind]
        return channel.get(internal_sig(name), 0)

    def invert(self, operand: int) -> int:
        return 1 - operand

    def group(self, op: str, items: list[int], inv: bool) -> int:
        value = eval_intra_op(op, items)
        return 1 - value if inv else value

    def any_group(self, groups: list[int]) -> int:
        return 1 if any(groups) else 0

    def take_ref(self, node):
        raise NotImplementedError("dim-vector take 尚未接線（階段F：模擬器）")


def eval_tree_at_step(
    tree: CondTree,
    name_to_rail: dict[str, PowerRail],
    result: SimResult,
    step: int,
    overrides: dict[tuple[str, str], int] | None = None,
) -> int:
    """以 result 在 step 的逐步值重算條件樹（與模擬同一套 _SimCond 語意）。

    overrides 以 (名稱, "level"|"hi"|"lo"|"force") 覆寫單一來源，供穿透箭頭做反事實判斷。
    """
    raw = {name: values[step] for name, values in result.raw_inputs.items()}
    levels = {sig: values[step] for sig, values in result.level_trace.items()}
    hi = {sig: values[step] for sig, values in result.output_hi_cond.items()}
    lo = {sig: values[step] for sig, values in result.output_lo_cond.items()}
    force = {sig: values[step] for sig, values in result.output_force_cond.items()}
    channels = {"hi": hi, "lo": lo, "force": force}
    for (name, kind), value in (overrides or {}).items():
        if kind == "level":
            if name in raw:
                raw[name] = value
            else:
                levels[internal_sig(name)] = value
        else:
            channels[kind][internal_sig(name)] = value
    return tree.accept(_SimCond(name_to_rail, raw, hi, lo, force, levels, levels))


def _finest_pulse_scale(pulses: list[str]) -> int:
    if not pulses:
        return 1
    return min(max(1, _pulse_scale_units(p)) for p in pulses)


def _pulses_active_at_step(step: int, pulses: list[str]) -> set[str]:
    """每步以最細 pulse 為時間格，較慢 pulse 依比例 tick。"""
    active: set[str] = set()
    base_scale = _finest_pulse_scale(pulses)
    for p in pulses or [DEFAULT_PULSE]:
        scale = max(1, _pulse_scale_units(p))
        rel = max(1, scale // base_scale)
        if step % rel == 0:
            active.add(p)
    return active or {DEFAULT_PULSE}


class _PermitGpioFsm:
    """pwrcell permit rules; armed edge applies at start of next tick (sim step)."""

    def __init__(self, init: int = 0):
        self.gpio = init
        self.hi_permit = 0
        self.lo_permit = 0
        self._armed_hi = 0
        self._armed_lo = 0

    def apply_armed(
        self,
        *,
        rise_on_hi: bool = True,
        fall_on_lo: bool = True,
    ) -> int:
        """套用上一拍 arm 的邊（在 step 開頭、評估條件前）。與條件無關，順序無關。"""
        if rise_on_hi and self.gpio == 0 and self._armed_hi:
            self.gpio = 1
        elif fall_on_lo and self.gpio == 1 and self._armed_lo:
            self.gpio = 0
        return self.gpio

    def rearm(
        self,
        hi_c: int,
        lo_c: int,
        *,
        rise_on_hi: bool = True,
        fall_on_lo: bool = True,
    ) -> None:
        """依當拍條件重新 arm（下一拍才會套用）。"""
        hi_c = 1 if hi_c else 0
        lo_c = 1 if lo_c else 0
        if self.gpio:
            self.hi_permit = 0
            if not (hi_c and lo_c):
                self.lo_permit = 1 if fall_on_lo else 0
            self._armed_lo = 1 if (fall_on_lo and self.lo_permit and lo_c) else 0
            self._armed_hi = 0
        else:
            self.lo_permit = 0
            if not (hi_c and lo_c):
                self.hi_permit = 1 if rise_on_hi else 0
            self._armed_hi = 1 if (rise_on_hi and self.hi_permit and hi_c) else 0
            self._armed_lo = 0

    def tick(
        self,
        hi_c: int,
        lo_c: int,
        *,
        rise_on_hi: bool = True,
        fall_on_lo: bool = True,
    ) -> int:
        self.apply_armed(rise_on_hi=rise_on_hi, fall_on_lo=fall_on_lo)
        self.rearm(hi_c, lo_c, rise_on_hi=rise_on_hi, fall_on_lo=fall_on_lo)
        return self.gpio


class _OutputFsm:
    """Output GPIO — permit FSM + force."""

    def __init__(self, rail: PowerRail):
        self._rail = rail
        self._fsm = _PermitGpioFsm(1 if rail.init else 0)
        self._lo_ticks = 0

    @property
    def output(self) -> int:
        return self._fsm.gpio

    def _reset_pending(self) -> None:
        self._lo_ticks = 0
        self._fsm._armed_hi = 0
        self._fsm._armed_lo = 0

    def _pulse_active(self, pulse_name: str, active_pulses: set[str]) -> bool:
        return (pulse_name or DEFAULT_PULSE) in active_pulses

    def apply_step(self) -> int:
        """Pass A：套用上一拍 arm 的邊，回傳當拍 GPIO。與條件無關 → 順序無關。"""
        self._fsm.apply_armed()
        return self._fsm.gpio

    def commit(
        self,
        hi_cond: int,
        lo_cond: int,
        force_cond: int,
    ) -> int:
        """Pass B：依當拍（已套用邊的）準位評估條件，force 即時覆寫、否則 arm 下一拍。

        rise/fall 對稱：條件成立後下一 T 轉態，不模擬 cycle_hi/cycle_lo（邏輯預覽，非 RTL）。
        """
        if force_cond:
            self._fsm.hi_permit = 0
            self._fsm.lo_permit = 0
            self._reset_pending()
            self._fsm.gpio = 1 if self._rail.force_val else 0
            return self._fsm.gpio

        hi_c = 1 if hi_cond else 0
        lo_c = 1 if lo_cond else 0
        self._lo_ticks = 0
        self._fsm.rearm(hi_c, lo_c)
        return self._fsm.gpio


def _output_cond_predecessors(
    rail: PowerRail,
    name_to_rail: dict[str, PowerRail],
    input_specs: dict[str, InputWaveSpec],
) -> set[str]:
    """Output deps whose hi/lo/force condition must be evaluated before *rail*.

    use=self on an output reads GPIO (cur_val) and does not create an edge.
    Input deps expand to outputs referenced in that input's condition groups.
    """
    preds: set[str] = set()
    for kind in ("hi", "lo", "force"):
        groups = getattr(rail, f"get_{kind}_groups")()
        get_use = getattr(rail, f"get_{kind}_use")
        for gi, group in enumerate(groups or []):
            for ii, dep in enumerate(group):
                dr = name_to_rail.get(dep)
                if not dr:
                    continue
                use = get_use(gi, ii, dep)
                if dr.seq_type == "output":
                    if use in ("hi", "lo", "force"):
                        preds.add(dr.name)  # base 名 → head；outputs 以節點名為 key
                elif dr.seq_type == "input":
                    spec = input_specs.get(dep)
                    if spec:
                        for ig in (spec.hi_groups, spec.lo_groups):
                            for grp in ig or []:
                                for d2 in grp:
                                    r2 = name_to_rail.get(d2)
                                    if r2 and r2.seq_type == "output":
                                        preds.add(r2.name)
    return preds


def _output_hi_predecessors(
    rail: PowerRail,
    name_to_rail: dict[str, PowerRail],
    input_specs: dict[str, InputWaveSpec],
) -> set[str]:
    """Hi-path output deps only (legacy alias; prefer _output_cond_predecessors)."""
    return _output_cond_predecessors(rail, name_to_rail, input_specs)


def _outputs_topo_order(
    outputs: list[PowerRail],
    name_to_rail: dict[str, PowerRail],
    input_specs: dict[str, InputWaveSpec],
) -> list[PowerRail]:
    """Topological order for output condition evaluation (hi/lo/force use edges)."""
    by_name = {r.name: r for r in outputs}
    order_pos = {r.name: i for i, r in enumerate(outputs)}
    preds = {
        r.name: _output_cond_predecessors(r, name_to_rail, input_specs) for r in outputs
    }
    remaining = set(by_name)
    ordered: list[PowerRail] = []
    while remaining:
        ready = sorted(
            (n for n in remaining if not (preds[n] & remaining)),
            key=lambda n: order_pos[n],
        )
        if not ready:
            ready = [min(remaining, key=lambda n: order_pos[n])]
        for n in ready:
            ordered.append(by_name[n])
            remaining.remove(n)
    return ordered


def default_scenario_for_config(config: PowerSeqConfig) -> TimingScenario:
    """為所有 input 建立 scenario（優先使用 rail 上 Timing 欄位）。"""
    return build_timing_scenario(config)


def _materialized_trees(config: PowerSeqConfig, outputs: list[PowerRail],
                        name_to_rail: dict[str, PowerRail]) -> dict[tuple[str, str], object]:
    """每個 output×kind 的具體條件樹（階段F 降階，單一來源 core.vector_lower）。"""
    params = config.parameters
    return {
        (rail.name, kind): tree_for_rail(rail, kind, name_to_rail, params)
        for rail in outputs
        for kind in CONDITION_KINDS
    }


def simulate(config: PowerSeqConfig, scenario: TimingScenario) -> SimResult:
    """執行離散 pulse 模擬，回傳各軌跡。"""
    steps = max(10, scenario.steps)
    pulses = list(config.pulses or [DEFAULT_PULSE])

    name_to_rail = rail_index(config.rails)
    inputs = [r for r in config.rails if r.seq_type == "input"]
    outputs = [r for r in config.rails if r.has_pseqcell]
    no_cell_outputs = [
        r for r in config.rails if r.seq_type == "output" and not r.has_pseqcell
    ]
    # internal 與 no-cell output 共享「組合 wire」求值路（只有 Hi、無 cell/pulse）。
    combinational = [r for r in config.rails if r.seq_type == "internal"] + no_cell_outputs
    tree_of = _materialized_trees(config, outputs, name_to_rail)
    params = config.parameters
    tree_internal = {r.name: tree_for_rail(r, "hi", name_to_rail, params) for r in combinational}

    pulse_active = [_pulses_active_at_step(t, pulses) for t in range(steps)]

    input_specs: dict[str, InputWaveSpec] = {}
    input_hi_waves: dict[str, list[int]] = {}
    input_lo_waves: dict[str, list[int]] = {}
    for r in inputs:
        spec = scenario.inputs.get(r.name) or InputWaveSpec()
        input_specs[r.name] = spec
        if spec.hi_mode == "custom":
            input_hi_waves[r.name] = expand_wave_pattern(spec.hi_wave, steps)
        else:
            input_hi_waves[r.name] = [0] * steps
        if spec.lo_mode == "custom":
            input_lo_waves[r.name] = expand_wave_pattern(spec.lo_wave, steps)
        else:
            input_lo_waves[r.name] = [0] * steps

    raw_inputs: dict[str, list[int]] = {r.name: [] for r in inputs}
    input_fsms: dict[str, _PermitGpioFsm] = {}
    for r in inputs:
        # 起始準位一律由 DEB INIT 決定；Hi/Lo 各模式只描述條件何時成立。
        input_fsms[r.name] = _PermitGpioFsm(1 if r.deb_init else 0)

    fsms = {
        internal_sig(r.name): _OutputFsm(r) for r in outputs
    }

    out_hi: dict[str, list[int]] = {s: [] for s in fsms}
    out_lo: dict[str, list[int]] = {s: [] for s in fsms}
    out_force: dict[str, list[int]] = {s: [] for s in fsms}
    out_val: dict[str, list[int]] = {s: [] for s in fsms}
    out_state: dict[str, list[str]] = {s: [] for s in fsms}
    level_trace: dict[str, list[int]] = {
        internal_sig(r.name): [] for r in [*outputs, *combinational]
    }
    # no-cell output 無 FSM，其組合值序列也收進 output_values（供 lanes 顯示 oXXX）。
    for r in no_cell_outputs:
        out_val[internal_sig(r.name)] = []

    out_val_prev: dict[str, int] = {
        internal_sig(r.name): 1 if r.init else 0 for r in outputs
    }

    _instant_hi_modes = ("constant_0", "constant_1")

    for t in range(steps):
        raw_t: dict[str, int] = {
            r.name: (raw_inputs[r.name][-1] if raw_inputs[r.name] else 0)
            for r in inputs
        }
        hi_t: dict[str, int] = {}
        lo_t: dict[str, int] = {}

        # Phase A：套用上一拍 arm 的邊，更新所有 input 的當拍 GPIO。
        # 僅依各自上一拍的 arm，與條件無關 → 順序無關。
        for rail in inputs:
            raw_t[rail.name] = _input_apply_armed(
                input_specs[rail.name], input_fsms[rail.name],
            )

        # Outputs（兩段式，與 input 的 Phase A/B 同構）：
        # Pass A：先套用所有 output 上一拍 arm 的邊，得到當拍準位 cur_val（與條件無關 → 順序無關）。
        #         如此一來，即使是互為迴路的 self 依賴，Pass B 也讀得到來源的「當拍」準位，
        #         不會慢 1 步（消除拓樸序造成的回授 eval lag）。
        # Pass B1：依條件拓撲序評估所有 hi/lo/force（含 output.lo 等跨節點引用）。
        # Pass B2：再 commit FSM（順序與 B1 相同，僅寫入結果）。
        output_order = _outputs_topo_order(outputs, name_to_rail, input_specs)
        cur_val: dict[str, int] = dict(out_val_prev)
        for rail in outputs:
            sig = internal_sig(rail.name)
            cur_val[sig] = fsms[sig].apply_step()

        force_t: dict[str, int] = {}
        # 組合 wire（internal + no-cell output）的當拍值（每步從 0 收斂；純組合環已由 validator 擋）。
        int_val: dict[str, int] = {internal_sig(r.name): 0 for r in combinational}
        # 條件圖可能有環（例：PWRGD.lo → RESET，RESET.hi ← PLTRST ← PWRGD）。
        # 迭代直到 hi/lo/force 與組合值收斂（最多 outputs+combinational+1）。
        for _ in range(len(outputs) + len(combinational) + 1):
            changed = False
            # 先算組合（node 序；DAG 於迭代間傳播），讓 output 條件讀到當拍組合值。
            for r in combinational:
                isig = internal_sig(r.name)
                iv = tree_internal[r.name].accept(
                    _SimCond(name_to_rail, raw_t, hi_t, lo_t, force_t, cur_val, int_val))
                if int_val.get(isig) != iv:
                    changed = True
                int_val[isig] = iv
            for rail in output_order:
                sig = internal_sig(rail.name)
                evaluator = _SimCond(name_to_rail, raw_t, hi_t, lo_t, force_t, cur_val, int_val)
                new_hi = tree_of[(rail.name, "hi")].accept(evaluator)
                new_lo = tree_of[(rail.name, "lo")].accept(evaluator)
                new_force = tree_of[(rail.name, "force")].accept(evaluator)
                if (
                    hi_t.get(sig) != new_hi
                    or lo_t.get(sig) != new_lo
                    or force_t.get(sig) != new_force
                ):
                    changed = True
                hi_t[sig] = new_hi
                lo_t[sig] = new_lo
                force_t[sig] = new_force
            if not changed:
                break

        # 組合邏輯讀到的準位：cur_val 於 commit 之前即為讀取值（force 的覆寫發生在 commit 內）。
        for rail in outputs:
            sig = internal_sig(rail.name)
            level_trace[sig].append(cur_val[sig])
        for rail in combinational:
            sig = internal_sig(rail.name)
            level_trace[sig].append(int_val.get(sig, 0))

        # no-cell output：收斂後的組合值即當拍輸出（無 cell／無延遲）。
        for rail in no_cell_outputs:
            sig = internal_sig(rail.name)
            out_val[sig].append(int_val.get(sig, 0))

        for rail in output_order:
            sig = internal_sig(rail.name)
            out_hi[sig].append(hi_t[sig])
            out_lo[sig].append(lo_t[sig])
            out_force[sig].append(force_t[sig])
            v = fsms[sig].commit(hi_t[sig], lo_t[sig], force_t[sig])
            cur_val[sig] = v
            out_val[sig].append(v)
            out_state[sig].append("high" if v else "low")
            out_val_prev[sig] = v

        # Phase B：所有 output 算完後，依當拍（input GPIO + output）重新 arm 每個 input。
        # 此時 raw_t 已是當拍 input 值、out_val_prev 已含當拍 output 值 → 順序無關。
        for rail in inputs:
            spec = input_specs[rail.name]
            inst_hi, inst_lo = _input_inst_hi_lo(
                spec, t, input_hi_waves[rail.name], input_lo_waves[rail.name],
                name_to_rail, raw_t, hi_t, lo_t, force_t, out_val_prev,
                rail, params,
            )
            _input_rearm(spec, inst_hi, inst_lo, input_fsms[rail.name])

        for rail in inputs:
            raw_inputs[rail.name].append(raw_t[rail.name])

    return SimResult(
        steps=steps,
        pulse_active=pulse_active,
        raw_inputs=raw_inputs,
        output_hi_cond=out_hi,
        output_lo_cond=out_lo,
        output_force_cond=out_force,
        output_values=out_val,
        output_states=out_state,
        level_trace=level_trace,
    )


def _bits_runs(bits: list[int]) -> list[tuple[int, int]]:
    if not bits:
        return []
    runs: list[tuple[int, int]] = []
    cur = bits[0]
    run = 1
    for b in bits[1:]:
        if b == cur:
            run += 1
        else:
            runs.append((cur, run))
            cur = b
            run = 1
    runs.append((cur, run))
    return runs


def _dot_encode(bits: list[int]) -> str:
    """WaveDrom ``0``/``1`` with ``.`` hold (e.g. ``0.1.``)."""
    if not bits:
        return "0"
    prev = bits[0]
    out = str(prev)
    for b in bits[1:]:
        if b == prev:
            out += "."
        else:
            out += str(b)
            prev = b
    return out


def values_to_wave(bits: list[int]) -> str:
    """Encode 0/1 bits for WaveJSON export (WaveDrom editor semantics).

    Each wave character is one time step; ``.`` holds the previous level.
    Do not use ``{level}{count}`` (e.g. ``1200``): ``2``–``9`` are bus/data symbols.
    """
    if not bits:
        return "0"
    runs = _bits_runs(bits)
    if len(runs) == 1:
        level, count = runs[0]
        ch = str(level)
        if count == 1:
            return ch
        if count == 2:
            return ch + ch
        # Flat run: bookend level, dots between (e.g. 200 highs -> "1" + "."*198 + "1").
        return ch + "." * (count - 2) + ch
    return _dot_encode(bits)


def expand_binary_wave(wave: str, length: int) -> list[int]:
    """Expand exported 0/1/. wave to per-step bits (WaveDrom hold semantics)."""
    if length <= 0:
        return []
    out: list[int] = []
    prev = 0
    i = 0
    while len(out) < length and i < len(wave):
        ch = wave[i]
        if ch == "0":
            prev = 0
            out.append(0)
            i += 1
        elif ch == "1":
            prev = 1
            out.append(1)
            i += 1
        elif ch == ".":
            out.append(prev)
            i += 1
        else:
            return expand_wave_pattern(wave, length)
    while len(out) < length:
        out.append(prev)
    return out[:length]
