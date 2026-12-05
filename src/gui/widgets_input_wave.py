import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from core.cond_edit import CondEditModel
from core.timing_models import InputWaveSpec
from gui.theme import *
from gui.widgets_condition import CondSectionFrame


class InputWaveSidePanel(ctk.CTkFrame):
    """單側 Hi 或 Lo：模式 + Custom wave 或 Signal cond. 群組。"""

    def __init__(
        self,
        master,
        side: str,
        spec: InputWaveSpec,
        get_dep_options: Callable[[], list[str]],
        is_pseqcell_for: Callable[[str], bool],
        get_self_name: Callable[[], str],
        on_change: Optional[Callable[[], None]] = None,
        on_layout_change: Optional[Callable[[], None]] = None,
        vec_dep=None,
        **kwargs,
    ):
        kwargs.setdefault("width", 1)
        kwargs.setdefault("height", 1)
        super().__init__(master, fg_color="transparent", **kwargs)
        self.side = side
        self.on_change = on_change
        self._on_layout_change = on_layout_change
        prefix = side
        mode = getattr(spec, f"{prefix}_mode")
        wave = getattr(spec, f"{prefix}_wave", "0") or "0"
        groups = getattr(spec, f"{prefix}_groups") or []
        inv_groups = getattr(spec, f"{prefix}_inv_groups") or []
        use_groups = getattr(spec, f"{prefix}_use_groups") or []
        take_groups = getattr(spec, f"{prefix}_take_groups") or []
        group_inv = getattr(spec, f"{prefix}_group_inv") or []
        intra_op = getattr(spec, f"{prefix}_intra_op") or []

        hint = ctk.CTkLabel(
            self,
            text="Timing simulation only (not Verilog depends_on).",
            font=FONT_HINT,
            text_color="gray",
            anchor="w",
        )
        hint.pack(fill="x", pady=(0, S_XS))

        mode_row = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        mode_row.pack(fill="x", pady=(0, S_SM))
        ctk.CTkLabel(mode_row, text="Mode:", font=FONT_BODY).pack(side="left", padx=(0, S_SM))
        self._mode_menu = ctk.CTkOptionMenu(
            mode_row,
            values=[m[0] for m in INPUT_WAVE_MODES],
            width=140,
            command=lambda _v: self._on_mode_change(),
        )
        self._mode_menu.set(INPUT_WAVE_LABEL_BY_MODE.get(mode, "Signal cond."))
        self._mode_menu.pack(side="left")

        self._opt_slot = ctk.CTkFrame(
            self, fg_color="transparent", width=1, height=1)
        self._opt_slot.pack(fill="x")

        self._wave_var = tk.StringVar(value=wave)
        self._wave_entry = ctk.CTkEntry(
            self._opt_slot,
            textvariable=self._wave_var,
            width=200,
            placeholder_text="0{29}1",
        )
        self._wave_var.trace_add("write", lambda *_: self._fire_change())

        self._cond_section = CondSectionFrame(
            self._opt_slot,
            kind=side,
            get_dep_options=get_dep_options,
            is_pseqcell_for=is_pseqcell_for,
            model=CondEditModel.from_initial(
                groups=groups,
                inv_groups=inv_groups,
                use_groups=use_groups,
                take_groups=take_groups,
                group_inv=group_inv,
                group_intra_op=intra_op,
            ),
            show_group_inv=True,
            on_change=self._fire_change,
            get_self_name=get_self_name,
            vec_dep=vec_dep,
        )
        self._on_mode_change()

    def _fire_change(self):
        if self.on_change:
            try:
                self.on_change()
            except TypeError:
                self.on_change()
        if self._on_layout_change:
            self.after_idle(self._on_layout_change)

    def _mode_value(self) -> str:
        return INPUT_WAVE_MODE_BY_LABEL.get(self._mode_menu.get(), "depends")

    def _on_mode_change(self):
        self._wave_entry.pack_forget()
        self._cond_section.pack_forget()
        mode = self._mode_value()
        if mode in ("constant_0", "constant_1"):
            self._opt_slot.pack_forget()
        else:
            self._opt_slot.pack(fill="x")
            if mode == "custom":
                self._wave_entry.pack(fill="x", pady=(0, S_XS))
            elif mode == "depends":
                self._cond_section.pack(fill="x")
        if self._on_layout_change:
            self.after(1, self._on_layout_change)

    def content_height(self) -> int:
        """Tabview 內容高度（僅作用中分頁；不含 tab 列）。"""
        base = 58  # hint + mode row
        mode = self._mode_value()
        if mode in ("constant_0", "constant_1"):
            return base
        if mode == "custom":
            return base + 36
        if mode == "depends":
            self.update_idletasks()
            if self._cond_section.winfo_ismapped():
                return base + min(max(self._cond_section.winfo_reqheight(), 120), 220)
            return base + 120
        return base

    def collect_side(self) -> dict:
        mode = self._mode_value()
        out: dict = {"mode": mode}
        if mode == "custom":
            out["wave"] = self._wave_var.get().strip() or "0"
        elif mode == "depends":
            out["groups"] = self._cond_section.get_groups()
            out["inv_groups"] = self._cond_section.get_inv_groups()
            out["use_groups"] = self._cond_section.get_use_groups()
            out["take_groups"] = self._cond_section.get_take_groups()
            out["group_inv"] = self._cond_section.get_group_inv()
            out["intra_op"] = self._cond_section.get_group_intra_op()
        return out

    def refresh_dep_options(self) -> None:
        self._cond_section.refresh_dep_options()

class InputWaveCondFrame(ctk.CTkFrame):
    """Input 節點 Timing Hi/Lo Cond（Tab 風格與 Output Conditions 一致）。"""

    def __init__(
        self,
        master,
        spec: InputWaveSpec,
        get_dep_options: Callable[[], list[str]],
        is_pseqcell_for: Callable[[str], bool],
        get_self_name: Callable[[], str],
        on_change: Optional[Callable[[], None]] = None,
        vec_dep=None,
        **kwargs,
    ):
        super().__init__(master, fg_color="transparent", **kwargs)
        self._tabs = ctk.CTkTabview(self)
        self._tabs.pack(fill="x", padx=S_SM, pady=S_SM)
        for side in ("hi", "lo"):
            tab_name = COND_THEME[side]["name"]
            self._tabs.add(tab_name)
            panel = InputWaveSidePanel(
                self._tabs.tab(tab_name),
                side,
                spec,
                get_dep_options=get_dep_options,
                is_pseqcell_for=is_pseqcell_for,
                get_self_name=get_self_name,
                on_change=on_change,
                on_layout_change=self._sync_tab_height,
                vec_dep=vec_dep,
            )
            panel.pack(fill="x", padx=S_SM, pady=S_SM)
            setattr(self, f"_{side}_panel", panel)

        seg = self._tabs._segmented_button
        prev_tab_cmd = seg.cget("command")

        def _on_tab_selected(value):
            if prev_tab_cmd:
                prev_tab_cmd(value)
            self._sync_tab_height()

        seg.configure(command=_on_tab_selected)
        self._sync_tab_height()

    def _active_panel(self) -> InputWaveSidePanel:
        if self._tabs.get() == COND_THEME["hi"]["name"]:
            return self._hi_panel
        return self._lo_panel

    def _sync_tab_height(self):
        self._tabs.configure(height=self._active_panel().content_height())

    def to_spec(self) -> InputWaveSpec:
        hi = self._hi_panel.collect_side()
        lo = self._lo_panel.collect_side()
        return InputWaveSpec(
            hi_mode=hi["mode"],
            hi_wave=hi.get("wave", "0"),
            hi_groups=hi.get("groups") or [],
            hi_inv_groups=hi.get("inv_groups") or [],
            hi_use_groups=hi.get("use_groups") or [],
            hi_take_groups=hi.get("take_groups") or [],
            hi_group_inv=hi.get("group_inv") or [],
            hi_intra_op=hi.get("intra_op") or [],
            lo_mode=lo["mode"],
            lo_wave=lo.get("wave", "0"),
            lo_groups=lo.get("groups") or [],
            lo_inv_groups=lo.get("inv_groups") or [],
            lo_use_groups=lo.get("use_groups") or [],
            lo_take_groups=lo.get("take_groups") or [],
            lo_group_inv=lo.get("group_inv") or [],
            lo_intra_op=lo.get("intra_op") or [],
        )

    def refresh_dep_options(self) -> None:
        self._hi_panel.refresh_dep_options()
        self._lo_panel.refresh_dep_options()
