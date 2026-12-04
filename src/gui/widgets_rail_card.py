from typing import Callable, Optional

import customtkinter as ctk

from core.config_edit import vector_shape_label
from core.config_models import PowerRail
from gui.theme import *
from gui.widgets_editor import RailEditorFrame
from gui.widgets_vector_helpers import _node_base_of


class CollapsibleRailFrame(ctk.CTkFrame):
    """Accordion wrapper：可點擊 header + 可摺疊 RailEditorFrame（節點 = N 個 bit rails）。"""

    def __init__(self, master, rails,
                 get_all_rails: Callable[[], list[PowerRail]],
                 get_pulses: Callable[[], list[str]],
                 on_apply: Optional[Callable[[], None]] = None,
                 expanded: bool = False,
                 get_parameters: Optional[Callable[[], list]] = None,
                 get_dimensions: Optional[Callable[[], list]] = None,
                 **kwargs):
        super().__init__(master, **kwargs)
        self.rails = list(rails)
        self._expanded = expanded
        self._get_all_rails = get_all_rails
        self._get_pulses = get_pulses
        self._get_parameters = get_parameters
        self._get_dimensions = get_dimensions
        self._on_apply = on_apply
        self.editor: Optional[RailEditorFrame] = None

        self._header = ctk.CTkFrame(self, fg_color=("gray86", "gray23"), corner_radius=6)
        self._header.pack(fill="x")
        self._header.bind("<Button-1>", lambda _: self.toggle())

        self._arrow = ctk.CTkLabel(self._header, text="", width=20, font=FONT_BODY)
        self._arrow.pack(side="left", padx=(S_SM, S_XS))
        self._arrow.bind("<Button-1>", lambda _: self.toggle())

        self._name_label = ctk.CTkLabel(self._header, text="", font=FONT_TITLE, anchor="w")
        self._name_label.pack(side="left", padx=(0, S_SM), pady=S_SM)
        self._name_label.bind("<Button-1>", lambda _: self.toggle())

        self._chips_holder = ctk.CTkFrame(self._header, fg_color="transparent")
        self._chips_holder.pack(side="left", fill="x", expand=True, padx=(0, S_SM))
        self._chips_holder.bind("<Button-1>", lambda _: self.toggle())

        self._body = ctk.CTkFrame(self, fg_color="transparent")

        self._refresh_header()
        self._update_ui()

    # ---- node identity ----
    def base_name(self) -> str:
        if self.editor is not None:
            return self.editor.base_name()
        base, _ = _node_base_of(self.rails)
        return base

    def is_vector(self) -> bool:
        if self.editor is not None:
            return self.editor.is_vector()
        return self.rails[0].group_base is not None

    def width_n(self) -> int:
        return len(self.rails)

    def _head(self) -> PowerRail:
        return self.rails[0]

    def _refresh_header(self):
        base, is_vec = _node_base_of(self.rails)
        head = self._head()
        self._name_label.configure(text=base)
        for w in self._chips_holder.winfo_children():
            w.destroy()
        type_label = SEQ_TYPE_LABELS.get(head.seq_type, head.seq_type)
        pill = make_pill(self._chips_holder, type_label, head.seq_type)
        pill.pack(side="left", padx=(0, S_SM))
        pill.bind("<Button-1>", lambda _: self.toggle())
        if is_vec:
            params = self._get_parameters() if self._get_parameters else []
            marker = make_chip(self._chips_holder, vector_shape_label(self.rails, params),
                               fg=COND_THEME["force"]["text"])
            marker.pack(side="left", padx=(0, S_SM))
            marker.bind("<Button-1>", lambda _: self.toggle())
        chips: list[tuple[str, str | None, str | None]] = []
        if head.seq_type == "input":
            if getattr(head, "deb_enable", False):
                chips.append(("Deb:ON", None, None))
                chips.append((f"HI:{getattr(head, 'deb_cycle_hi', 2)}", None, None))
                chips.append((f"LO:{getattr(head, 'deb_cycle_lo', 2)}", None, None))
                chips.append((f"INIT:{getattr(head, 'deb_init', 0)}", None, None))
            else:
                chips.append(("Deb:OFF", ("gray40", "gray60"), None))
        else:
            chips.append((f"HI:{head.cycle_hi}", COND_THEME["hi"]["text"], None))
            chips.append((f"LO:{head.cycle_lo}", COND_THEME["lo"]["text"], None))
            chips.append((f"F:{head.cycle_force}", COND_THEME["force"]["text"], None))
            chips.append((f"INIT:{getattr(head, 'init', 0)}", None, None))
            if getattr(head, "force_val", 0) == 1:
                chips.append(("FORCE:1", COND_THEME["force"]["text"], None))
        for text, fg, bg in chips:
            c = make_chip(self._chips_holder, text, fg=fg, bg=bg)
            c.pack(side="left", padx=(0, S_XS))
            c.bind("<Button-1>", lambda _: self.toggle())

    def _ensure_body(self):
        if self.editor is not None:
            return
        self.editor = RailEditorFrame(
            self._body, self.rails,
            get_all_rails=self._get_all_rails,
            get_pulses=self._get_pulses,
            on_apply=self._on_apply,
            get_parameters=self._get_parameters,
            get_dimensions=self._get_dimensions,
        )
        self.editor.pack(fill="x", padx=S_SM, pady=(S_SM, 0))

    def update_summary(self):
        self._refresh_header()

    def _update_ui(self):
        self._arrow.configure(text="\u25BC" if self._expanded else "\u25B6")
        if self._expanded:
            self._ensure_body()
            self._body.pack(fill="x", pady=(0, S_SM))
        else:
            self._body.pack_forget()

    def toggle(self):
        self._expanded = not self._expanded
        self._update_ui()

    def expand(self):
        if not self._expanded:
            self._expanded = True
            self._update_ui()

    def collapse(self):
        if self._expanded:
            self._expanded = False
            self._update_ui()

    def get_rails(self) -> list[PowerRail]:
        if self.editor is not None:
            self.rails = self.editor.get_rails()
        return self.rails
