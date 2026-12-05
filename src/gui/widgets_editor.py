import copy
from typing import Callable, Optional

import customtkinter as ctk

from core.cond_edit import CondEditModel
from core.config_edit import resize_list, set_group_metadata, width_expr_from_dims
from core.config_models import (
    DEFAULT_PULSE,
    ConditionConfig,
    PowerRail,
    apply_input_wave_dict,
    eval_width,
    rail_input_wave_spec,
)
from core.config_models import _bit_name as _bit_name
from core.take_rules import default_form, form_to_take
from gui.theme import *
from gui.widgets_condition import (
    VEC_MODE_ALL,
    VEC_MODE_ANY,
    VEC_MODE_SAME,
    CondSectionFrame,
)
from gui.widgets_input_wave import InputWaveCondFrame
from gui.widgets_slice_editor import SliceEditorMixin
from gui.widgets_vector_helpers import _node_base_of, _VecDepHelper

DECL_TAB = "宣告"
COND_TAB = "條件"






class RailEditorFrame(SliceEditorMixin, ctk.CTkFrame):
    """節點編輯器（方案甲）：頂端 [宣告|條件] 分頁。

    一張卡片 = 一個節點（vector 亦同）。宣告分頁管 IO 身分＋共用實體參數（含 Vector 勾選＋
    寬度整數欄位）；條件分頁 per-bit（vector 以 Bit 選擇器切換，各 bit 條件獨立）。
    `_bit_rails` 是每 bit 條件的真實來源；同一時間只掛一個 bit 的條件編輯器，切 bit／切 Type
    時先收集回 `_bit_rails` 再重建，避免 N 份 widget。Apply 時 get_rails() 攤成 N 個 PowerRail。
    """

    def __init__(self, master, rails,
                 get_all_rails: Callable[[], list[PowerRail]],
                 get_pulses: Callable[[], list[str]],
                 on_apply: Optional[Callable[[], None]] = None,
                 get_parameters: Optional[Callable[[], list]] = None,
                 get_dimensions: Optional[Callable[[], list]] = None,
                 **kwargs):
        super().__init__(master, fg_color="transparent", **kwargs)
        self.get_all_rails = get_all_rails
        self.get_pulses = get_pulses
        self.get_parameters = get_parameters
        self.get_dimensions = get_dimensions
        self.on_apply = on_apply
        rails = list(rails) or [PowerRail(name="N0", seq_type="output")]
        self._base_init, self._is_vector_init = _node_base_of(rails)
        # 初始維度：由 head.dim_params 推（1D/2D）；legacy 向量（無 dim_params）骨架預設 1 維，
        # 寬度沿用載入時的 width_expr（無全域維度時仍能保留既有 bus 寬度）。
        init_dims = list(getattr(rails[0], "dim_params", None) or [])[:2]
        self._dim_params_init = init_dims
        self._dim_count_init = len(init_dims) if init_dims else (1 if self._is_vector_init else 0)
        self._width_expr_init = str(getattr(rails[0], "width_expr", "1") or "1")
        # 每 bit 一份獨立副本（條件來源）；編輯不動到 config，直到 Apply。
        self._bit_rails: list[PowerRail] = [copy.deepcopy(r) for r in rails]
        self._active_bit = 0
        self._cond_editor: Optional[dict] = None  # {"kind": "output"|"input", ...}
        # Slice（§4，row/col 軸）：維度 output 向量的條件頁用群組選擇器取代 per-bit。
        # _row_group[r] = 群組 id（0=else）；_slice_rails[gid] 持該組條件；扁平=else。
        # _slice_axis：目前切片軸 row/col；一次單軸（§4.2），col 僅 2D 可選。
        self._slice_active = False
        self._slice_axis = "row"
        self._row_group: list[int] = []
        self._slice_rails: dict[int, PowerRail] = {}
        self._active_group = 0
        self._next_gid = 1
        self._row_menus: list = []
        self._vec_dep = _VecDepHelper(
            self._dep_vector_width, self._owner_is_vector, self._expand_dep,
            self._owner_ndim, self._dep_ndim)
        self._build_ui()

    # ---- helpers ----
    def _dep_options(self) -> list[str]:
        """相依下拉選項：vector 收合成每個 base 一筆（不逐 bit 展開），scalar 用節點名，末端 High/Low。"""
        seen: set[str] = set()
        out: list[str] = []
        for r in self.get_all_rails():
            key = r.group_base if r.group_base is not None else r.name
            if key not in seen:
                seen.add(key)
                out.append(key)
        return out + ["High", "Low"]

    def _dep_vector_width(self, sel: str) -> int | None:
        """sel 是 vector base 時回傳 bit 數，否則 None（scalar / High / Low）。"""
        n = sum(1 for r in self.get_all_rails() if r.group_base == sel)
        return n or None

    def _owner_is_vector(self) -> bool:
        return self.is_vector()

    def _dep_dim_params(self, sel: str) -> list[str]:
        """sel 對應的相依節點維度名清單（新維度模型向量才有；legacy 向量為空）。"""
        for r in self.get_all_rails():
            if r.group_base == sel:
                return list(getattr(r, "dim_params", None) or [])
        return []

    def _owner_ndim(self) -> int:
        """owner（本節點）維度數（0/1/2）。"""
        return len(self._selected_dim_params())

    def _dep_ndim(self, name: str) -> int:
        """相依 name（可為 base 或 base[i]）的維度數；非維度向量回 0。"""
        for r in self.get_all_rails():
            if r.name == name or r.group_base == name:
                return len(getattr(r, "dim_params", None) or [])
        return 0

    def _dim_vector_dep(self, sel: str) -> bool:
        """owner 與 dep 皆為維度向量（§6 取法的作用對象）。"""
        return bool(self._selected_dim_params()) and bool(self._dep_dim_params(sel))

    def _default_take_for(self, sel: str) -> dict | None:
        """維度向量相依的預設 take（由 take_rules 單一來源決定）。"""
        out_ndim = len(self._selected_dim_params())
        dep_ndim = len(self._dep_dim_params(sel))
        form, n, m = default_form(out_ndim, dep_ndim)
        return form_to_take(form, n, m)

    def _expand_dep(
        self, sel: str, mode: str, bit: int
    ) -> tuple[list[str], str | None, dict | None]:
        """把 (base, 模式, bit) 展開成具體相依名、需設定的 group op、以及 take（方案甲 GUI 糖衣）。

        scalar / High / Low 原樣回傳；維度向量（owner+dep 皆有 dim_params）只掛一個 base[0]
        把手、套 take_rules 預設 take（幾何之後在相依列上編輯）。其餘向量仍逐 bit 展開：
          同索引→目前 active bit；全部/任一→全 bit + and/or；指定→base[k]。"""
        if sel in ("High", "Low"):
            return ([sel], None, None)
        n = self._dep_vector_width(sel)
        if n is None:
            return ([sel], None, None)
        if self._dim_vector_dep(sel):
            return ([_bit_name(sel, 0)], None, self._default_take_for(sel))
        if mode == VEC_MODE_SAME:
            return ([_bit_name(sel, min(self._active_bit, n - 1))], None, None)
        if mode == VEC_MODE_ALL:
            return ([_bit_name(sel, i) for i in range(n)], "and", None)
        if mode == VEC_MODE_ANY:
            return ([_bit_name(sel, i) for i in range(n)], "or", None)
        # VEC_MODE_PICK（或未知模式）→ 指定 bit
        return ([_bit_name(sel, max(0, min(bit, n - 1)))], None, None)

    def refresh_dep_options(self) -> None:
        """刷新作用中 bit 的 Conditions / Input Timing 的 signal 下拉名單。"""
        ed = self._cond_editor
        if ed is None:
            return
        if ed["kind"] == "output":
            for sec in ed["sections"].values():
                sec.refresh_dep_options()
        else:
            ed["wave"].refresh_dep_options()

    def _is_pseqcell_for(self, name: str) -> bool:
        if name in (DEP_HIGH, DEP_LOW):
            return False
        target = next((r for r in self.get_all_rails() if r.name == name), None)
        return target is not None and target.has_pseqcell

    def _pulse_values(self, *current: str) -> list[str]:
        vals = list(self.get_pulses()) + ["High"]
        for v in current:
            if v and v not in vals:
                vals.append(v)
        return vals

    def _make_section(self, parent, title: str) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        wrap = ctk.CTkFrame(parent, fg_color=("gray95", "gray19"), corner_radius=6)
        wrap.pack(fill="x", pady=(0, S_SM))
        header = ctk.CTkFrame(wrap, fg_color="transparent")
        header.pack(fill="x", padx=S_SM, pady=(S_SM, 0))
        ctk.CTkLabel(header, text=title, font=FONT_SECTION).pack(side="left")
        body = ctk.CTkFrame(wrap, fg_color="transparent")
        body.pack(fill="x")
        return wrap, body

    # ---- node identity ----
    def base_name(self) -> str:
        return self.entry_name.get().strip() or self._base_init

    def is_vector(self) -> bool:
        return self._dim_count() >= 1

    def seq_type(self) -> str:
        return self.var_type.get()

    def _parameters(self) -> list:
        return self.get_parameters() if self.get_parameters else []

    def _global_dims(self) -> list[str]:
        """目前已宣告的全域維度 parameter 名（維度1=row、維度2=col）。"""
        return list(self.get_dimensions()) if self.get_dimensions else []

    def _dim_count(self) -> int:
        return _safe_int(self.var_dim_count.get(), 0)

    def _selected_dim_params(self) -> list[str]:
        """依維度個數讀各 Bits 下拉，回有效（存在於全域維度）的維度名清單。"""
        dims = self._global_dims()
        out: list[str] = []
        for i in range(self._dim_count()):
            if i < len(self._dim_menus):
                val = self._dim_menus[i].get()
                if val in dims:
                    out.append(val)
        return out

    def _width_expr(self) -> str:
        """由所選維度推寬度公式（0→"1"、1→P1、2→P1*P2）。

        維度個數 ≥ 1 但尚無有效維度（legacy 向量，或全域維度未宣告）時，沿用載入時的 width_expr，
        避免把既有 bus 寬度塌成 1。"""
        dims = self._selected_dim_params()
        if dims:
            return width_expr_from_dims(dims)
        return self._width_expr_init if self.is_vector() else "1"

    def _parse_width(self) -> int:
        """由維度寬度公式求位元數 N（以具體 parameter 值代入 eval_width）。"""
        try:
            return max(1, eval_width(self._width_expr(), self._parameters()))
        except (ValueError, TypeError):
            return max(1, len(self._bit_rails) or 1)

    # ---- UI build ----
    def _build_ui(self):
        head = self._bit_rails[0]

        mode_row = ctk.CTkFrame(self, fg_color="transparent")
        mode_row.pack(fill="x", pady=(0, S_SM))
        self._mode_seg = ctk.CTkSegmentedButton(
            mode_row, values=[DECL_TAB, COND_TAB], command=self._on_mode_seg)
        self._mode_seg.set(DECL_TAB)
        self._mode_seg.pack(side="left")

        self._decl_pane = ctk.CTkFrame(self, fg_color="transparent")
        self._cond_pane = ctk.CTkFrame(self, fg_color="transparent")

        self._build_decl_pane(head)
        self._build_cond_pane()

        self.apply_row = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkButton(
            self.apply_row, text="Apply", width=88, command=self._on_apply_clicked,
        ).pack(side="right")

        self._on_type_toggle(initial=True)
        self._show_mode(DECL_TAB)

    def _build_decl_pane(self, head: PowerRail):
        parent = self._decl_pane
        # --- General ---
        _, gen_body = self._make_section(parent, "General")
        grid = ctk.CTkFrame(gen_body, fg_color="transparent")
        grid.pack(fill="x", padx=S_SM, pady=S_SM)
        for c in range(4):
            grid.grid_columnconfigure(c, weight=1 if c in (1, 3) else 0)

        ctk.CTkLabel(grid, text="Name:", font=FONT_BODY).grid(
            row=0, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_name = ctk.CTkEntry(grid, width=160)
        self.entry_name.insert(0, self._base_init)
        self.entry_name.grid(row=0, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid, text="Type:", font=FONT_BODY).grid(
            row=0, column=2, sticky="w", padx=(0, S_SM), pady=2)
        type_row = ctk.CTkFrame(grid, fg_color="transparent")
        type_row.grid(row=0, column=3, sticky="w", pady=2)
        self.var_type = ctk.StringVar(value=head.seq_type)
        self._type_seg = ctk.CTkSegmentedButton(
            type_row,
            values=[
                SEQ_TYPE_LABELS["output"],
                SEQ_TYPE_LABELS["input"],
                SEQ_TYPE_LABELS["internal"],
            ],
            command=self._on_type_seg_selected,
        )
        self._type_seg.set(SEQ_TYPE_LABELS.get(head.seq_type, "Output"))
        self._type_seg.pack(side="left")

        # 維度個數 [0/1/2] + Bits 維度 parameter 下拉（取代舊 Vector 勾選＋自由公式 Width）
        self.var_dim_count = ctk.StringVar(value=str(self._dim_count_init))
        dim_row = ctk.CTkFrame(grid, fg_color="transparent")
        dim_row.grid(row=1, column=0, columnspan=2, sticky="w", padx=(0, S_SM), pady=2)
        ctk.CTkLabel(dim_row, text="維度", font=FONT_BODY).pack(side="left", padx=(0, S_XS))
        ctk.CTkOptionMenu(
            dim_row, values=["0", "1", "2"], variable=self.var_dim_count, width=56,
            command=self._on_dim_count_changed).pack(side="left")
        ctk.CTkLabel(grid, text="Bits:", font=FONT_BODY).grid(
            row=1, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.dim_bits_row = ctk.CTkFrame(grid, fg_color="transparent")
        self.dim_bits_row.grid(row=1, column=3, sticky="w", pady=2)
        self._dim_menus: list[ctk.CTkOptionMenu] = []
        self._render_dim_bits()

        # --- Timing (output only) ---
        self.pseq_timing_wrap, timing_body = self._make_section(parent, "Timing")
        self.var_cell_enable = ctk.BooleanVar(value=getattr(head, "cell_enable", True))
        cell_enable_row = ctk.CTkFrame(timing_body, fg_color="transparent")
        cell_enable_row.pack(fill="x", padx=S_SM, pady=(S_SM, 0))
        ctk.CTkCheckBox(cell_enable_row, text="Enable Cell",
                        variable=self.var_cell_enable, width=120,
                        command=self._on_cell_toggle).pack(side="left")
        self.pseq_cell_params = ctk.CTkFrame(timing_body, fg_color="transparent")
        self.pseq_cell_params.pack(fill="x")
        grid_t = ctk.CTkFrame(self.pseq_cell_params, fg_color="transparent")
        grid_t.pack(fill="x", padx=S_SM, pady=S_SM)
        for c in range(4):
            grid_t.grid_columnconfigure(c, weight=1 if c in (1, 3) else 0)

        ctk.CTkLabel(grid_t, text="CYCLE_HI:", font=FONT_BODY).grid(
            row=0, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_hi = ctk.CTkEntry(grid_t, width=100)
        self.entry_hi.insert(0, str(head.cycle_hi))
        self.entry_hi.grid(row=0, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_t, text="CYCLE_LO:", font=FONT_BODY).grid(
            row=0, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_lo = ctk.CTkEntry(grid_t, width=100)
        self.entry_lo.insert(0, str(head.cycle_lo))
        self.entry_lo.grid(row=0, column=3, sticky="w", pady=2)

        ctk.CTkLabel(grid_t, text="CYCLE_FORCE:", font=FONT_BODY).grid(
            row=1, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_cycle_force = ctk.CTkEntry(grid_t, width=100)
        self.entry_cycle_force.insert(0, str(getattr(head, "cycle_force", 2)))
        self.entry_cycle_force.grid(row=1, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_t, text="INIT:", font=FONT_BODY).grid(
            row=2, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.var_pseq_init = ctk.StringVar(value="1" if getattr(head, "init", 0) == 1 else "0")
        cmb_pseq_init = ctk.CTkComboBox(grid_t, values=["0", "1"], variable=self.var_pseq_init, width=100)
        cmb_pseq_init.grid(row=2, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_t, text="FORCE:", font=FONT_BODY).grid(
            row=2, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.var_force_val = ctk.StringVar(
            value="1" if getattr(head, "force_val", 0) == 1 else "0")
        cmb_force_val = ctk.CTkComboBox(grid_t, values=["0", "1"], variable=self.var_force_val, width=100)
        cmb_force_val.grid(row=2, column=3, sticky="w", pady=2)

        pulses = self._pulse_values(
            getattr(head, "pulse_hi", DEFAULT_PULSE),
            getattr(head, "pulse_lo", DEFAULT_PULSE),
            getattr(head, "pulse_force", DEFAULT_PULSE),
        )
        ctk.CTkLabel(grid_t, text="Timing Hi:", font=FONT_BODY).grid(
            row=3, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.var_pulse_hi = ctk.StringVar(value=getattr(head, "pulse_hi", DEFAULT_PULSE) or DEFAULT_PULSE)
        cmb_pulse_hi = ctk.CTkComboBox(grid_t, values=pulses, variable=self.var_pulse_hi, width=130)
        cmb_pulse_hi.grid(row=3, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_t, text="Timing Lo:", font=FONT_BODY).grid(
            row=3, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.var_pulse_lo = ctk.StringVar(value=getattr(head, "pulse_lo", DEFAULT_PULSE) or DEFAULT_PULSE)
        cmb_pulse_lo = ctk.CTkComboBox(grid_t, values=pulses, variable=self.var_pulse_lo, width=130)
        cmb_pulse_lo.grid(row=3, column=3, sticky="w", pady=2)

        ctk.CTkLabel(grid_t, text="Timing Force:", font=FONT_BODY).grid(
            row=4, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.var_pulse_force = ctk.StringVar(value=getattr(head, "pulse_force", DEFAULT_PULSE) or DEFAULT_PULSE)
        cmb_pulse_force = ctk.CTkComboBox(grid_t, values=pulses, variable=self.var_pulse_force, width=130)
        cmb_pulse_force.grid(row=4, column=1, sticky="w", padx=(0, S_LG), pady=2)

        # --- Debounce (input only) ---
        self.deb_wrap, deb_body = self._make_section(parent, "Debounce")
        self.var_deb_enable = ctk.BooleanVar(value=getattr(head, "deb_enable", True))
        enable_row = ctk.CTkFrame(deb_body, fg_color="transparent")
        enable_row.pack(fill="x", padx=S_SM, pady=S_SM)
        ctk.CTkCheckBox(enable_row, text="Enable Debounce",
                        variable=self.var_deb_enable, width=140,
                        command=self._on_deb_toggle).pack(side="left")

        self.deb_params = ctk.CTkFrame(deb_body, fg_color="transparent")
        grid_d = ctk.CTkFrame(self.deb_params, fg_color="transparent")
        grid_d.pack(fill="x", padx=S_SM, pady=S_SM)
        for c in range(4):
            grid_d.grid_columnconfigure(c, weight=1 if c in (1, 3) else 0)

        ctk.CTkLabel(grid_d, text="CYCLE_HI:", font=FONT_BODY).grid(
            row=0, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_deb_cycle_hi = ctk.CTkEntry(grid_d, width=100)
        self.entry_deb_cycle_hi.insert(0, str(getattr(head, "deb_cycle_hi", 2)))
        self.entry_deb_cycle_hi.grid(row=0, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_d, text="CYCLE_LO:", font=FONT_BODY).grid(
            row=0, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_deb_cycle_lo = ctk.CTkEntry(grid_d, width=100)
        self.entry_deb_cycle_lo.insert(0, str(getattr(head, "deb_cycle_lo", 2)))
        self.entry_deb_cycle_lo.grid(row=0, column=3, sticky="w", pady=2)

        ctk.CTkLabel(grid_d, text="CYCLE_SYNC:", font=FONT_BODY).grid(
            row=1, column=0, sticky="w", padx=(0, S_SM), pady=2)
        self.entry_deb_cycle_sync = ctk.CTkEntry(grid_d, width=100)
        self.entry_deb_cycle_sync.insert(0, str(getattr(head, "deb_cycle_sync", 2)))
        self.entry_deb_cycle_sync.grid(row=1, column=1, sticky="w", padx=(0, S_LG), pady=2)

        ctk.CTkLabel(grid_d, text="INIT:", font=FONT_BODY).grid(
            row=1, column=2, sticky="w", padx=(0, S_SM), pady=2)
        self.var_deb_init = ctk.StringVar(value="1" if getattr(head, "deb_init", 0) == 1 else "0")
        cmb_deb_init = ctk.CTkComboBox(grid_d, values=["0", "1"], variable=self.var_deb_init, width=100)
        cmb_deb_init.grid(row=1, column=3, sticky="w", pady=2)

        ctk.CTkLabel(grid_d, text="Timing Deb:", font=FONT_BODY).grid(
            row=2, column=0, sticky="w", padx=(0, S_SM), pady=2)
        deb_pulses = self._pulse_values(getattr(head, "deb_pulse", DEFAULT_PULSE))
        self.var_deb_pulse = ctk.StringVar(value=getattr(head, "deb_pulse", DEFAULT_PULSE) or DEFAULT_PULSE)
        cmb_deb_pulse = ctk.CTkComboBox(grid_d, values=deb_pulses, variable=self.var_deb_pulse, width=130)
        cmb_deb_pulse.grid(row=2, column=1, sticky="w", padx=(0, S_LG), pady=2)

        for entry in (
            self.entry_name,
            self.entry_hi, self.entry_lo, self.entry_cycle_force,
            self.entry_deb_cycle_hi, self.entry_deb_cycle_lo, self.entry_deb_cycle_sync,
        ):
            self._bind_disarm_node_delete_on_focus(entry)

    def _build_cond_pane(self):
        parent = self._cond_pane
        self._bit_row = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(self._bit_row, text="Bit:", font=FONT_BODY).pack(side="left", padx=(0, S_SM))
        # 每 bit 一個複選框（勾選=連動）；_active_bit=顯示/編輯的錨點。
        self._bit_box = ctk.CTkFrame(self._bit_row, fg_color="transparent")
        self._bit_box.pack(side="left")
        ctk.CTkLabel(self._bit_row, text="連動編輯：勾選的 bit 會一起套用（Shift 連選）",
                     font=FONT_HINT, text_color="gray").pack(side="left", padx=(S_MD, 0))
        self._bit_link_vars: list[ctk.BooleanVar] = []
        self._bit_checkboxes: list[ctk.CTkCheckBox] = []
        self._anchor_idx: Optional[int] = None
        self._suspend_broadcast = False
        # Slice 面板（維度 output 向量時取代 Bit 選擇器）：上 切片軸、左 分組、右 群組選擇器。
        self._slice_row = ctk.CTkFrame(parent, fg_color="transparent")
        _axfr = ctk.CTkFrame(self._slice_row, fg_color="transparent")
        _axfr.pack(anchor="w", padx=S_SM)
        ctk.CTkLabel(_axfr, text="切片軸:", font=FONT_BODY).pack(side="left", padx=(0, S_SM))
        self._axis_menu = ctk.CTkOptionMenu(_axfr, values=["row"], width=80,
                                            command=self._on_axis_pick)
        self._axis_menu.pack(side="left")
        _body = ctk.CTkFrame(self._slice_row, fg_color="transparent")
        _body.pack(fill="x")
        _left = ctk.CTkFrame(_body, fg_color="transparent")
        _left.pack(side="left", anchor="n")
        self._axis_group_label = ctk.CTkLabel(_left, text="Row 分組", font=FONT_BODY)
        self._axis_group_label.pack(anchor="w")
        self._row_assign_box = ctk.CTkFrame(_left, fg_color="transparent")
        self._row_assign_box.pack(anchor="w")
        _right = ctk.CTkFrame(_body, fg_color="transparent")
        _right.pack(side="left", anchor="n", padx=(S_MD, 0))
        ctk.CTkLabel(_right, text="群組", font=FONT_BODY).pack(side="left", padx=(0, S_SM))
        self._group_sel = ctk.CTkOptionMenu(_right, values=["else"], width=90,
                                            command=self._on_group_sel)
        self._group_sel.pack(side="left")
        self._cond_host = ctk.CTkFrame(parent, fg_color="transparent")
        self._cond_host.pack(fill="x")
        self._sync_bit_selector()

    def _rebuild_bit_checkboxes(self, n: int):
        """重建 bit 複選框；寬度不變時沿用目前勾選，寬度改變時重設為只勾錨點。"""
        prev = [v.get() for v in self._bit_link_vars]
        keep = len(prev) == n
        for w in self._bit_box.winfo_children():
            w.destroy()
        self._bit_link_vars = []
        self._bit_checkboxes = []
        grid_cols = self._input_bit_grid_columns(n)
        for i in range(n):
            checked = prev[i] if keep else (i == self._active_bit)
            var = ctk.BooleanVar(value=checked)
            cb = ctk.CTkCheckBox(self._bit_box, text=str(i), variable=var, width=44)
            if grid_cols is None:
                cb.pack(side="left", padx=(0, S_XS))
            else:
                cb.grid(
                    row=i // grid_cols,
                    column=i % grid_cols,
                    sticky="w",
                    padx=(0, S_XS),
                    pady=1,
                )
            handler = lambda e, idx=i: self._on_bit_checkbox_click(idx, e)
            cb._canvas.bind("<Button-1>", handler)
            cb._text_label.bind("<Button-1>", handler)
            self._bit_link_vars.append(var)
            self._bit_checkboxes.append(cb)

    def _input_bit_grid_columns(self, n: int) -> int | None:
        """2D input 的 bit 選擇器依 col 維度排列；其他訊號維持單列。"""
        if self.var_type.get() != "input":
            return None
        dims = self._selected_dim_params()
        if len(dims) < 2:
            return None
        for parameter in self._parameters():
            if getattr(parameter, "name", None) == dims[1]:
                return max(1, min(n, int(parameter.value)))
        return None

    def _on_bit_checkbox_click(self, idx: int, event):
        """Explorer 風格 anchor + Shift 區間（取代 CTkCheckBox 內建 toggle）。"""
        shift = bool(event.state & 0x0001)
        if shift and self._bit_link_vars:
            anchor = self._anchor_idx if self._anchor_idx is not None else 0
            new_state = not self._bit_link_vars[idx].get()
            lo, hi = sorted((anchor, idx))
            for i in range(lo, hi + 1):
                self._bit_link_vars[i].set(new_state)
        else:
            self._bit_link_vars[idx].set(not self._bit_link_vars[idx].get())
            self._anchor_idx = idx
        self._view_bit(idx)

    def _view_bit(self, idx: int):
        """切換檢視/編輯的錨點 bit（只收集+重建，不廣播）。"""
        self._collect_active_bit()
        self._destroy_cond_editor()
        self._build_bit_editor(idx)

    def _bind_disarm_node_delete_on_focus(self, widget):
        def _on_focus_in(_event):
            top = self.winfo_toplevel()
            disarm = getattr(top, "_disarm_node_list_delete", None)
            if disarm:
                disarm()
        widget.bind("<FocusIn>", _on_focus_in, add="+")

    # ---- per-bit condition editor ----
    def _destroy_cond_editor(self):
        for w in self._cond_host.winfo_children():
            w.destroy()
        self._cond_editor = None

    def _build_bit_editor(self, bit_index: int):
        """為第 bit_index 個 bit 建條件編輯器（host 須已清空）。"""
        self._active_bit = bit_index
        bit = self._bit_rails[bit_index]
        # 建構期間暫停廣播：避免 widget 初始化觸發的 on_change 誤覆蓋其他 bit。
        self._suspend_broadcast = True
        try:
            if self.var_type.get() == "input":
                frame = InputWaveCondFrame(
                    self._cond_host, rail_input_wave_spec(bit),
                    get_dep_options=self._dep_options,
                    is_pseqcell_for=self._is_pseqcell_for,
                    get_self_name=self.base_name,
                    vec_dep=self._vec_dep,
                    on_change=self._on_cond_live_change,
                )
                frame.pack(fill="x", padx=S_SM, pady=S_SM)
                self._cond_editor = {"kind": "input", "wave": frame}
            else:
                # internal 與 no-cell output 只有 Hi 條件；celled output 維持 Hi/Lo/Force。
                kinds = ("hi",) if self._is_hi_only() else ("hi", "lo", "force")
                self._cond_editor = self._mount_output_sections(
                    bit, self._on_cond_live_change, kinds=kinds)
        finally:
            self._suspend_broadcast = False

    def _mount_output_sections(
        self, rail: PowerRail, on_change, kinds: tuple[str, ...] = ("hi", "lo", "force")
    ) -> dict:
        """在 _cond_host 掛條件分頁（output: Hi/Lo/Force；internal: 只 Hi）。"""
        tabs = ctk.CTkTabview(self._cond_host, height=220)
        tabs.pack(fill="x", padx=S_SM, pady=S_SM)
        sections: dict[str, CondSectionFrame] = {}
        for kind in kinds:
            theme = COND_THEME[kind]
            tabs.add(theme["name"])
            sec = CondSectionFrame(
                tabs.tab(theme["name"]), kind,
                get_dep_options=self._dep_options,
                is_pseqcell_for=self._is_pseqcell_for,
                model=CondEditModel.from_rail(rail, kind),
                get_self_name=self.base_name,
                vec_dep=self._vec_dep,
                on_change=on_change,
            )
            sec.pack(fill="both", expand=True, padx=S_SM, pady=S_SM)
            sections[kind] = sec
        return {"kind": "output", "tabs": tabs, "sections": sections}

    # ---- 多 bit 即時共編 ----
    def _on_cond_live_change(self):
        """條件編輯事件：收回錨點 bit，再把條件鏡射到其他勾選 bit（自動同索引替換）。"""
        if self._suspend_broadcast:
            return
        self._collect_active_bit()
        self._broadcast_to_linked()

    def _linked_targets(self) -> list[int]:
        checked = {i for i, v in enumerate(self._bit_link_vars) if v.get()}
        checked.add(self._active_bit)  # 錨點恆為來源
        return sorted(i for i in checked if i != self._active_bit)

    def _broadcast_to_linked(self):
        if not (0 <= self._active_bit < len(self._bit_rails)):
            return
        src = self._bit_rails[self._active_bit]
        for j in self._linked_targets():
            self._copy_cond_reindexed(src, self._bit_rails[j], self._active_bit, j)

    def _reindex_name(self, name: str, src: int, dst: int) -> str:
        """V[src] → V[dst]（僅當 V 是 vector base 且索引==src）；其餘（scalar/常數/固定索引）原樣。"""
        p = name.rfind("[")
        if p < 0 or not name.endswith("]"):
            return name
        base, idx = name[:p], name[p + 1:-1]
        if idx.isdigit() and int(idx) == src and self._dep_vector_width(base) is not None:
            return _bit_name(base, dst)
        return name

    def _copy_cond_reindexed(self, src: PowerRail, dst: PowerRail, src_bit: int, dst_bit: int):
        """把 src 的條件鏡射到 dst：名稱欄位做同索引替換，位置性欄位原樣複製。"""
        def r(nm: str) -> str:
            return self._reindex_name(nm, src_bit, dst_bit)

        if src.seq_type == "input":
            for side in ("hi", "lo"):
                setattr(dst, f"{side}_mode", getattr(src, f"{side}_mode"))
                setattr(dst, f"{side}_wave", getattr(src, f"{side}_wave"))
                setattr(dst, f"{side}_groups",
                        [[r(n) for n in g] for g in getattr(src, f"{side}_groups")])
                setattr(dst, f"{side}_inv_groups",
                        copy.deepcopy(getattr(src, f"{side}_inv_groups")))
                setattr(dst, f"{side}_use_groups",
                        copy.deepcopy(getattr(src, f"{side}_use_groups")))
                setattr(dst, f"{side}_take_groups",
                        copy.deepcopy(getattr(src, f"{side}_take_groups")))
                setattr(dst, f"{side}_group_inv", list(getattr(src, f"{side}_group_inv")))
                setattr(dst, f"{side}_intra_op", list(getattr(src, f"{side}_intra_op")))
            return
        for kind in ("hi", "lo", "force"):
            setattr(dst, f"depends_on_{kind}",
                    [r(n) for n in getattr(src, f"depends_on_{kind}")])
            setattr(dst, f"depends_on_{kind}_groups",
                    [[r(n) for n in g] for g in getattr(src, f"depends_on_{kind}_groups")])
            setattr(dst, f"depends_on_{kind}_inv",
                    {r(k): v for k, v in getattr(src, f"depends_on_{kind}_inv").items()})
            setattr(dst, f"depends_on_{kind}_use",
                    {r(k): v for k, v in getattr(src, f"depends_on_{kind}_use").items()})
            setattr(dst, f"depends_on_{kind}_inv_groups",
                    copy.deepcopy(getattr(src, f"depends_on_{kind}_inv_groups")))
            setattr(dst, f"depends_on_{kind}_use_groups",
                    copy.deepcopy(getattr(src, f"depends_on_{kind}_use_groups")))
            setattr(dst, f"depends_on_{kind}_group_inv",
                    list(getattr(src, f"depends_on_{kind}_group_inv")))
            setattr(dst, f"depends_on_{kind}_intra_op",
                    list(getattr(src, f"depends_on_{kind}_intra_op")))
        dst.depends_on = list(dst.depends_on_hi)

    def _collect_active_bit(self):
        """把作用中 bit 的條件編輯器內容收回 `_bit_rails[active]`。"""
        ed = self._cond_editor
        if ed is None or not (0 <= self._active_bit < len(self._bit_rails)):
            return
        rail = self._bit_rails[self._active_bit]
        if ed["kind"] == "input":
            apply_input_wave_dict(rail, ed["wave"].to_spec().to_dict())
        else:
            self._apply_output_sections(rail, ed["sections"])

    @staticmethod
    def _apply_output_sections(rail: PowerRail, secs: dict) -> None:
        # internal 只掛 "hi" 一段；output 掛 hi/lo/force 三段。只收回實際存在的段，
        # 缺的段不動（internal 的 Lo/Force 由 _apply_physical 的 clear_lo_force 收尾）。
        for kind in ("hi", "lo", "force"):
            sec = secs.get(kind)
            if sec is None:
                continue
            setattr(rail, f"depends_on_{kind}", sec.get_flat_deps())
            setattr(rail, f"depends_on_{kind}_groups", sec.get_groups())
            setattr(rail, f"depends_on_{kind}_inv", sec.get_inv_flat())
            setattr(rail, f"depends_on_{kind}_use", sec.get_use_flat())
            setattr(rail, f"depends_on_{kind}_inv_groups", sec.get_inv_groups())
            setattr(rail, f"depends_on_{kind}_use_groups", sec.get_use_groups())
            setattr(rail, f"depends_on_{kind}_take_groups", sec.get_take_groups())
            setattr(rail, f"depends_on_{kind}_group_inv", sec.get_group_inv())
            setattr(rail, f"depends_on_{kind}_intra_op", sec.get_group_intra_op())
        if "hi" in secs:
            rail.depends_on = secs["hi"].get_flat_deps()

    # ---- slice（維度 output 向量，V1 row 軸）----



















    def _sync_bit_selector(self):
        """依 Vector 勾選＋寬度，調整 `_bit_rails` 長度與 Bit 選擇器，重建作用中 bit 編輯器。"""
        if self._is_dim_slice_node():
            self._sync_slice_selector()
            return
        self._slice_active = False
        self._slice_row.pack_forget()
        self._collect_active_bit()
        self._destroy_cond_editor()
        is_vec = self.is_vector()
        n = self._parse_width() if is_vec else 1
        base = self.base_name()
        seq_type = self.var_type.get()
        self._bit_rails = resize_list(
            self._bit_rails, n,
            lambda i: PowerRail(name=f"{base}[{i}]", seq_type=seq_type),
        )
        if self._active_bit >= n:
            self._active_bit = 0
        if is_vec:
            self._anchor_idx = self._active_bit
            self._rebuild_bit_checkboxes(n)
            self._bit_row.pack(fill="x", padx=S_SM, pady=(0, S_SM), before=self._cond_host)
        else:
            self._bit_row.pack_forget()
        self._build_bit_editor(self._active_bit)

    # ---- callbacks ----
    def _on_apply_clicked(self):
        if self.on_apply:
            self.on_apply()

    def _on_mode_seg(self, label: str):
        self._show_mode(label)

    def _show_mode(self, label: str):
        self._decl_pane.pack_forget()
        self._cond_pane.pack_forget()
        self.apply_row.pack_forget()
        if label == COND_TAB:
            self._cond_host.pack(fill="x")
            # 進條件分頁時依目前 Vector/width 重算 Bit 選擇器與每 bit 編輯器，
            # 否則 width 改後若未觸發 <FocusOut>/<Return>，Bit 選擇器會停在舊值。
            self._sync_bit_selector()
            self._cond_pane.pack(fill="x")
        else:
            self._decl_pane.pack(fill="x")
        self.apply_row.pack(fill="x", padx=S_SM, pady=(0, S_SM))

    def _on_bit_selected(self, value: str):
        # 相容舊呼叫端/測試：等同切換檢視 bit（不廣播）。
        self._view_bit(_safe_int(value, 0))

    def _render_dim_bits(self):
        """依維度個數重建 Bits 下拉（選項＝已宣告的全域維度）；無全域維度時顯示佔位。"""
        for w in self.dim_bits_row.winfo_children():
            w.destroy()
        self._dim_menus = []
        count = self._dim_count()
        dims = self._global_dims()
        for slot in range(count):
            values = dims or ["(宣告維度)"]
            cur = self._dim_params_init[slot] if slot < len(self._dim_params_init) else ""
            if cur not in dims:
                cur = dims[slot] if slot < len(dims) else (dims[0] if dims else values[0])
            if slot > 0:
                ctk.CTkLabel(self.dim_bits_row, text="×", font=FONT_BODY).pack(side="left", padx=2)
            menu = ctk.CTkOptionMenu(
                self.dim_bits_row, values=values, width=110,
                command=lambda _v: self._on_dim_pick())
            menu.set(cur)
            menu.pack(side="left")
            self._dim_menus.append(menu)

    def _on_dim_count_changed(self, _value: str):
        self._dim_params_init = self._selected_dim_params()
        self._render_dim_bits()
        self._sync_bit_selector()

    def _on_dim_pick(self):
        self._sync_bit_selector()

    def _on_vector_toggle(self):
        self._sync_bit_selector()

    def _on_type_seg_selected(self, label: str):
        rev = {v: k for k, v in SEQ_TYPE_LABELS.items()}
        new_type = rev.get(label, "output")
        if new_type != self.var_type.get():
            self.var_type.set(new_type)
        self._on_type_toggle()

    def _is_hi_only(self) -> bool:
        """條件只露 Hi：internal，或關閉 Enable Cell 的 no-cell output。"""
        t = self.var_type.get()
        if t == "internal":
            return True
        if t == "output":
            var = getattr(self, "var_cell_enable", None)
            return var is not None and not var.get()
        return False

    def _on_type_toggle(self, initial: bool = False):
        seq_type = self.var_type.get()
        if seq_type == "input":
            self.pseq_timing_wrap.pack_forget()
            self.deb_wrap.pack(fill="x", pady=(0, S_SM))
            self._on_deb_toggle(initial=initial)
        elif seq_type == "internal":
            # 組合 wire：無 Power Cell／debounce，只保留宣告 + Hi 條件。
            self.pseq_timing_wrap.pack_forget()
            self.deb_wrap.pack_forget()
        else:
            self.deb_wrap.pack_forget()
            self.pseq_timing_wrap.pack(fill="x", pady=(0, S_SM))
            self._on_cell_toggle(initial=initial)
        if not initial:
            # Type 改變 → 條件編輯器型態（Hi/Lo/Force ↔ Timing Hi/Lo）也要換
            self._slice_row.pack_forget()
            if self._is_dim_slice_node():
                self._sync_slice_selector()
            else:
                self._slice_active = False
                self._collect_active_bit()
                self._destroy_cond_editor()
                self._build_bit_editor(self._active_bit)

    def _on_deb_toggle(self, initial: bool = False):
        if self.var_deb_enable.get():
            self.deb_params.pack(fill="x")
        else:
            self.deb_params.pack_forget()

    def _on_cell_toggle(self, initial: bool = False):
        # 關閉 Enable Cell：隱藏 cell 參數；條件編輯器切成 Hi-only（node 仍是 output 埠）。
        if self.var_cell_enable.get():
            self.pseq_cell_params.pack(fill="x")
        else:
            self.pseq_cell_params.pack_forget()
        if not initial:
            self._slice_row.pack_forget()
            if self._is_dim_slice_node():
                self._sync_slice_selector()
            else:
                self._slice_active = False
                self._collect_active_bit()
                self._destroy_cond_editor()
                self._build_bit_editor(self._active_bit)

    # ---- physical (shared across bits) ----
    def _apply_physical(self, rail: PowerRail, seq_type: str) -> None:
        rail.seq_type = seq_type
        if seq_type == "input":
            rail.cycle_hi = 0
            rail.cycle_lo = 0
            rail.cycle_force = 2
            rail.init = 0
            rail.force_val = 0
            rail.pulse_hi = DEFAULT_PULSE
            rail.pulse_lo = DEFAULT_PULSE
            rail.pulse_force = DEFAULT_PULSE
            rail.deb_enable = self.var_deb_enable.get()
            rail.deb_init = 1 if self.var_deb_init.get() == "1" else 0
            rail.deb_cycle_hi = _safe_int(self.entry_deb_cycle_hi.get(), 2)
            rail.deb_cycle_lo = _safe_int(self.entry_deb_cycle_lo.get(), 2)
            rail.deb_cycle_sync = _safe_int(self.entry_deb_cycle_sync.get(), 2)
            rail.deb_pulse = self.var_deb_pulse.get()
            rail.cond = ConditionConfig()  # input 無 Verilog 條件；input-wave 保留
        elif seq_type == "internal":
            # 組合 wire：無 Power Cell／debounce／pulse，只保留 Hi（清掉 Lo/Force）。
            rail.cycle_hi = 0
            rail.cycle_lo = 0
            rail.cycle_force = 2
            rail.init = 0
            rail.force_val = 0
            rail.pulse_hi = DEFAULT_PULSE
            rail.pulse_lo = DEFAULT_PULSE
            rail.pulse_force = DEFAULT_PULSE
            rail.deb_enable = False
            rail.deb_init = 0
            rail.deb_cycle_hi = 2
            rail.deb_cycle_lo = 2
            rail.deb_cycle_sync = 2
            rail.deb_pulse = DEFAULT_PULSE
            rail.cond.clear_lo_force()
            apply_input_wave_dict(rail, {})  # internal 無 input-wave
        else:
            rail.cell_enable = self.var_cell_enable.get()
            rail.cycle_hi = _safe_int(self.entry_hi.get(), rail.cycle_hi)
            rail.cycle_lo = _safe_int(self.entry_lo.get(), rail.cycle_lo)
            rail.cycle_force = _safe_int(self.entry_cycle_force.get(), getattr(rail, "cycle_force", 2))
            rail.init = 1 if self.var_pseq_init.get() == "1" else 0
            rail.force_val = 1 if self.var_force_val.get() == "1" else 0
            rail.pulse_hi = self.var_pulse_hi.get()
            rail.pulse_lo = self.var_pulse_lo.get()
            rail.pulse_force = self.var_pulse_force.get()
            rail.deb_enable = False
            rail.deb_init = 0
            rail.deb_cycle_hi = 2
            rail.deb_cycle_lo = 2
            rail.deb_cycle_sync = 2
            rail.deb_pulse = DEFAULT_PULSE
            if not rail.cell_enable:
                # no-cell output：純組合，只保留 Hi（清掉 Lo/Force）。
                rail.cond.clear_lo_force()
            apply_input_wave_dict(rail, {})  # output 無 input-wave，歸零

    # ---- collect ----
    def get_rails(self) -> list[PowerRail]:
        """攤成 N 個 PowerRail（vector 帶群組 metadata，scalar 回單一 rail）。"""
        if self._is_dim_slice_node():
            return self._get_rails_sliced()
        base = self.base_name()
        seq_type = self.var_type.get()
        is_vec = self.is_vector()
        dims = self._selected_dim_params()
        width_expr = self._width_expr()
        n = self._parse_width() if is_vec else 1
        self._collect_active_bit()
        self._bit_rails = resize_list(
            self._bit_rails, n,
            lambda i: PowerRail(name=f"{base}[{i}]", seq_type=seq_type),
        )
        if self._active_bit >= n:
            self._active_bit = 0
        out: list[PowerRail] = []
        for i in range(n):
            rail = copy.deepcopy(self._bit_rails[i])
            rail.name = f"{base}[{i}]" if is_vec else base
            self._apply_physical(rail, seq_type)
            out.append(rail)
        set_group_metadata(
            out, base if is_vec else None, width_expr if is_vec else "1",
            dims if is_vec else None)
        return out
