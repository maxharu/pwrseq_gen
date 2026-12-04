from typing import Callable, Optional

import customtkinter as ctk

from core.cond_edit import CondEditModel
from core.group_logic import INTRA_OP_LABELS, intra_op_label, normalize_intra_op
from core.take_rules import default_form, form_to_take, take_forms, take_to_form
from gui.theme import *
from gui.widgets_common import DragGhost, Tooltip

# vector 相依下拉的消費模式（方案甲 GUI 糖衣；僅影響「新增相依」時如何展開成具體 base[i]）。
VEC_MODE_SAME = "同索引"      # → base[active_bit]
VEC_MODE_ALL = "全部(AND)"    # → base[0..N-1]，整組 intra_op=and
VEC_MODE_ANY = "任一(OR)"     # → base[0..N-1]，整組 intra_op=or
VEC_MODE_PICK = "指定"        # → base[k]
VEC_MODES = (VEC_MODE_SAME, VEC_MODE_ALL, VEC_MODE_ANY, VEC_MODE_PICK)

# ============================================================
# CondSectionFrame — Hi / Lo / Force 共用條件區塊（B1）
# ============================================================

class CondSectionFrame(ctk.CTkFrame):
    """Hi / Lo / Force 三段條件區塊的共用實作。

    kind: "hi" | "lo" | "force" — 決定配色與標題。
    groups: list[list[str]]，group 內 Operation（AND/OR/XOR），groups 間 OR。
    """

    def __init__(self, master, kind: str,
                 get_dep_options: Callable[[], list[str]],
                 is_pseqcell_for: Callable[[str], bool],
                 model: CondEditModel,
                 show_group_inv: bool = True,
                 on_change: Optional[Callable[[], None]] = None,
                 get_self_name: Optional[Callable[[], str]] = None,
                 vec_dep=None,
                 **kwargs):
        kwargs.setdefault("width", 1)
        kwargs.setdefault("height", 1)
        super().__init__(master, fg_color="transparent", **kwargs)
        self.kind = kind
        self.theme = COND_THEME[kind]
        self.get_dep_options = get_dep_options
        self.get_self_name = get_self_name
        self.is_pseqcell_for = is_pseqcell_for
        self.on_change = on_change
        self.show_group_inv = show_group_inv
        # vector 相依展開器（RailEditorFrame 注入；None=不收合，行為與過去一致）。
        self.vec_dep = vec_dep

        # 唯一的真實來源。結構操作一律先改它，再 _rebuild_groups_ui() 重繪；
        # 下面那些 *_vars / rows / group_frames 都只是當下畫面的對照表。
        self.model = model

        self.inv_vars: dict[tuple[int, int], ctk.BooleanVar] = {}
        self.use_vars: dict[tuple[int, int], ctk.StringVar] = {}
        self.take_cells: dict[tuple[int, int], dict] = {}
        self.group_inv_vars: dict[int, ctk.BooleanVar] = {}
        self.group_intra_op_vars: dict[int, ctk.StringVar] = {}
        self.rows: dict[tuple[int, int], ctk.CTkFrame] = {}
        self.group_frames: list[dict] = []
        self._groups_height_job: str | None = None

        self._cond_drag_state: Optional[dict] = None
        self._group_drag_state: Optional[dict] = None

        self._build_ui()

    @property
    def groups(self) -> list[list[str]]:
        return self.model.groups

    @property
    def group_inv(self) -> list[bool]:
        return self.model.group_inv

    @property
    def group_intra_op(self) -> list[str]:
        return self.model.group_intra_op

    def _fire_change(self):
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                pass

    def refresh_dep_options(self) -> None:
        """只更新各 group 的 signal ComboBox values（不重建 UI）。"""
        opts = self.get_dep_options() or [""]
        for gi, gf in enumerate(self.group_frames):
            combo = gf.get("combo")
            if combo is None:
                continue
            cur = combo.get()
            gf["dep_options"] = opts
            combo.configure(values=opts)
            if cur in opts:
                combo.set(cur)
            else:
                combo.set(opts[0])
            gf["last_dep"] = combo.get()
            gf["add_button"].configure(
                state="normal" if combo.get() in opts and combo.get() else "disabled")
            self._refresh_vec_controls(gi)

    def _allowed_use_labels(self, name: str) -> list[str]:
        """可選的 use 標籤。自我參照時移除會造成同欄位組合迴圈的選項。

        output 在自己的 Hi 段選自己時，不可再引用自己的 Hi Cond；
        "Node"(self) 在 C 產生器也會對應到同 kind 的 condition，故一併移除。
        """
        labels = list(USE_LABELS.values())
        self_name = self.get_self_name() if self.get_self_name else ""
        if name and self_name and name == self_name:
            forbidden = {USE_LABELS["self"], USE_LABELS.get(self.kind, "")}
            labels = [lb for lb in labels if lb not in forbidden]
        return labels

    def _build_ui(self):
        toolbar = ctk.CTkFrame(self, fg_color="transparent", width=1, height=1)
        toolbar.pack(fill="x", pady=(0, S_SM))
        ctk.CTkLabel(toolbar, text="group 內 Operation, groups 間 OR",
                     font=FONT_HINT, text_color="gray").pack(side="left", padx=(0, S_MD))
        ctk.CTkButton(toolbar, text="+ Add Group", width=100,
                      command=self.add_group).pack(side="left")

        self.groups_container = ctk.CTkScrollableFrame(
            self, fg_color="transparent", width=1, height=1)
        self.groups_container.pack(fill="both", expand=True)
        self._rebuild_groups_ui()

    def _rebuild_groups_ui(self):
        """依 self.model 重繪整個區塊。

        每項的 inv / use 存在 model 裡（不是只存在 Tk 變數裡），所以重建不會弄丟
        使用者的編輯——這正是結構操作能一律「改 model 再重繪」的前提。
        """
        for w in self.groups_container.winfo_children():
            w.destroy()
        self.group_frames.clear()
        self.inv_vars.clear()
        self.use_vars.clear()
        self.take_cells.clear()
        self.group_inv_vars.clear()
        self.group_intra_op_vars.clear()
        self.rows.clear()
        self.model.normalize()
        for gi in range(len(self.groups)):
            self._add_group_ui(gi)
        self._schedule_groups_height()

    def _add_group_ui(self, gi: int):
        group = self.groups[gi]
        frame = ctk.CTkFrame(
            self.groups_container,
            fg_color=("gray96", "gray18"),
            border_color=self.theme["border"],
            border_width=1,
            corner_radius=6,
            width=1,
            height=1,
        )
        frame.pack(fill="x", pady=S_XS, padx=(S_LG, S_SM))

        gi_slot = [gi]
        frame._gi_slot = gi_slot  # type: ignore[attr-defined]

        header = ctk.CTkFrame(frame, fg_color="transparent", width=1, height=1)
        header.pack(fill="x", padx=S_SM, pady=S_XS)
        select_row = ctk.CTkFrame(header, fg_color="transparent", width=1, height=1)
        select_row.pack(fill="x")

        handle = ctk.CTkLabel(select_row, text="\u2261", width=18,
                              text_color=("gray40", "gray70"), cursor="hand2")
        handle.pack(side="left", padx=(0, S_SM))
        handle.bind("<ButtonPress-1>",
                    lambda _e, s=gi_slot: self._on_group_drag_start(s[0]))
        handle.bind("<B1-Motion>",
                    lambda e: self._on_group_drag_motion(e))
        handle.bind("<ButtonRelease-1>",
                    lambda _e: self._on_group_drag_release())

        title_label = ctk.CTkLabel(select_row, text=f"Group {gi + 1}",
                     text_color=self.theme["text"],
                     font=FONT_CHIP, width=56)
        title_label.pack(side="left", padx=(0, S_SM))

        dep_options = self.get_dep_options() or [""]
        combo = ctk.CTkComboBox(
            select_row, values=dep_options, width=160,
            command=lambda value, s=gi_slot: self._on_dep_selected(s[0], value))
        combo.pack(side="left", fill="x", expand=True, padx=(0, S_SM))
        combo.set(dep_options[0])
        combo.bind(
            "<KeyRelease>",
            lambda event, s=gi_slot: self._on_dep_picker_key(s[0], event),
        )

        add_button = ctk.CTkButton(
            select_row, text="+ Add", width=64,
            command=lambda s=gi_slot: self._add_cond_to_group(s[0]),
        )
        add_button.pack(side="right")

        control_row = ctk.CTkFrame(header, fg_color="transparent", width=1, height=1)
        control_row.pack(fill="x", pady=(S_XS, 0))
        search_status = ctk.CTkLabel(
            control_row, text="", font=FONT_HINT, text_color=("gray40", "gray60"),
        )
        search_status.pack(side="left", padx=(0, S_SM))
        vec_slot = ctk.CTkFrame(control_row, fg_color="transparent", width=1, height=1)
        vec_slot.pack(side="left", padx=(0, S_SM))

        # vector 消費模式 + 指定 bit（固定佔位，選到 vector base 時才顯示內容，保持排序）
        mode_var = ctk.StringVar(value=VEC_MODE_PICK)
        mode_menu = ctk.CTkOptionMenu(
            vec_slot, values=list(VEC_MODES), variable=mode_var, width=96,
            command=lambda _v, s=gi_slot: self._refresh_bit_menu(s[0]))
        bit_var = ctk.StringVar(value="0")
        bit_menu = ctk.CTkOptionMenu(vec_slot, values=["0"], variable=bit_var, width=56)

        ctk.CTkButton(
            control_row, text="Del Group", width=80,
            command=lambda s=gi_slot: self._remove_group(s[0]),
        ).pack(side="right")

        op_init = intra_op_label(self.group_intra_op[gi] if gi < len(self.group_intra_op) else "and")
        op_var = ctk.StringVar(value=op_init)
        self.group_intra_op_vars[gi] = op_var
        op_var.trace_add("write", lambda *_a, s=gi_slot: self._on_group_intra_op_changed(s[0]))
        op_row = ctk.CTkFrame(control_row, fg_color="transparent", width=1, height=1)
        op_row.pack(side="left", padx=(0, S_SM))
        ctk.CTkLabel(op_row, text="Op", font=FONT_HINT).pack(side="left", padx=(0, 4))
        ctk.CTkOptionMenu(
            op_row, values=list(INTRA_OP_LABELS), variable=op_var, width=68,
        ).pack(side="left")

        if self.show_group_inv:
            inv_init = bool(self.group_inv[gi]) if gi < len(self.group_inv) else False
            gvar = ctk.BooleanVar(value=inv_init)
            self.group_inv_vars[gi] = gvar
            gvar.trace_add("write", lambda *_a, s=gi_slot: self._on_group_inv_changed(s[0]))
            ctk.CTkCheckBox(
                control_row, text="Inv", variable=gvar, width=72,
            ).pack(side="left", padx=(0, S_SM))

        list_frame = ctk.CTkFrame(frame, fg_color="transparent", width=1, height=1)
        # list_frame 在首列加入時才 pack
        self.group_frames.append({
            "frame": frame,
            "combo": combo,
            "dep_options": dep_options,
            "last_dep": combo.get(),
            "add_button": add_button,
            "search_status": search_status,
            "vec_slot": vec_slot,
            "mode_menu": mode_menu,
            "mode_var": mode_var,
            "bit_menu": bit_menu,
            "bit_var": bit_var,
            "list_frame": list_frame,
            "gi_slot": gi_slot,
            "title_label": title_label,
        })

        for ii, name in enumerate(group):
            self._add_cond_row(gi, name, ii)

        self._refresh_vec_controls(gi)
        add_button.configure(
            state="normal" if combo.get() in dep_options and combo.get() else "disabled")

    def _on_dep_selected(self, gi: int, value: str) -> None:
        if not (0 <= gi < len(self.group_frames)):
            return
        gf = self.group_frames[gi]
        if value not in gf["dep_options"]:
            return
        gf["combo"].configure(values=gf["dep_options"])
        gf["last_dep"] = value
        gf["add_button"].configure(state="normal")
        gf["search_status"].configure(text="")
        self._refresh_vec_controls(gi)

    def _on_dep_picker_key(self, gi: int, event) -> str | None:
        if not (0 <= gi < len(self.group_frames)):
            return None
        gf = self.group_frames[gi]
        combo = gf["combo"]
        options = gf["dep_options"]
        query = combo.get().strip().casefold()

        if event.keysym == "Escape":
            combo.set(gf["last_dep"])
            combo.configure(values=options)
            gf["add_button"].configure(
                state="normal" if gf["last_dep"] in options and gf["last_dep"] else "disabled")
            gf["search_status"].configure(text="")
            self._refresh_vec_controls(gi)
            return "break"

        matches = [option for option in options if query in option.casefold()]
        if event.keysym in ("Down", "Return"):
            if combo.get() in options:
                self._on_dep_selected(gi, combo.get())
                if event.keysym == "Return":
                    return "break"
            elif event.keysym == "Return" and len(matches) == 1:
                combo.set(matches[0])
                self._on_dep_selected(gi, matches[0])
                return "break"
            if matches:
                combo._open_dropdown_menu()
            return "break"

        combo.configure(values=matches)
        gf["add_button"].configure(
            state="normal" if combo.get() in options and combo.get() else "disabled")
        gf["search_status"].configure(
            text="No matching signals" if query and not matches else "")
        self._refresh_vec_controls(gi)
        return None

    def _schedule_groups_height(self) -> None:
        if self._groups_height_job is None:
            self._groups_height_job = self.after_idle(self._sync_groups_height)

    def _sync_groups_height(self) -> None:
        self._groups_height_job = None
        if not self.winfo_exists():
            return
        self.update_idletasks()
        content_height = sum(
            group["frame"].winfo_reqheight() + 2 * S_XS
            for group in self.group_frames
        )
        height = min(180, max(48, content_height))
        if int(self.groups_container.cget("height")) != height:
            self.groups_container.configure(height=height)

    # ---- vector 相依下拉：模式 / bit 控制 ----
    def _refresh_vec_controls(self, gi: int):
        """依目前 combo 選取顯示/隱藏模式與 bit 控制：選到 vector base 才出現。"""
        if not (0 <= gi < len(self.group_frames)):
            return
        gf = self.group_frames[gi]
        mode_menu, bit_menu = gf["mode_menu"], gf["bit_menu"]
        sel = gf["combo"].get()
        width = self.vec_dep.width_of(sel) if self.vec_dep else None
        if width is None:
            mode_menu.pack_forget()
            bit_menu.pack_forget()
            return
        # 維度向量相依：取法改在相依列上編輯（§6），不顯示 header 模式/bit
        if self.vec_dep.owner_ndim() >= 1 and self.vec_dep.dep_ndim(sel) >= 1:
            mode_menu.pack_forget()
            bit_menu.pack_forget()
            return
        # legacy 非維度向量：維持原「模式＋bit」逐 bit 行為
        modes = list(VEC_MODES)
        if not self.vec_dep.owner_is_vector():
            modes = [m for m in modes if m != VEC_MODE_SAME]
        mode_menu.configure(values=modes)
        if gf["mode_var"].get() not in modes:
            gf["mode_var"].set(modes[0])
        mode_menu.pack(side="left", padx=(0, S_XS))
        bit_menu.configure(values=[str(i) for i in range(width)])
        if _safe_int(gf["bit_var"].get(), 0) >= width:
            gf["bit_var"].set("0")
        self._refresh_bit_menu(gi)

    def _refresh_bit_menu(self, gi: int):
        """bit 下拉僅在模式=指定且選取為 vector 時顯示。"""
        if not (0 <= gi < len(self.group_frames)):
            return
        gf = self.group_frames[gi]
        is_vec = self.vec_dep and self.vec_dep.width_of(gf["combo"].get()) is not None
        if is_vec and gf["mode_var"].get() == VEC_MODE_PICK:
            gf["bit_menu"].pack(side="left")
        else:
            gf["bit_menu"].pack_forget()

    def _set_vec_mode(self, gi: int, mode: str):
        """設定第 gi 組的消費模式（等同使用者操作模式下拉）。"""
        if 0 <= gi < len(self.group_frames):
            self.group_frames[gi]["mode_var"].set(mode)
            self._refresh_bit_menu(gi)

    def _add_cond_row(self, gi: int, name: str, ii: int | None = None):
        if ii is None:
            ii = len(self.groups[gi]) - 1
        key = (gi, ii)
        key_slot = [gi, ii]
        is_const = name in (DEP_HIGH, DEP_LOW)
        display_name = "High" if name == DEP_HIGH else ("Low" if name == DEP_LOW else name)
        is_take_handle = bool(
            not is_const
            and self.vec_dep
            and self.vec_dep.owner_ndim() >= 1
            and self.vec_dep.dep_ndim(name) >= 1
            and name.endswith("[0]")
        )
        if is_take_handle:
            display_name = name[:-3]
        can_use_hi_lo = (not is_const) and self.is_pseqcell_for(name)

        inv_val = False if is_const else bool(self.model.inv[gi][ii])
        use_val = USE_LABELS.get(self.model.use[gi][ii], "Node")
        allowed_use = self._allowed_use_labels(name)
        if use_val not in allowed_use:
            use_val = allowed_use[0] if allowed_use else "Node"
        # 自我參照時 use 會被限縮，把修正後的值寫回 model，重繪才不會又跳回原值
        self.model.inv[gi][ii] = inv_val
        self.model.use[gi][ii] = USE_REVERSE.get(use_val, "self")
        self.inv_vars[key] = ctk.BooleanVar(value=inv_val)
        self.use_vars[key] = ctk.StringVar(value=use_val)
        # trace 在初值設定後才註冊，避免初始化就觸發
        self.inv_vars[key].trace_add(
            "write", lambda *_, s=key_slot: self._on_inv_changed(s[0], s[1]))
        self.use_vars[key].trace_add(
            "write", lambda *_, s=key_slot: self._on_use_changed(s[0], s[1]))

        list_frame = self.group_frames[gi]["list_frame"]
        if not list_frame.winfo_manager():
            list_frame.pack(fill="x", padx=S_SM, pady=(0, S_XS))

        # 外層垂直容器：top（控制列）＋ sub（取法子選項列，僅維度向量取法需要時出現）
        row = ctk.CTkFrame(list_frame, fg_color="transparent", width=1, height=1)
        row.pack(fill="x", pady=1)
        row._key_slot = key_slot  # type: ignore[attr-defined]
        self.rows[key] = row
        top = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)
        top.pack(fill="x")

        rh = ctk.CTkLabel(top, text="\u2261", width=18,
                          text_color=("gray40", "gray70"), cursor="hand2")
        rh.pack(side="left", padx=(2, S_SM))
        rh.bind("<ButtonPress-1>",
                lambda _e, s=key_slot: self._on_cond_drag_start(s[0], s[1]))
        rh.bind("<B1-Motion>",
                lambda e, s=key_slot: self._on_cond_drag_motion(s[0], e))
        rh.bind("<ButtonRelease-1>",
                lambda _e, s=key_slot: self._on_cond_drag_release(s[0]))

        dep_label = ctk.CTkLabel(top, text=display_name, width=120, anchor="w")
        dep_label.pack(side="left", padx=(0, S_SM))
        if is_take_handle:
            dep_label._tooltip = Tooltip(dep_label, name)  # type: ignore[attr-defined]
        if not is_const:
            ctk.CTkCheckBox(top, text="Inv", variable=self.inv_vars[key], width=50).pack(side="left", padx=(0, S_SM))
        if can_use_hi_lo:
            ctk.CTkComboBox(top, values=allowed_use,
                            variable=self.use_vars[key], width=100).pack(side="left", padx=(0, S_SM))
        if not is_const:
            self._build_take_cell(top, row, key, name)
        ctk.CTkButton(top, text="Del", width=50,
                      command=lambda s=key_slot: self._remove_cond_by_key((s[0], s[1]))).pack(side="left")
        self._schedule_groups_height()

    # ---- per-row 取法（§6）：維度向量相依才出現 ----
    def _build_take_cell(self, top, row, key: tuple[int, int], name: str) -> None:
        """在相依列上建「取法」下拉＋第二行子選項（n/m），讀寫 model.take[gi][ii]。"""
        if self.vec_dep is None:
            return
        out_ndim = self.vec_dep.owner_ndim()
        dep_ndim = self.vec_dep.dep_ndim(name)
        if out_ndim < 1 or dep_ndim < 1:
            return  # scalar / legacy 非維度向量：無取法控制
        gi, ii = key
        forms = take_forms(out_ndim, dep_ndim)
        labels = [f.label for f in forms]
        id_by_label = {f.label: f.id for f in forms}
        label_by_id = {f.id: f.label for f in forms}
        needs_by_id = {f.id: f.needs for f in forms}

        cur = (self.model.take[gi][ii]
               if gi < len(self.model.take) and ii < len(self.model.take[gi]) else None)
        form_id, n, m = take_to_form(cur)
        if form_id not in label_by_id:  # None 或不在清單 → 套預設
            form_id, n, m = default_form(out_ndim, dep_ndim)
        form_var = ctk.StringVar(value=label_by_id.get(form_id, labels[0]))
        n_var = ctk.StringVar(value=str(n))
        m_var = ctk.StringVar(value=str(m))

        ctk.CTkLabel(top, text="\u53d6\u6cd5", font=FONT_HINT).pack(side="left", padx=(S_SM, 2))
        menu = ctk.CTkOptionMenu(top, values=labels, variable=form_var, width=150)
        menu.pack(side="left", padx=(0, S_SM))
        sub = ctk.CTkFrame(row, fg_color="transparent", width=1, height=1)

        cell = {"form_var": form_var, "n_var": n_var, "m_var": m_var, "sub": sub,
                "menu": menu, "id_by_label": id_by_label, "needs_by_id": needs_by_id}
        self.take_cells[key] = cell

        form_var.trace_add("write", lambda *_a, k=key: self._on_take_form_changed(k))
        n_var.trace_add("write", lambda *_a, k=key: self._commit_take(k))
        m_var.trace_add("write", lambda *_a, k=key: self._commit_take(k))
        self._render_take_sub(key)

    def _current_take_form_id(self, key: tuple[int, int]) -> str:
        cell = self.take_cells[key]
        return cell["id_by_label"].get(cell["form_var"].get(), "")

    def _render_take_sub(self, key: tuple[int, int]) -> None:
        """依目前取法重建第二行數字欄（偏移值 / 欄索引 / 欄偏移）。"""
        cell = self.take_cells[key]
        sub = cell["sub"]
        for w in sub.winfo_children():
            w.destroy()
        needs = cell["needs_by_id"].get(self._current_take_form_id(key), ())
        if needs:
            sub.pack(fill="x", padx=(40, 0))
            controls = []
            for field, label in needs:
                controls.append((
                    ctk.CTkLabel(sub, text=label, font=FONT_HINT),
                    (0, 2),
                ))
                var = cell["n_var"] if field == "n" else cell["m_var"]
                controls.append((
                    ctk.CTkEntry(sub, textvariable=var, width=56),
                    (0, S_SM),
                ))
            for widget, padx in reversed(controls):
                widget.pack(side="right", padx=padx)
        else:
            sub.pack_forget()
        self._schedule_groups_height()

    def _on_take_form_changed(self, key: tuple[int, int]) -> None:
        self._render_take_sub(key)
        self._commit_take(key)

    def _commit_take(self, key: tuple[int, int]) -> None:
        """把目前取法寫回 model.take[gi][ii]。"""
        gi, ii = key
        if not (0 <= gi < len(self.model.take) and 0 <= ii < len(self.model.take[gi])):
            return
        cell = self.take_cells[key]
        form_id = self._current_take_form_id(key)
        self.model.take[gi][ii] = form_to_take(
            form_id, _safe_int(cell["n_var"].get(), 0), _safe_int(cell["m_var"].get(), 0))
        self._fire_change()

    def _on_inv_changed(self, gi: int, ii: int):
        if 0 <= gi < len(self.model.inv) and 0 <= ii < len(self.model.inv[gi]):
            try:
                self.model.inv[gi][ii] = bool(self.inv_vars[(gi, ii)].get())
            except Exception:
                self.model.inv[gi][ii] = False
        self._fire_change()

    def _on_use_changed(self, gi: int, ii: int):
        if 0 <= gi < len(self.model.use) and 0 <= ii < len(self.model.use[gi]):
            try:
                self.model.use[gi][ii] = USE_REVERSE.get(
                    self.use_vars[(gi, ii)].get(), "self")
            except Exception:
                self.model.use[gi][ii] = "self"
        self._fire_change()

    def _on_group_inv_changed(self, gi: int):
        if 0 <= gi < len(self.group_inv):
            try:
                self.group_inv[gi] = bool(self.group_inv_vars[gi].get())
            except Exception:
                self.group_inv[gi] = False
        self._fire_change()

    def _on_group_intra_op_changed(self, gi: int):
        if 0 <= gi < len(self.group_intra_op):
            try:
                self.group_intra_op[gi] = normalize_intra_op(
                    self.group_intra_op_vars[gi].get()
                )
            except Exception:
                self.group_intra_op[gi] = "and"
        self._fire_change()

    def add_group(self):
        self.model.add_group()
        self._add_group_ui(len(self.groups) - 1)
        self._schedule_groups_height()
        self._fire_change()

    def _add_cond_to_group(self, gi: int):
        if not (0 <= gi < len(self.group_frames)):
            return
        gf = self.group_frames[gi]
        sel = gf["combo"].get()
        if not sel or sel not in gf["dep_options"]:
            return
        names, group_op, take = self._expand_selection(gf, sel)
        if group_op is not None and 0 <= gi < len(self.model.group_intra_op):
            # 全部/任一：reduction 由整組 intra_op 承載（and/or）
            self.model.group_intra_op[gi] = group_op
            var = self.group_intra_op_vars.get(gi)
            if var is not None:
                var.set(intra_op_label(group_op))
        added = False
        for name in names:
            dep_key = DEP_HIGH if name == "High" else (DEP_LOW if name == "Low" else name)
            if self.model.add_dep(gi, dep_key, take=take):
                self._add_cond_row(gi, dep_key)
                added = True
        if added:
            self._schedule_groups_height()
            self._fire_change()

    def _expand_selection(
        self, gf: dict, sel: str
    ) -> tuple[list[str], str | None, dict | None]:
        """把 combo 選取（含 vector 模式/ bit）展開成具體相依名、group op 與 take。"""
        if self.vec_dep is None:
            return ([sel], None, None)
        mode = gf["mode_var"].get()
        bit = _safe_int(gf["bit_var"].get(), 0)
        return self.vec_dep.expand(sel, mode, bit)

    def _remove_cond_by_key(self, key: tuple[int, int]):
        if not self.model.remove_dep(*key):
            return
        self._rebuild_groups_ui()
        self._fire_change()

    def _remove_group(self, gi: int):
        if not self.model.remove_group(gi):
            return
        self._rebuild_groups_ui()
        self._fire_change()

    # ---- row drag ----
    def _on_cond_drag_start(self, gi: int, ii: int):
        # 預備虛影 label：用 dep 顯示名稱（High/Low 或實際 rail 名稱）
        pending_text = None
        if 0 <= gi < len(self.groups) and 0 <= ii < len(self.groups[gi]):
            name = self.groups[gi][ii]
            display = "High" if name == DEP_HIGH else ("Low" if name == DEP_LOW else name)
            pending_text = f"\u2261 {display}"
        self._cond_drag_state = {
            "gi": gi, "from": ii, "target": ii, "target_di": ii,
            "ghost": None, "pending_text": pending_text,
        }
        key = (gi, ii)
        if key in self.rows:
            try:
                self.rows[key].configure(fg_color=("#cfe0ff", "#3a4a6a"))
            except Exception:
                pass

    def _on_cond_drag_motion(self, gi: int, event):
        st = self._cond_drag_state
        if not st or st["gi"] != gi:
            return
        # 虛影 lazy 建立 + 跟隨游標
        if st["ghost"] is None and st.get("pending_text"):
            st["ghost"] = DragGhost.create(self, st["pending_text"], bg=self.theme["text"][0])
            st["pending_text"] = None
        DragGhost.move(st["ghost"], event.x_root, event.y_root)
        result = self._find_row_target_idx(gi, event.y_root)
        if result is None:
            return
        target_vp, target_di = result
        prev_vp = st.get("target", st["from"])
        if target_vp == prev_vp:
            return
        # 即時換位視覺效果（不動 data；release 才寫入）
        # target_vp 是 visual position，跟 _move_cond_visually 的 target_idx 一致
        self._move_cond_visually(gi, st["from"], target_vp)
        prev_di = st.get("target_di", st["from"])
        prev_key = (gi, prev_di)
        if prev_di != st["from"] and prev_key in self.rows:
            try:
                self.rows[prev_key].configure(border_width=0)
            except Exception:
                pass
        new_key = (gi, target_di)
        if target_di != st["from"] and new_key in self.rows:
            try:
                self.rows[new_key].configure(border_width=2,
                                             border_color=("#1f6feb", "#58a6ff"))
            except Exception:
                pass
        st["target"] = target_vp
        st["target_di"] = target_di

    def _move_cond_visually(self, gi: int, from_idx: int, target_idx: int):
        """重排 group gi 內所有 cond row 的 pack 順序為 [..., target_idx 位置含 from_idx, ...]。

        不動 self.groups（data）；只用 pack_forget + pack 重新排版。
        """
        keys = sorted([k for k in self.rows if k[0] == gi], key=lambda k: k[1])
        if not keys:
            return
        n = len(keys)
        if not (0 <= from_idx < n and 0 <= target_idx < n):
            return
        order = list(range(n))
        moved = order.pop(from_idx)
        order.insert(target_idx, moved)
        for ii in order:
            row = self.rows.get((gi, ii))
            if row is None:
                continue
            try:
                row.pack_forget()
                row.pack(fill="x", pady=1)
            except Exception:
                pass

    def _on_cond_drag_release(self, gi: int):
        st = self._cond_drag_state
        if not st or st["gi"] != gi:
            return
        from_idx = st["from"]
        to_idx = st.get("target", from_idx)
        DragGhost.destroy(st.get("ghost"))
        self._cond_drag_state = None
        for (g, _i), row in self.rows.items():
            if g != gi:
                continue
            try:
                row.configure(border_width=0, fg_color="transparent")
            except Exception:
                pass
        if from_idx != to_idx:
            self._reorder_cond(gi, from_idx, to_idx)
            self._fire_change()

    def _find_row_target_idx(self, gi: int, py: int):
        """回傳 (visual_position, data_index) tuple。

        visual_position：游標所在 row 在 y 排序後的 index (0..n-1)。
        data_index：對應 row 的 data index（用於查 self.rows[(gi, di)]）。

        用 visual_position 比較 prev/target 可避免「換位後 row 物理位置變 → 同 y 命中
        不同 data_index」造成的震盪。
        """
        cands = []
        for (g, i), row in self.rows.items():
            if g != gi:
                continue
            try:
                top = row.winfo_rooty()
                h = row.winfo_height()
            except Exception:
                continue
            if h <= 0:
                continue
            cands.append((i, top, top + h))
        if not cands:
            return None
        cands.sort(key=lambda x: x[1])
        for vp, (di, _t, b) in enumerate(cands):
            if py < b:
                return (vp, di)
        last_di = cands[-1][0]
        return (len(cands) - 1, last_di)

    def _reorder_cond(self, gi: int, from_idx: int, to_idx: int):
        if self.model.reorder_dep(gi, from_idx, to_idx):
            self._rebuild_groups_ui()

    # ---- group drag ----
    def _on_group_drag_start(self, gi: int):
        self._group_drag_state = {
            "from": gi, "target": gi, "target_gi": gi,
            "ghost": None, "pending_text": f"\u2261 Group {gi + 1}",
        }
        if 0 <= gi < len(self.group_frames):
            try:
                self.group_frames[gi]["frame"].configure(fg_color=("#cfe0ff", "#3a4a6a"))
            except Exception:
                pass

    def _on_group_drag_motion(self, event):
        st = self._group_drag_state
        if not st:
            return
        if st["ghost"] is None and st.get("pending_text"):
            st["ghost"] = DragGhost.create(self, st["pending_text"], bg=self.theme["text"][0])
            st["pending_text"] = None
        DragGhost.move(st["ghost"], event.x_root, event.y_root)
        result = self._find_group_target_idx(event.y_root)
        if result is None:
            return
        target_vp, target_gi = result
        prev_vp = st.get("target", st["from"])
        if target_vp == prev_vp:
            return
        # 即時換位視覺效果（不動 data）
        self._move_group_visually(st["from"], target_vp)
        prev_gi = st.get("target_gi", st["from"])
        if prev_gi != st["from"] and 0 <= prev_gi < len(self.group_frames):
            try:
                self.group_frames[prev_gi]["frame"].configure(
                    border_width=1, border_color=self.theme["border"])
            except Exception:
                pass
        if target_gi != st["from"] and 0 <= target_gi < len(self.group_frames):
            try:
                self.group_frames[target_gi]["frame"].configure(
                    border_width=2, border_color=("#1f6feb", "#58a6ff"))
            except Exception:
                pass
        st["target"] = target_vp
        st["target_gi"] = target_gi

    def _move_group_visually(self, from_idx: int, target_idx: int):
        """重排所有 group frame 的 pack 順序（不動 self.groups data）。"""
        n = len(self.group_frames)
        if not (0 <= from_idx < n and 0 <= target_idx < n):
            return
        order = list(range(n))
        moved = order.pop(from_idx)
        order.insert(target_idx, moved)
        for gi in order:
            try:
                frame = self.group_frames[gi]["frame"]
                frame.pack_forget()
                frame.pack(fill="x", pady=S_XS, padx=(S_LG, 0))
            except Exception:
                pass

    def _on_group_drag_release(self):
        st = self._group_drag_state
        if not st:
            return
        from_idx = st["from"]
        to_idx = st.get("target", from_idx)
        DragGhost.destroy(st.get("ghost"))
        self._group_drag_state = None
        for gf in self.group_frames:
            try:
                gf["frame"].configure(border_width=1,
                                      border_color=self.theme["border"],
                                      fg_color=("gray96", "gray18"))
            except Exception:
                pass
        if from_idx != to_idx:
            self._reorder_groups(from_idx, to_idx)
            self._fire_change()

    def _find_group_target_idx(self, py: int):
        """回傳 (visual_position, group_index) tuple。

        visual_position：游標所在 frame 在 y 排序後的 index (0..n-1)。
        group_index：對應 group 的 data index（self.group_frames 內的位置）。

        以 visual_position 比較 prev/target 避免換位後的震盪。
        """
        cands = []
        for gi, gf in enumerate(self.group_frames):
            try:
                top = gf["frame"].winfo_rooty()
                h = gf["frame"].winfo_height()
            except Exception:
                continue
            if h <= 0:
                continue
            cands.append((gi, top, top + h))
        if not cands:
            return None
        cands.sort(key=lambda x: x[1])
        for vp, (gi, _t, b) in enumerate(cands):
            if py < b:
                return (vp, gi)
        return (len(cands) - 1, cands[-1][0])

    def _reorder_groups(self, from_idx: int, to_idx: int):
        if self.model.reorder_groups(from_idx, to_idx):
            self._rebuild_groups_ui()

    # ---- getters for RailEditorFrame.get_rail() ----
    def get_groups(self) -> list[list[str]]:
        return self.model.to_groups()

    def get_inv_groups(self) -> list[list[bool]]:
        return self.model.to_inv_groups()

    def get_use_groups(self) -> list[list[str]]:
        return self.model.to_use_groups()

    def get_take_groups(self) -> list[list[dict | None]]:
        return self.model.to_take_groups()

    def get_group_inv(self) -> list[bool]:
        """每個非空 group 的整組反相旗標，與 get_groups() 同序。"""
        return self.model.to_group_inv()

    def get_group_intra_op(self) -> list[str]:
        """每個非空 group 的區塊內運算，與 get_groups() 同序。"""
        return self.model.to_group_intra_op()

    def get_inv_flat(self) -> dict[str, bool]:
        return self.model.to_inv_flat()

    def get_use_flat(self) -> dict[str, str]:
        return self.model.to_use_flat()

    def get_flat_deps(self) -> list[str]:
        return self.model.to_flat_deps()
