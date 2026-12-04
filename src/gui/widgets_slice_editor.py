import copy

import customtkinter as ctk

from core.config_edit import set_group_metadata
from core.config_models import PowerRail, SliceGroup
from gui.theme import *


class SliceEditorMixin:
    def _is_dim_slice_node(self) -> bool:
        """output／internal 且至少 1 維 → 條件頁走 slice 群組編輯（取代 per-bit）。"""
        return (self.var_type.get() in ("output", "internal")
                and len(self._selected_dim_params()) >= 1)

    def _rep_axis_count(self) -> int:
        """目前切片軸的最大值畫布：row 取 dim_params[0]、col 取 dim_params[1]（§4.1／§4.2）。"""
        dims = self._selected_dim_params()
        idx = 1 if self._slice_axis == "col" else 0
        if idx >= len(dims):
            return 1
        name = dims[idx]
        for p in self._parameters():
            if getattr(p, "name", None) == name:
                return max(1, int(p.value))
        return max(1, len(self._bit_rails) or 1)

    def _present_group_ids(self) -> list[int]:
        """目前有 row 指派的非 else 群組 id（升冪＝建立序＝if/else-if 優先權）。"""
        return sorted({g for g in self._row_group if g != 0})

    def _group_labels(self) -> dict[int, str]:
        """群組 id → 顯示標籤：0→else，非 else 依升冪 A/B/...。"""
        labels = {0: "else"}
        for i, gid in enumerate(self._present_group_ids()):
            labels[gid] = chr(ord("A") + i) if i < 26 else f"G{gid}"
        return labels

    def _label_to_gid(self, label: str) -> int:
        for gid, lab in self._group_labels().items():
            if lab == label:
                return gid
        return 0

    def _load_slice_state_from_head(self) -> None:
        """首次進 slice 模式：由 head（bit0）的扁平條件＝else、cond.slices＝非 else 群組載入。

        軸由既存 slices 的 axis 還原（單軸，取第一組即可）；rep_n 依該軸的最大值畫布算。"""
        head = self._bit_rails[0] if self._bit_rails else PowerRail(
            name=self.base_name(), seq_type="output")
        stored = getattr(head.cond, "slices", None) or []
        self._slice_axis = "col" if (stored and getattr(stored[0], "axis", "row") == "col") else "row"
        rep_n = self._rep_axis_count()
        else_rail = copy.deepcopy(head)
        else_rail.cond.slices = []  # else 不帶 slices
        self._slice_rails = {0: else_rail}
        self._row_group = [0] * rep_n
        self._next_gid = 1
        for sg in stored:
            gid = self._next_gid
            self._next_gid += 1
            gr = PowerRail(name=f"{self.base_name()}~g{gid}", seq_type="output")
            gr.cond = copy.deepcopy(sg.cond)
            self._slice_rails[gid] = gr
            for r in sg.rows:
                if 0 <= r < rep_n:
                    self._row_group[r] = gid
        self._active_group = 0

    def _enter_slice_mode(self) -> None:
        if not self._slice_active:
            self._load_slice_state_from_head()
            self._slice_active = True
        else:
            rep_n = self._rep_axis_count()
            if len(self._row_group) < rep_n:
                self._row_group += [0] * (rep_n - len(self._row_group))
            elif len(self._row_group) > rep_n:
                del self._row_group[rep_n:]
            self._prune_empty_groups()

    def _on_axis_pick(self, value: str) -> None:
        """切片軸切換（§4.2）：Q8 清空目前軸的分組，新軸從全 else 重來（else 扁平條件保留）。"""
        if value == self._slice_axis or value not in ("row", "col"):
            return
        self._collect_active_group()
        self._slice_axis = value
        else_rail = self._slice_rails.get(0)
        self._slice_rails = {0: else_rail} if else_rail is not None else {}
        self._row_group = [0] * self._rep_axis_count()
        self._active_group = 0
        self._next_gid = 1
        self._destroy_cond_editor()
        self._render_slice_panel()
        self._build_group_editor(0)

    def _prune_empty_groups(self) -> None:
        present = set(self._present_group_ids())
        for gid in list(self._slice_rails):
            if gid != 0 and gid not in present:
                del self._slice_rails[gid]
        if self._active_group != 0 and self._active_group not in present:
            self._active_group = 0

    def _create_group(self) -> int:
        gid = self._next_gid
        self._next_gid += 1
        self._slice_rails[gid] = PowerRail(
            name=f"{self.base_name()}~g{gid}", seq_type="output")
        return gid

    def _collect_active_group(self) -> None:
        ed = self._cond_editor
        if ed is None or ed.get("kind") != "output":
            return
        rail = self._slice_rails.get(self._active_group)
        if rail is not None:
            self._apply_output_sections(rail, ed["sections"])

    def _build_group_editor(self, gid: int) -> None:
        self._active_group = gid
        rail = self._slice_rails.setdefault(
            gid, PowerRail(name=f"{self.base_name()}~g{gid}", seq_type="output"))
        self._suspend_broadcast = True
        try:
            kinds = ("hi",) if self._is_hi_only() else ("hi", "lo", "force")
            self._cond_editor = self._mount_output_sections(
                rail, self._on_slice_cond_change, kinds=kinds)
        finally:
            self._suspend_broadcast = False

    def _on_slice_cond_change(self) -> None:
        if self._suspend_broadcast:
            return
        self._collect_active_group()

    def _on_row_group_pick(self, row: int, value: str) -> None:
        if value == "新增...":
            self._row_group[row] = self._create_group()
        elif value == "else":
            self._row_group[row] = 0
        else:
            self._row_group[row] = self._label_to_gid(value)
        self._prune_empty_groups()
        self._sync_slice_selector()

    def _on_group_sel(self, label: str) -> None:
        self._collect_active_group()
        self._destroy_cond_editor()
        self._build_group_editor(self._label_to_gid(label))

    def _render_slice_panel(self) -> None:
        for w in self._row_assign_box.winfo_children():
            w.destroy()
        # 切片軸下拉：2D 才提供 col（§4.2：1D 無 col 軸）。
        two_d = len(self._selected_dim_params()) >= 2
        self._axis_menu.configure(values=["row", "col"] if two_d else ["row"])
        self._axis_menu.set(self._slice_axis)
        self._axis_group_label.configure(text="Col 分組" if self._slice_axis == "col" else "Row 分組")
        labels = self._group_labels()
        present = self._present_group_ids()
        row_values = [labels[g] for g in present] + ["else", "新增..."]
        self._row_menus = []
        for r in range(len(self._row_group)):
            fr = ctk.CTkFrame(self._row_assign_box, fg_color="transparent")
            fr.pack(anchor="w")
            ctk.CTkLabel(fr, text=f"{self._slice_axis}{r}", font=FONT_BODY, width=48).pack(side="left")
            menu = ctk.CTkOptionMenu(
                fr, values=row_values, width=90,
                command=lambda val, rr=r: self._on_row_group_pick(rr, val))
            menu.set(labels.get(self._row_group[r], "else"))
            menu.pack(side="left")
            self._row_menus.append(menu)
        self._group_sel.configure(values=[labels[g] for g in present] + ["else"])
        self._group_sel.set(labels.get(self._active_group, "else"))

    def _sync_slice_selector(self) -> None:
        """維度 output 向量的條件頁：Row 分組 + 群組選擇器，取代 Bit 選擇器。"""
        self._collect_active_group()
        self._destroy_cond_editor()
        self._enter_slice_mode()
        self._bit_row.pack_forget()
        self._slice_row.pack(fill="x", padx=S_SM, pady=(0, S_SM), before=self._cond_host)
        self._render_slice_panel()
        if self._active_group != 0 and self._active_group not in self._present_group_ids():
            self._active_group = 0
        self._build_group_editor(self._active_group)

    def _build_slice_groups(self) -> list:
        groups = []
        for gid in self._present_group_ids():
            rows = [r for r in range(len(self._row_group)) if self._row_group[r] == gid]
            groups.append(SliceGroup(rows=rows, axis=self._slice_axis,
                                     cond=copy.deepcopy(self._slice_rails[gid].cond)))
        return groups

    def _get_rails_sliced(self) -> list[PowerRail]:
        """維度 output 向量：bit0（head）扁平＝else 組、cond.slices＝非 else 群組；其餘 bit 空。"""
        self._collect_active_group()
        base = self.base_name()
        dims = self._selected_dim_params()
        width_expr = self._width_expr()
        n = self._parse_width()
        seq_type = self.var_type.get()
        out: list[PowerRail] = []
        for i in range(n):
            rail = PowerRail(name=f"{base}[{i}]", seq_type=seq_type)
            self._apply_physical(rail, seq_type)
            out.append(rail)
        else_rail = self._slice_rails.get(0)
        if else_rail is not None:
            out[0].cond = copy.deepcopy(else_rail.cond)
        out[0].cond.slices = self._build_slice_groups()
        set_group_metadata(out, base, width_expr, dims)
        return out
