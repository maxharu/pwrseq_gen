"""
Power Sequence 配置驗證
- 循環依賴檢查
- 名稱唯一性
- 依賴存在性
"""
import re

from core.cond_ir import AnyGroup, Group, Not, TakeRef, resolve_condition
from core.config_models import PowerSeqConfig, eval_width, pulse_verilog_name, rail_index
from core.naming import internal_sig, safe_name
from core.take_expr import ALL, SAME, SPECIFIC, take_from_dict
from core.vector_lower import branch_source, elem_label, rail_pin_macro, take_out_of_range, unflatten

_PARAM_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def check_duplicate_names(config: PowerSeqConfig) -> list[str]:
    """檢查 Rail 名稱是否重複"""
    names = [r.name for r in config.rails]
    seen = set()
    duplicates = []
    for n in names:
        if n in seen:
            duplicates.append(n)
        seen.add(n)
    return duplicates


def check_identifier_collisions(config: PowerSeqConfig) -> list[tuple[str, str, str]]:
    """展開後兩個不同節點名若 collapse 到同一個 Verilog/C 識別子，回傳 (name, other, ident)。

    vector 的 bit 名 base[i] 經 safe_name 變成 base_i，可能與字面節點 base_i 撞號——
    純名稱唯一性（check_duplicate_names）看不出來，但產生出來的程式會變成兩個同名訊號。
    """
    seen: dict[str, str] = {}
    collisions: list[tuple[str, str, str]] = []
    for r in config.rails:
        ident = safe_name(r.name)
        first = seen.get(ident)
        if first is None:
            seen[ident] = r.name
        elif first != r.name:  # 同名重複由 check_duplicate_names 負責
            collisions.append((r.name, first, ident))
    return collisions


# C 的 `_pwrseq_xxx` struct 固定成員（見 c_generator）；與同名的 output／internal 成員會撞。
_C_FIXED_MEMBERS = ("time", "time_isr")


def check_generated_identifier_collisions(config: PowerSeqConfig) -> list[str]:
    """後端實際會產生的識別子撞名，回傳可直接顯示的錯誤訊息。

    check_identifier_collisions 只比節點名經 safe_name 的結果，看不到後端衍生的名稱，
    也看不到 internal_sig 轉小寫後的撞名。這裡列出每個節點「實際會產生」的識別子：
    - output／internal：wire／C 成員 `internal_sig(名)`；
    - 有 cell 的 output：`<名>_hi`／`_lo`／`_force` 條件線；
    - 有 Debounce 的 input：`<名>_deb`；
    - input／output 的埠 `i<名>`／`o<名>`（Verilog 區分大小寫，不轉小寫）；
    - 固定名稱：`iRst`、`iClk_Core`、pulse 埠，以及 C 的 `time`／`time_isr` 成員。
    向量只在 head（bit 0）以 base 名計算一次。經 safe_name 後同名的組合由
    check_identifier_collisions 負責，這裡不重複回報。
    """
    owners: dict[str, list[tuple[str | None, str]]] = {}

    def add(ident: str, name: str | None, desc: str) -> None:
        owners.setdefault(ident, []).append((name, desc))

    add("iRst", None, "fixed port")
    add("iClk_Core", None, "fixed port")
    for pulse in getattr(config, "pulses", None) or []:
        port = pulse_verilog_name(pulse)
        if port.isidentifier():
            add(port, None, "fixed pulse port")
    for member in _C_FIXED_MEMBERS:
        add(member, None, "fixed C struct member")

    for r in config.rails:
        if r.group_base is not None and r.bit_index != 0:
            continue
        name = r.group_base if r.group_base is not None else r.name
        sig = internal_sig(name)
        if r.seq_type == "input":
            add("i" + safe_name(name), name, "input port")
            if getattr(r, "deb_enable", False):
                add(f"{sig}_deb", name, "debounce wire _deb of an input")
            continue
        if r.seq_type == "output":
            add("o" + safe_name(name), name, "output port")
        add(sig, name, "signal")
        if r.has_pseqcell:
            for kind in ("hi", "lo", "force"):
                add(f"{sig}_{kind}", name, f"condition signal _{kind} of an output with a power cell")

    errors: list[str] = []
    for ident, group in owners.items():
        for i, (name, desc) in enumerate(group):
            if name is None:
                continue
            for other, other_desc in group[:i]:
                if other is not None and safe_name(other) == safe_name(name):
                    continue  # 由 check_identifier_collisions／check_duplicate_names 負責
                peer = f"'{other}' ({other_desc})" if other is not None else f"the {other_desc}"
                errors.append(f"'{name}' ({desc}) and {peer} both generate identifier '{ident}'")

    # C 腳位巨集（o_NAME／i_NAME）：`EN` 與 `o_EN` 兩個 output 會指到同一支腳。
    pins: dict[str, str] = {}
    for r in config.rails:
        if r.seq_type not in ("output", "input"):
            continue
        macro = rail_pin_macro(r, config.parameters)
        first = pins.setdefault(macro, r.name)
        if internal_sig(first) != internal_sig(r.name):  # 同名與大小寫撞名已由其他檢查回報
            errors.append(f"'{r.name}' and '{first}' both generate C pin name '{macro}'")
    return errors


def check_invalid_width(config: PowerSeqConfig) -> list[tuple[str, str]]:
    """vector 群組的 width_expr 若非正整數，回傳 (base, width_expr)。

    A2 階段 width 一律是整數字串；非正整數（0/負/非數）會讓展開失敗或產生空群組。
    每個 group_base 只檢查一次。
    """
    bad: list[tuple[str, str]] = []
    checked: set[str] = set()
    for r in config.rails:
        if r.group_base is None or r.group_base in checked:
            continue
        checked.add(r.group_base)
        try:
            if eval_width(r.width_expr, config.parameters) <= 0:
                bad.append((r.group_base, r.width_expr))
        except (ValueError, TypeError):
            bad.append((r.group_base, r.width_expr))
    return bad


def check_parameters(config: PowerSeqConfig) -> list[str]:
    """parameter 名需為合法識別子且不重複、值需為正整數；回傳可點擊格式的錯誤訊息。"""
    errors: list[str] = []
    seen: set[str] = set()
    for p in getattr(config, "parameters", None) or []:
        name = p.name or ""
        if not _PARAM_NAME_RE.match(name):
            errors.append(f"'{name}' is not a valid parameter name (must be an identifier)")
        elif name in seen:
            errors.append(f"'{name}' is a duplicate parameter name")
        else:
            seen.add(name)
        if isinstance(p.value, bool) or not isinstance(p.value, int) or p.value <= 0:
            errors.append(
                f"'{name}' has invalid parameter value '{p.value}' (must be a positive integer)"
            )
    return errors


def check_dimensions(config: PowerSeqConfig) -> list[str]:
    """全域維度驗證：個數 0~2、名稱需存在於 parameters、不重複、該 parameter 最大值 ≥ 1。"""
    errors: list[str] = []
    dims = getattr(config, "dimensions", None) or []
    if len(dims) > 2:
        errors.append(f"Too many dimensions ({len(dims)}); at most 2 are allowed")
    param_values = {p.name: p.value for p in getattr(config, "parameters", None) or []}
    seen: set[str] = set()
    for name in dims:
        if name in seen:
            errors.append(f"'{name}' is a duplicate dimension")
            continue
        seen.add(name)
        if name not in param_values:
            errors.append(f"dimension '{name}' is not a defined parameter")
        else:
            value = param_values[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                errors.append(
                    f"dimension '{name}' has invalid max value '{value}' (must be an integer >= 1)"
                )
    return errors


_RANGE_KEYS = ("lo", "lower", "upper")


def check_take_bounds(config: PowerSeqConfig) -> list[str]:
    """All 歸約的範圍：下界 lower（缺省 0）與上界 upper（缺省 None＝不限上界）。

    須為整數、0 <= lower <= upper < 對應維度最大值（upper 缺省時只檢查 lower）。
    row 範圍（|oneDim[upper : lower]）只允許 1 維來源；col 範圍只允許 2 維來源的 All col 歸約。
    row 的 2D 範圍是跨步歸約（§3.5）、不支援。NUM_ROW/NUM_COL 是符號式，這裡以 parameter
    預設值（最大值）為畫布檢查；實際 N 更小時的越界由使用者負責。
    舊鍵 `lo` 直接報錯，不靜默當作 0（Q13 a）。
    """
    errors: list[str] = []
    rail_by_name = rail_index(config.rails)
    param_values = {p.name: p.value for p in getattr(config, "parameters", None) or []}

    def _check(axis: str, rail_name: str, dep: str, node: dict, dim: str | None) -> None:
        """單一軸的範圍檢查：axis 用於錯誤訊息（row/col），dim 為該軸對應 parameter 名。"""
        if "lo" in node:
            errors.append(f"'{rail_name}' uses the old {axis} key 'lo' for '{dep}'; rename it to 'lower'")
            return
        if node.get("kind") != "all":
            errors.append(f"'{rail_name}' sets a {axis} range on non-All take for '{dep}'")
            return
        if dim is None:
            errors.append(f"'{rail_name}' {axis} range on '{dep}' requires a "
                          f"{'1-dim' if axis == 'row' else '2-dim'} source")
            return
        lower = node.get("lower", 0)
        if isinstance(lower, bool) or not isinstance(lower, int) or lower < 0:
            errors.append(
                f"'{rail_name}' has invalid {axis} lower bound '{lower}' for '{dep}' "
                f"(must be an integer >= 0)"
            )
            return
        max_value = param_values.get(dim)
        if isinstance(max_value, int) and not lower < max_value:
            errors.append(
                f"'{rail_name}' {axis} lower bound {lower} on '{dep}' must be < {dim} (max {max_value})"
            )
            return
        upper = node.get("upper")
        if upper is None:
            return
        if isinstance(upper, bool) or not isinstance(upper, int) or upper < lower:
            errors.append(
                f"'{rail_name}' has invalid {axis} upper bound '{upper}' for '{dep}' "
                f"(must be an integer >= lower bound {lower})"
            )
            return
        if isinstance(max_value, int) and not upper < max_value:
            errors.append(
                f"'{rail_name}' {axis} upper bound {upper} on '{dep}' must be < {dim} (max {max_value})"
            )

    def _check_fixed(axis: str, rail_name: str, dep: str, node: dict, dim: str) -> None:
        """固定索引（純數字）必須落在對應維度內（0..max-1）；gv 相對式不在此檢查。"""
        if node.get("kind") != "specific":
            return
        raw = str(node.get("index", ""))
        if not raw.lstrip("-").isdigit():
            return
        idx = int(raw)
        max_value = param_values.get(dim)
        if idx < 0 or (isinstance(max_value, int) and idx >= max_value):
            errors.append(
                f"'{rail_name}' {axis} index {idx} on '{dep}' must be in 0..{dim}-1 (max {max_value})"
            )

    for rail in config.rails:
        for kind in ("hi", "lo", "force"):
            groups = getattr(rail, f"get_{kind}_groups")()
            get_take = getattr(rail, f"get_{kind}_take")
            for gi, group in enumerate(groups):
                for ii, dep in enumerate(group):
                    take = get_take(gi, ii) or {}
                    target = rail_by_name.get(dep)
                    dims = list(getattr(target, "dim_params", None) or []) if target else []
                    row = take.get("row") or {}
                    if any(key in row for key in _RANGE_KEYS):
                        # row 範圍只允許 1 維來源（dims[0]）；2D 來源視為無合法軸。
                        _check("row", rail.name, dep, row, dims[0] if len(dims) == 1 else None)
                    col = take.get("col") or {}
                    if any(key in col for key in _RANGE_KEYS):
                        # col 範圍只允許 2 維來源（dims[1]）。
                        _check("col", rail.name, dep, col, dims[1] if len(dims) >= 2 else None)
                    if dims:
                        _check_fixed("row", rail.name, dep, row, dims[0])
                    if len(dims) >= 2:
                        _check_fixed("col", rail.name, dep, col, dims[1])
                    if (
                        row.get("kind") == "all"
                        and col.get("kind") == "all"
                        and (col.get("lower", 0) or col.get("upper") is not None)
                    ):
                        # row=All 且 col=All 會輸出整條 bus 歸約，無法表達 col 範圍，直接報錯阻擋匯出。
                        errors.append(
                            f"'{rail.name}' sets a col range with an All row for '{dep}'; "
                            f"row=All with col=All is not supported (the col range would be ignored)"
                        )
    return errors


def _take_refs(tree):
    """條件樹中所有 TakeRef 葉（深度優先）。"""
    if isinstance(tree, TakeRef):
        yield tree
    elif isinstance(tree, Group):
        for item in tree.items:
            yield from _take_refs(item)
    elif isinstance(tree, AnyGroup):
        for group in tree.groups:
            yield from _take_refs(group)
    elif isinstance(tree, Not):
        yield from _take_refs(tree.operand)


def check_take_element_bounds(config: PowerSeqConfig) -> list[str]:
    """gv 相對式 take 的越界：逐元素（依 slice 分支）檢查被引用的單一索引是否落在維度內。

    只看實際管轄該元素的條件來源（slice 命中的分支，否則 else）。All 範圍恆在界內、不檢查；
    固定索引（純數字）由 check_take_bounds 負責。出界即報錯，阻擋所有後端匯出（validate 閘）。
    維度大小以 parameter 預設值（代表值）求值，與 check_take_bounds 相同的畫布假設。
    無法解析的條件（如缺 Take）略過，由其他檢查回報根因。
    """
    errors: list[str] = []
    rail_by_name = rail_index(config.rails)
    seen: set[tuple[str, str, str, str]] = set()
    for head in config.rails:
        if (head.group_base is None or head.bit_index != 0
                or head.seq_type not in ("output", "internal") or not head.dim_params):
            continue
        dims = list(head.dim_params)
        for bit in range(eval_width(head.width_expr, config.parameters)):
            gv_row, gv_col = unflatten(bit, dims, config.parameters)
            src = branch_source(head, gv_row, gv_col)
            for kind in ("hi", "lo", "force"):
                try:
                    tree = resolve_condition(src, kind, rail_by_name)
                except ValueError:
                    continue
                for ref in _take_refs(tree):
                    for detail in take_out_of_range(ref, config.parameters, gv_row, gv_col):
                        key = (head.group_base, kind, ref.base, detail)
                        if key in seen:  # 同一越界索引只報第一個元素，避免刷屏
                            continue
                        seen.add(key)
                        label = elem_label(head.group_base, bit, dims, config.parameters)
                        errors.append(
                            f"'{head.group_base}' element '{label}' {kind} condition reads "
                            f"'{ref.base}': {detail}"
                        )
    return errors


def check_slice_reachability(config: PowerSeqConfig) -> list[str]:
    """Slice 群組的述詞在代表值（parameter 預設=最大值）下是否可達 → 警告清單（不報錯）。

    §4.1(5)：絕對索引 k 在實例 N <= k 時不可達（符號上仍合法），只警告。軸最大值取自該 rail
    對應維度的 parameter value：row 軸取 dim_params[0]、col 軸取 dim_params[1]（§4.2）。刻意不
    併入 validate() 的錯誤，以免擋下匯出（符號 RTL 對任何 N 仍成立）。"""
    warnings: list[str] = []
    param_values = {p.name: p.value for p in getattr(config, "parameters", None) or []}
    for rail in config.rails:
        # output：cond.slices（rail.slices）；input：wave_slices（timing-only），規則一致。
        slices = list(getattr(rail, "slices", None) or [])
        slices += list(getattr(rail, "wave_slices", None) or [])
        if not slices:
            continue
        dims = list(getattr(rail, "dim_params", None) or [])
        name = rail.group_base or rail.name
        for sg in slices:
            axis_dim = 1 if getattr(sg, "axis", "row") == "col" else 0
            dim = dims[axis_dim] if axis_dim < len(dims) else None
            max_n = param_values.get(dim) if dim else None
            if not isinstance(max_n, int):
                continue
            axis_word = "col" if axis_dim == 1 else "row"
            for k in sg.rows:
                if k >= max_n:
                    warnings.append(
                        f"'{name}' slice {axis_word} {k} is unreachable at representative size "
                        f"{dim}={max_n}"
                    )
    return warnings


def check_internal_signals(config: PowerSeqConfig) -> list[str]:
    """組合訊號（internal 與 no-cell output）的 hi-only 限制：必須有 Hi 條件、不得帶
    Lo/Force 條件。

    向量的 Hi 由 head（bit 0）承載，其餘元素條件為空是正常的，故空-Hi 只查 head／純量；
    Lo/Force 非空才報（只有 head 可能帶，報 group_base）。slice 節點的 Hi 可全落在 slice
    群組（else 扁平為空），故有 slices 時視為已有 Hi。
    """
    errors: list[str] = []
    for rail in config.rails:
        is_internal = rail.seq_type == "internal"
        is_no_cell_output = rail.seq_type == "output" and not rail.cell_enable
        if not (is_internal or is_no_cell_output):
            continue
        label = "internal" if is_internal else "no-cell output"
        name = rail.group_base or rail.name
        is_head = rail.group_base is None or rail.bit_index == 0
        has_hi = bool(rail.get_hi_groups()) or bool(getattr(rail, "slices", None))
        if is_head and not has_hi:
            errors.append(f"{label} '{name}' has no Hi condition (needs a value)")
        if rail.get_lo_groups() or rail.get_force_groups():
            errors.append(f"{label} '{name}' must not have a Lo/Force condition")
    return errors


def check_missing_deps(config: PowerSeqConfig) -> list[tuple[str, str]]:
    """檢查 depends_on_hi / depends_on_lo 中的名稱是否存在（排除 __HIGH__/__LOW__ 常數）"""
    valid_names = set(rail_index(config.rails))
    const_deps = {"__HIGH__", "__LOW__"}
    missing = []
    for rail in config.rails:
        deps = (
            rail.get_depends_on_hi_flat()
            + rail.get_depends_on_lo_flat()
            + rail.get_depends_on_force_flat()
        )
        for dep in deps:
            if dep not in const_deps and dep not in valid_names:
                missing.append((rail.name, dep))
    return missing


def check_vector_base_refs(config: PowerSeqConfig) -> list[str]:
    """有維度的向量引用規則（第 4、6 步）：

    - 必須以 base 名引用（`VOUT`），元素名（`VOUT[k]`）為錯誤，指向遷移腳本；
    - base 名必須帶 Take（Take 決定引用哪一個元素）。"""
    errors: list[str] = []
    rail_by_name = rail_index(config.rails)
    for rail in config.rails:
        for cond_src, _sg in _cond_branches(rail):
            for kind in ("hi", "lo", "force"):
                get_groups = getattr(cond_src, f"get_{kind}_groups")
                get_take = getattr(cond_src, f"get_{kind}_take")
                for gi, group in enumerate(get_groups()):
                    for ii, dep in enumerate(group):
                        target = rail_by_name.get(dep)
                        if target is None or not target.dim_params:
                            continue
                        if target.name == dep:
                            errors.append(
                                f"'{rail.name}' references vector element '{dep}'; reference the vector "
                                f"'{target.group_base}' with a Take instead "
                                f"(migrate old projects with scripts/migrate_vector_refs.py)"
                            )
                        elif not get_take(gi, ii):
                            errors.append(
                                f"'{rail.name}' depends on vector '{dep}' without a Take "
                                f"(Take selects the element)"
                            )
    return errors


def _build_dependency_graph(config: PowerSeqConfig) -> dict[str, list[str]]:
    """以 (rail, 欄位) 為節點建單一有向圖（節點字串＝`name\\x00col`）。

    每條依賴依其 use 連到目標欄位：use=hi/lo/force 連到對應欄位；use=self 連到引用端欄位。
    輸入 / __HIGH__ / __LOW__ / 不存在的依賴視為葉節點（無出邊）。"""
    const_deps = {"__HIGH__", "__LOW__"}
    cols = ("hi", "lo", "force")
    rail_by_name = rail_index(config.rails)
    graph: dict[str, list[str]] = {}
    for r in config.rails:
        for col in cols:
            src = _dep_node(r.name, col)
            graph.setdefault(src, [])
            # else（扁平條件）＋每個 slice 分支都要進圖，否則 slice 分支內的自環／跨 base 環抓不到。
            for cond_src, sg in _cond_branches(r):
                get_groups = getattr(cond_src, f"get_{col}_groups")
                get_use = getattr(cond_src, f"get_{col}_use")
                get_take = getattr(cond_src, f"get_{col}_take")
                for gi, group in enumerate(get_groups()):
                    for ii, dep in enumerate(group):
                        if dep in const_deps:
                            continue
                        target = rail_by_name.get(dep)
                        if target is None or target.seq_type == "input":
                            continue  # input / 不存在：葉節點，無出邊
                        use = get_use(gi, ii, dep)
                        tcol = use if use in cols else col  # "self" → 引用端欄位
                        # 以解析後的 rail 名為節點（base 名 → head），與 src 節點同一命名空間。
                        tnode = _dep_node(target.name, tcol)
                        # 維度向量引用自己：take 解析後若不是「本分支管轄的同一個元素」，就是
                        # 前向引用（被 slice 覆蓋的絕對列、跨列 offset、他分支管轄）→ 不連這條自邊。
                        if (tnode == src and r.group_base
                                and target.group_base == r.group_base
                                and getattr(r, "dim_params", None)
                                and not _dim_self_ref_is_loop(r, get_take(gi, ii), sg)):
                            continue
                        graph[src].append(tnode)
    return graph


def _cond_branches(rail):
    """回傳 [(cond_source, slice_group), ...]：else（扁平條件，slice_group=None）＋每個 slice 分支。

    cond_source 需提供 get_<col>_groups/use/take（PowerRail 與 ConditionConfig 皆有）。"""
    branches = [(rail, None)]
    for sg in getattr(rail.cond, "slices", None) or []:
        branches.append((sg.cond, sg))
    return branches


def _slice_covered_axis(rail, axis: str) -> set[int]:
    """rail 在某軸（row/col）被 slice 明確覆蓋的索引集合（slice 條件存於 rail.cond.slices）。"""
    covered: set[int] = set()
    for sg in getattr(rail.cond, "slices", None) or []:
        if getattr(sg, "axis", "row") == axis:
            covered.update(int(x) for x in sg.rows)
    return covered


def _axis_self_possible(take, governed) -> bool:
    """該軸 take 能否把「本分支管轄的某個元素」映射回它自己（同座標）。

    governed：None＝該軸不設限（整軸）；set[int]＝僅這些索引；("not", set)＝除這些外整軸。
    同列（SAME／`gv_row`／`gv_col`）與 ALL 歸約一律可能；絕對常數 k 需 k 落在 governed；
    offset（`gv_row-1` 等）映到不同列 → 不可能。"""
    if take is None:
        return True
    if take.kind in (SAME, ALL):
        return True
    if take.kind == SPECIFIC:
        idx = (take.index or "").strip()
        if idx in ("gv_row", "gv_col"):
            return True
        try:
            k = int(idx)
        except (TypeError, ValueError):
            return False  # 含 genvar 的 offset 算式：不同元素
        if governed is None:
            return True
        if isinstance(governed, tuple):  # ("not", covered)
            return k not in governed[1]
        return k in governed
    return True


def _dim_self_ref_is_loop(rail, take: dict | None, slice_group=None) -> bool:
    """維度向量對自己 base 的引用，在「本分支」內是否構成同元素組合自環。

    slice_group=None 即 else 分支：各軸管轄 = 整軸扣掉被 slice 覆蓋的索引（("not", covered)）。
    slice_group 非 None：該 slice 軸管轄 = 它的 rows，另一軸不設限。兩軸都「可映回自己」才算自環。"""
    if not take:
        return True  # 無 take 幾何：保守當同元素，維持舊行為
    row = take_from_dict(take.get("row"))
    col = take_from_dict(take.get("col"))
    if slice_group is None:
        gov_row = ("not", _slice_covered_axis(rail, "row"))
        gov_col = ("not", _slice_covered_axis(rail, "col"))
    else:
        g = {int(x) for x in slice_group.rows}
        if getattr(slice_group, "axis", "row") == "col":
            gov_row, gov_col = None, g
        else:
            gov_row, gov_col = g, None
    return _axis_self_possible(row, gov_row) and _axis_self_possible(col, gov_col)


def _dep_node(name: str, col: str) -> str:
    return f"{name}\x00{col}"


def _split_dep_node(node: str) -> tuple[str, str]:
    name, col = node.split("\x00", 1)
    return name, col


def find_circular_dependencies(config: PowerSeqConfig) -> list[list[tuple[str, str]]]:
    """回傳所有相異的循環依賴，每個環是 [(rail 名, 欄位), ...]（依走訪序、去重）。

    用三色 DFS 找 back edge：有向圖有環 ⇔ 存在 back edge，故 `check_circular_dependency`
    以本函式是否非空判定，與舊版布林偵測等價（不會漏報）。去重以環內節點集合為 key。"""
    graph = _build_dependency_graph(config)
    color: dict[str, int] = {}  # 0=white 1=gray 2=black
    cycles: list[list[tuple[str, str]]] = []
    seen: set[frozenset] = set()

    def dfs(n: str, stack: list[str]) -> None:
        color[n] = 1
        stack.append(n)
        for nb in graph.get(n, []):
            if color.get(nb, 0) == 1:  # back edge → stack[index(nb):] 即環
                cyc = stack[stack.index(nb):]
                sig = frozenset(cyc)
                if sig not in seen:
                    seen.add(sig)
                    cycles.append([_split_dep_node(x) for x in cyc])
            elif color.get(nb, 0) == 0:
                dfs(nb, stack)
        stack.pop()
        color[n] = 2

    for start in graph:
        if color.get(start, 0) == 0:
            dfs(start, [])
    return cycles


_FIELD_LABEL = {"hi": "Hi", "lo": "Lo", "force": "Force"}


def _format_cycle_error(cycle: list[tuple[str, str]]) -> str:
    """把一個環格式化成可點擊錯誤訊息（第一個 'name' 供 ValidationPanel 跳轉）。

    長度 1（節點自咬）→ 白話說「引用了自己」；否則印完整環路徑 A(Hi) → B(Lo) → A(Hi)。"""
    if len(cycle) == 1:
        name, col = cycle[0]
        return f"'{name}' 的 {_FIELD_LABEL.get(col, col)} 條件直接或間接引用了自己（組合迴圈）"
    chain = cycle + [cycle[0]]  # 收尾回起點，視覺上成環
    path = " \u2192 ".join(f"'{n}'({_FIELD_LABEL.get(c, c)})" for n, c in chain)
    return f"Circular dependency: {path}"


def check_circular_dependency(config: PowerSeqConfig) -> bool:
    """
    檢查是否有循環依賴，有則回傳 True（排除 __HIGH__/__LOW__）。

    以 (rail, 欄位) 為節點建單一有向圖（見 `_build_dependency_graph`）；Hi 與 Lo 等不同狀態
    欄位天然分屬不同節點：
    - SIG_3.hi 依賴 SIG_2、SIG_2.lo 依賴 SIG_3 → 不成環（欄位不同）。
    - EN.hi 引用自己的 EN.lo → 邊 (EN,hi)->(EN,lo)，只要 EN.lo 不回指 EN.hi 就不成環。
    僅同欄位自我引用（EN.hi -> EN.hi）等真正組合迴圈才會被判定為循環。
    """
    return bool(find_circular_dependencies(config))


def validate(config: PowerSeqConfig) -> tuple[bool, list[str]]:
    """
    完整驗證，回傳 (是否通過, 錯誤訊息列表)
    """
    errors = []

    # Parameters (name legal/unique, value positive int)
    errors.extend(check_parameters(config))

    # Global dimensions (count 0~2, exist in parameters, unique, max >= 1)
    errors.extend(check_dimensions(config))

    # 1D All-reduction row lower bound (0 <= lo < max NUM_ROW)
    errors.extend(check_take_bounds(config))

    # gv 相對式 take 的逐元素越界（slice 分支管轄的元素才算）
    errors.extend(check_take_element_bounds(config))

    # internal hi-only（必須有 Hi、不得有 Lo/Force）
    errors.extend(check_internal_signals(config))

    # Duplicate names
    dup = check_duplicate_names(config)
    if dup:
        errors.append(f"Duplicate rail names: {', '.join(dup)}")

    # Identifier collisions after expansion (vector FOO[2] vs literal FOO_2)
    for name, other, ident in check_identifier_collisions(config):
        errors.append(
            f"'{name}' and '{other}' map to the same identifier '{ident}'"
        )
    # Identifiers the backends derive (_hi/_lo/_force/_deb, ports, fixed names; lower-cased)
    errors.extend(check_generated_identifier_collisions(config))

    # Vector width must be a positive integer
    for base, wexpr in check_invalid_width(config):
        errors.append(
            f"'{base}' has invalid width '{wexpr}' (must be a positive integer)"
        )

    # Missing dependencies
    missing = check_missing_deps(config)
    if missing:
        for rail, dep in missing:
            errors.append(f"'{rail}' depends on non-existent rail: '{dep}'")

    # 向量以 base 名引用必須帶 Take
    errors.extend(check_vector_base_refs(config))

    # Circular dependency：帶出成環的節點＋欄位，第一個 'name' 供 GUI 點擊跳轉。
    for cycle in find_circular_dependencies(config):
        errors.append(_format_cycle_error(cycle))

    # Empty name
    for r in config.rails:
        if not r.name or not r.name.strip():
            errors.append("Rail with empty name exists")
            break

    # col 軸切片只對 2D 訊號有意義（§4.2：1D 沒有 col 軸）；標 col 卻非 2D → 結構性錯誤。
    for r in config.rails:
        dims = list(getattr(r, "dim_params", None) or [])
        if len(dims) >= 2:
            continue
        all_slices = list(getattr(r, "slices", None) or [])
        all_slices += list(getattr(r, "wave_slices", None) or [])
        if any(getattr(sg, "axis", "row") == "col" for sg in all_slices):
            name = r.group_base or r.name
            errors.append(f"'{name}' has a col-axis slice but is not 2-dimensional")

    return len(errors) == 0, errors
