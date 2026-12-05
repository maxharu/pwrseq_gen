import threading
import tkinter as tk
from typing import Any, Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageTk

from core.timing_models import norm_hscale
from gui.theme import *


class PreviewPanel(ctk.CTkFrame):
    """右側預覽：Verilog / C 文字，或 Schemdraw 時序圖（PNG）。"""

    def __init__(
        self,
        master,
        on_lang_change: Optional[Callable[[], None]] = None,
        on_font_size_change: Optional[Callable[[int], None]] = None,
        on_schemdraw_refresh: Optional[Callable[[], None]] = None,
        on_schemdraw_select_nodes: Optional[Callable[[], None]] = None,
        on_timing_globals_changed: Optional[Callable[[], None]] = None,
        tooltip_fn: Optional[Callable[[Any, str], None]] = None,
        initial_font_size: Optional[int] = None,
        **kwargs,
    ):
        super().__init__(master, **kwargs)
        self.on_lang_change = on_lang_change
        self.on_font_size_change = on_font_size_change
        self.on_schemdraw_refresh = on_schemdraw_refresh
        self.on_schemdraw_select_nodes = on_schemdraw_select_nodes
        self.on_timing_globals_changed = on_timing_globals_changed
        self.tooltip_fn = tooltip_fn
        if initial_font_size in PREVIEW_FONT_SIZES:
            self._font_size = initial_font_size
        else:
            self._font_size = PREVIEW_FONT_SIZE_DEFAULT
        self._schemdraw_source: Optional[Image.Image] = None
        self._schemdraw_zoom: float | None = None
        self._schemdraw_configure_after: Optional[str] = None
        self._schemdraw_display_after: Optional[str] = None
        self._schemdraw_display_gen = 0
        self._canvas_tk_image: Optional[ImageTk.PhotoImage] = None
        self._canvas_image_id: int | None = None
        self._build_ui()

    def _build_ui(self):
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=S_SM, pady=(S_SM, 0))
        self._title = ctk.CTkLabel(header, text="Verilog Preview", font=FONT_SECTION)
        self._title.pack(side="left")
        self._lang_var = tk.StringVar(value="Verilog")
        self._lang_menu = ctk.CTkOptionMenu(
            header, values=list(PREVIEW_LANGS), variable=self._lang_var, width=100,
            command=self._on_lang_selected,
        )
        self._lang_menu.pack(side="left", padx=(S_SM, 0))
        self._timing_opts = ctk.CTkFrame(header, fg_color="transparent")
        ctk.CTkLabel(self._timing_opts, text="Steps:", font=FONT_HINT).pack(side="left", padx=(0, S_XS))
        self._wd_steps_var = tk.StringVar(value="50")
        self._wd_steps_entry = ctk.CTkEntry(
            self._timing_opts, textvariable=self._wd_steps_var, width=56, height=28,
        )
        self._wd_steps_entry.pack(side="left", padx=(0, S_SM))
        ctk.CTkLabel(self._timing_opts, text="hscale:", font=FONT_HINT).pack(side="left", padx=(0, S_XS))
        self._wd_hscale_var = tk.StringVar(value="1")
        self._wd_hscale_entry = ctk.CTkEntry(
            self._timing_opts, textvariable=self._wd_hscale_var, width=40, height=28,
        )
        self._wd_hscale_entry.pack(side="left")
        for w in (self._wd_steps_entry, self._wd_hscale_entry):
            w.bind("<FocusOut>", self._on_timing_globals_changed, add="+")
            w.bind("<Return>", self._on_timing_globals_changed, add="+")
        if self.tooltip_fn:
            self.tooltip_fn(self._wd_steps_entry, "Timing simulation length (saved with project)")
            self.tooltip_fn(self._wd_hscale_entry, "Timing diagram horizontal scale per step (default 1)")
        self._refresh_btn = ctk.CTkButton(
            header, text="Refresh", width=72, command=self._on_schemdraw_refresh,
        )
        self._nodes_btn = ctk.CTkButton(
            header, text="Nodes…", width=72, command=self._on_schemdraw_nodes,
        )
        self._size_frame = ctk.CTkFrame(header, fg_color="transparent")
        self._size_frame.pack(side="left", padx=(S_SM, 0))
        ctk.CTkLabel(self._size_frame, text="Font", font=FONT_HINT).pack(side="left", padx=(0, S_XS))
        self._font_size_var = tk.StringVar(value=str(self._font_size))
        self._font_menu = ctk.CTkOptionMenu(
            self._size_frame,
            values=[str(s) for s in PREVIEW_FONT_SIZES],
            variable=self._font_size_var,
            width=60,
            command=self._on_font_size_selected,
        )
        self._font_menu.pack(side="left")
        self._status = ctk.CTkLabel(header, text="", font=FONT_HINT, text_color="gray")
        self._status.pack(side="right")
        self._zoom_bar = ctk.CTkFrame(self, fg_color="transparent")
        ctk.CTkLabel(self._zoom_bar, text="Zoom", font=FONT_HINT).pack(side="left", padx=(0, S_XS))
        ctk.CTkButton(
            self._zoom_bar, text="−", width=28, command=self._schemdraw_zoom_out,
        ).pack(side="left", padx=(0, S_XS))
        self._zoom_label = ctk.CTkLabel(self._zoom_bar, text="Fit", width=52, font=FONT_HINT)
        self._zoom_label.pack(side="left", padx=(0, S_XS))
        ctk.CTkButton(
            self._zoom_bar, text="+", width=28, command=self._schemdraw_zoom_in,
        ).pack(side="left", padx=(0, S_XS))
        ctk.CTkButton(
            self._zoom_bar, text="Fit", width=40, command=self._schemdraw_zoom_fit,
        ).pack(side="left", padx=(0, S_SM))
        ctk.CTkLabel(
            self._zoom_bar,
            text="拖曳平移 · 滾輪垂直 · Shift+滾輪水平 · Ctrl+滾輪縮放",
            font=FONT_HINT,
            text_color=("gray40", "gray60"),
        ).pack(side="left")
        self._text = ctk.CTkTextbox(self, font=_preview_font(self._font_size), wrap="none",
                                    activate_scrollbars=True)
        self._text.pack(fill="both", expand=True, padx=S_SM, pady=(S_XS, S_SM))
        self._text.configure(state="disabled")
        self._bind_preview_text_events()
        self._img_viewport = ctk.CTkFrame(self, fg_color="transparent")
        self._img_viewport.grid_columnconfigure(0, weight=1)
        self._img_viewport.grid_rowconfigure(0, weight=1)
        canvas_bg = _resolve_canvas_bg(self)
        self._img_canvas = tk.Canvas(
            self._img_viewport,
            highlightthickness=0,
            borderwidth=0,
            bg=canvas_bg,
            cursor="fleur",
        )
        self._img_canvas.grid(row=0, column=0, sticky="nsew")
        self._img_vbar = ctk.CTkScrollbar(
            self._img_viewport, orientation="vertical", command=self._img_canvas.yview,
        )
        self._img_vbar.grid(row=0, column=1, sticky="ns")
        self._img_hbar = ctk.CTkScrollbar(
            self._img_viewport, orientation="horizontal", command=self._img_canvas.xview,
        )
        self._img_hbar.grid(row=1, column=0, sticky="ew")
        self._img_canvas.configure(
            xscrollcommand=self._img_hbar.set,
            yscrollcommand=self._img_vbar.set,
        )
        self._schemdraw_show_canvas_hint("Nodes… to choose lanes, then Refresh.")
        self._bind_schemdraw_viewport_events()
        self._img_viewport.bind("<Configure>", self._on_schemdraw_area_configure)
        self._last_code = ""
        self._update_view_mode()

    def _preview_textbox(self) -> tk.Text:
        return self._text._textbox

    def _bind_preview_text_events(self) -> None:
        for widget in (self._text, self._preview_textbox()):
            widget.bind("<MouseWheel>", self._on_preview_text_wheel, add="+")
            widget.bind("<Shift-MouseWheel>", self._on_preview_text_wheel_shift, add="+")
            widget.bind("<Button-4>", self._on_preview_text_wheel_linux, add="+")
            widget.bind("<Button-5>", self._on_preview_text_wheel_linux, add="+")

    def _preview_font_step(self, direction: int) -> None:
        if self.get_lang() == "Schemdraw":
            return
        sizes = PREVIEW_FONT_SIZES
        try:
            idx = sizes.index(self._font_size)
        except ValueError:
            idx = sizes.index(PREVIEW_FONT_SIZE_DEFAULT)
        new_idx = max(0, min(len(sizes) - 1, idx + direction))
        if new_idx != idx:
            self.set_font_size(sizes[new_idx])

    def _on_preview_text_wheel(self, event) -> str | None:
        if self.get_lang() == "Schemdraw":
            return None
        if event.state & 0x0004:
            if event.delta > 0:
                self._preview_font_step(1)
            elif event.delta < 0:
                self._preview_font_step(-1)
            return "break"
        try:
            self._preview_textbox().yview_scroll(
                int(-PREVIEW_SCROLL_UNITS_Y * (event.delta / 120)), "units",
            )
        except Exception:
            pass
        return "break"

    def _on_preview_text_wheel_shift(self, event) -> str | None:
        if self.get_lang() == "Schemdraw":
            return None
        try:
            self._preview_textbox().xview_scroll(
                int(-PREVIEW_SCROLL_UNITS_X * (event.delta / 120)), "units",
            )
        except Exception:
            pass
        return "break"

    def _on_preview_text_wheel_linux(self, event) -> str | None:
        if self.get_lang() == "Schemdraw":
            return None
        tb = self._preview_textbox()
        if event.state & 0x0004:
            if event.num == 4:
                self._preview_font_step(1)
            elif event.num == 5:
                self._preview_font_step(-1)
            return "break"
        try:
            if event.state & 0x0001:
                if event.num == 4:
                    tb.xview_scroll(-PREVIEW_SCROLL_UNITS_X, "units")
                elif event.num == 5:
                    tb.xview_scroll(PREVIEW_SCROLL_UNITS_X, "units")
            elif event.num == 4:
                tb.yview_scroll(-PREVIEW_SCROLL_UNITS_Y, "units")
            elif event.num == 5:
                tb.yview_scroll(PREVIEW_SCROLL_UNITS_Y, "units")
        except Exception:
            pass
        return "break"

    def _schemdraw_show_canvas_hint(self, text: str) -> None:
        self._canvas_tk_image = None
        self._canvas_image_id = None
        self._img_canvas.delete("all")
        self._img_canvas.configure(scrollregion=(0, 0, 1, 1))
        self._img_canvas.create_text(
            12, 12,
            anchor="nw",
            text=text,
            fill="#888888",
            width=max(self._img_canvas.winfo_width() - 24, 200),
            tags=("hint",),
        )

    def _bind_schemdraw_viewport_events(self) -> None:
        self._img_canvas.bind("<MouseWheel>", self._on_schemdraw_wheel, add="+")
        self._img_canvas.bind("<Shift-MouseWheel>", self._on_schemdraw_wheel_shift, add="+")
        self._img_canvas.bind("<Button-4>", self._on_schemdraw_wheel_linux, add="+")
        self._img_canvas.bind("<Button-5>", self._on_schemdraw_wheel_linux, add="+")
        self._img_canvas.bind("<ButtonPress-1>", self._on_schemdraw_pan_start, add="+")
        self._img_canvas.bind("<B1-Motion>", self._on_schemdraw_pan_move, add="+")

    def _on_schemdraw_pan_start(self, event) -> None:
        if self._schemdraw_source is None:
            return
        self._img_canvas.scan_mark(event.x, event.y)

    def _on_schemdraw_pan_move(self, event) -> None:
        if self._schemdraw_source is None:
            return
        self._img_canvas.scan_dragto(event.x, event.y, gain=1)

    def _save_canvas_view(self) -> tuple[tuple[float, float], tuple[float, float]]:
        try:
            return self._img_canvas.xview(), self._img_canvas.yview()
        except Exception:
            return (0.0, 1.0), (0.0, 1.0)

    def _restore_canvas_view(self, views: tuple[tuple[float, float], tuple[float, float]]) -> None:
        try:
            xview, yview = views
            self._img_canvas.xview_moveto(xview[0])
            self._img_canvas.yview_moveto(yview[0])
        except Exception:
            pass

    def _on_schemdraw_wheel(self, event) -> str | None:
        if self.get_lang() != "Schemdraw" or self._schemdraw_source is None:
            return None
        if event.state & 0x0004:
            if event.delta > 0:
                self._schemdraw_zoom_step(1)
            elif event.delta < 0:
                self._schemdraw_zoom_step(-1)
            return "break"
        try:
            self._img_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass
        return "break"

    def _on_schemdraw_wheel_shift(self, event) -> str | None:
        if self.get_lang() != "Schemdraw" or self._schemdraw_source is None:
            return None
        try:
            self._img_canvas.xview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass
        return "break"

    def _on_schemdraw_wheel_linux(self, event) -> str | None:
        if self.get_lang() != "Schemdraw" or self._schemdraw_source is None:
            return None
        if event.state & 0x0004:
            if event.num == 4:
                self._schemdraw_zoom_step(1)
            elif event.num == 5:
                self._schemdraw_zoom_step(-1)
            return "break"
        try:
            if event.state & 0x0001:
                if event.num == 4:
                    self._img_canvas.xview_scroll(-1, "units")
                elif event.num == 5:
                    self._img_canvas.xview_scroll(1, "units")
            elif event.num == 4:
                self._img_canvas.yview_scroll(-1, "units")
            elif event.num == 5:
                self._img_canvas.yview_scroll(1, "units")
        except Exception:
            pass
        return "break"

    def _on_schemdraw_area_configure(self, _event=None) -> None:
        if self._schemdraw_source is None or self._schemdraw_zoom is not None:
            return
        if self._schemdraw_configure_after is not None:
            try:
                self.after_cancel(self._schemdraw_configure_after)
            except Exception:
                pass
        self._schemdraw_configure_after = self.after(120, self._schemdraw_configure_refresh)

    def _schemdraw_configure_refresh(self) -> None:
        self._schemdraw_configure_after = None
        if self._schemdraw_source is not None and self._schemdraw_zoom is None:
            self._refresh_schemdraw_display()

    def _schemdraw_viewport_width(self) -> int:
        return max(self._img_canvas.winfo_width() - 8, 280)

    def _schemdraw_effective_zoom(self) -> float:
        if self._schemdraw_source is None:
            return 1.0
        src_w, _ = self._schemdraw_source.size
        if self._schemdraw_zoom is None:
            max_w = self._schemdraw_viewport_width()
            return min(1.0, max_w / src_w) if src_w > max_w else 1.0
        return self._schemdraw_zoom

    def _schemdraw_display_size(self) -> tuple[int, int]:
        if self._schemdraw_source is None:
            return 0, 0
        src_w, src_h = self._schemdraw_source.size
        zoom = self._schemdraw_effective_zoom()
        return max(1, int(src_w * zoom)), max(1, int(src_h * zoom))

    def _schemdraw_zoom_label_text(self) -> str:
        if self._schemdraw_source is None:
            return "—"
        if self._schemdraw_zoom is None:
            return "Fit"
        return f"{int(round(self._schemdraw_effective_zoom() * 100))}%"

    def _schemdraw_zoom_step(self, direction: int) -> None:
        if self._schemdraw_source is None:
            return
        current = self._schemdraw_effective_zoom()
        factor = SCHEMDRAW_ZOOM_STEP if direction > 0 else 1.0 / SCHEMDRAW_ZOOM_STEP
        self._schemdraw_zoom = max(
            SCHEMDRAW_ZOOM_MIN,
            min(SCHEMDRAW_ZOOM_MAX, current * factor),
        )
        self._schedule_schemdraw_display_refresh()

    def _schemdraw_zoom_in(self) -> None:
        self._schemdraw_zoom_step(1)

    def _schemdraw_zoom_out(self) -> None:
        self._schemdraw_zoom_step(-1)

    def _schemdraw_zoom_fit(self) -> None:
        self._schemdraw_zoom = None
        self._refresh_schemdraw_display(immediate=True)

    def _schedule_schemdraw_display_refresh(self) -> None:
        if self._schemdraw_display_after is not None:
            try:
                self.after_cancel(self._schemdraw_display_after)
            except Exception:
                pass
        self._schemdraw_display_after = self.after(
            SCHEMDRAW_ZOOM_DEBOUNCE_MS,
            self._run_schemdraw_display_refresh,
        )

    def _run_schemdraw_display_refresh(self) -> None:
        self._schemdraw_display_after = None
        self._refresh_schemdraw_display(immediate=False)

    def _refresh_schemdraw_display(self, *, immediate: bool = False) -> None:
        if self._schemdraw_source is None:
            return
        dw, dh = self._schemdraw_display_size()
        src = self._schemdraw_source
        if immediate:
            self._apply_schemdraw_scaled(
                src.resize((dw, dh), Image.Resampling.BILINEAR),
            )
            return
        self._schemdraw_display_gen += 1
        gen = self._schemdraw_display_gen

        def worker() -> None:
            scaled = src.resize((dw, dh), Image.Resampling.BILINEAR)
            self.after(0, lambda: self._apply_schemdraw_scaled(scaled, gen=gen))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_schemdraw_scaled(
        self,
        scaled: Image.Image,
        *,
        gen: int | None = None,
    ) -> None:
        if gen is not None and gen != self._schemdraw_display_gen:
            return
        if self._schemdraw_source is None:
            return
        views = self._save_canvas_view()
        dw, dh = scaled.size
        self._canvas_tk_image = ImageTk.PhotoImage(scaled)
        self._img_canvas.delete("all")
        self._canvas_image_id = self._img_canvas.create_image(
            0, 0, anchor="nw", image=self._canvas_tk_image,
        )
        self._img_canvas.configure(scrollregion=(0, 0, dw, dh))
        self._restore_canvas_view(views)
        self._zoom_label.configure(text=self._schemdraw_zoom_label_text())

    def _on_schemdraw_nodes(self):
        if self.on_schemdraw_select_nodes:
            self.on_schemdraw_select_nodes()

    def _on_schemdraw_refresh(self):
        if self.on_schemdraw_refresh:
            self.on_schemdraw_refresh()

    def _on_timing_globals_changed(self, _event=None) -> None:
        steps, hscale = self.get_timing_globals()
        self.set_timing_globals(steps, hscale)
        if self.on_timing_globals_changed:
            self.on_timing_globals_changed()

    def get_timing_globals(self) -> tuple[int, int]:
        try:
            steps = max(10, int(self._wd_steps_var.get().strip()))
        except (ValueError, tk.TclError):
            steps = 50
        try:
            hscale = norm_hscale(int(self._wd_hscale_var.get().strip()))
        except (ValueError, tk.TclError):
            hscale = 1
        return steps, hscale

    def set_timing_globals(self, steps: int, hscale: int) -> None:
        self._wd_steps_var.set(str(steps))
        self._wd_hscale_var.set(str(hscale))

    def _update_view_mode(self):
        is_sd = self.get_lang() == "Schemdraw"
        if is_sd:
            self._text.pack_forget()
            self._zoom_bar.pack(fill="x", padx=S_SM, pady=(0, S_XS))
            self._img_viewport.pack(fill="both", expand=True, padx=S_SM, pady=(0, S_SM))
            self._size_frame.pack_forget()
            self._timing_opts.pack(side="left", padx=(S_SM, 0))
            self._nodes_btn.pack(side="left", padx=(S_SM, 0))
            self._refresh_btn.pack(side="left", padx=(S_XS, 0))
        else:
            self._img_viewport.pack_forget()
            self._zoom_bar.pack_forget()
            self._refresh_btn.pack_forget()
            self._nodes_btn.pack_forget()
            self._timing_opts.pack_forget()
            self._size_frame.pack(side="left", padx=(S_SM, 0))
            self._text.pack(fill="both", expand=True, padx=S_SM, pady=(S_XS, S_SM))

    def _on_lang_selected(self, _value: str):
        self._last_code = ""
        self._update_title()
        self._update_view_mode()
        if self.on_lang_change:
            self.on_lang_change()

    def _on_font_size_selected(self, value: str):
        try:
            size = int(value)
        except ValueError:
            return
        if size not in PREVIEW_FONT_SIZES:
            return
        self.set_font_size(size)

    def set_font_size(self, size: int):
        if size not in PREVIEW_FONT_SIZES:
            size = PREVIEW_FONT_SIZE_DEFAULT
        self._font_size = size
        self._font_size_var.set(str(size))
        self._text.configure(font=_preview_font(size))
        if self.on_font_size_change:
            self.on_font_size_change(size)

    def get_font_size(self) -> int:
        return self._font_size

    def _update_title(self):
        lang = self.get_lang()
        self._title.configure(text=f"{lang} Preview")

    def get_lang(self) -> str:
        v = self._lang_var.get()
        return v if v in PREVIEW_LANGS else "Verilog"

    def _set_text(self, content: str):
        if content == self._last_code:
            return
        tb = self._text._textbox
        yfrac, xfrac = tb.yview()[0], tb.xview()[0]
        self._text.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("1.0", content)
        try:
            tb.yview_moveto(yfrac)
            tb.xview_moveto(xfrac)
        except Exception:
            pass
        self._text.configure(state="disabled")
        self._last_code = content

    def set_code(self, code: str, status: str = ""):
        self._update_title()
        self._set_text(code)
        self._status.configure(text=status, text_color="gray")

    def set_verilog(self, code: str, status: str = ""):
        """相容舊呼叫；等同 set_code。"""
        self.set_code(code, status=status)

    def set_error(self, msg: str):
        self._update_title()
        self._last_code = ""
        if self.get_lang() == "Schemdraw":
            self.set_schemdraw_error(msg)
            return
        self._set_text(f"// 無法預覽：\n// {msg}")
        self._status.configure(text="error", text_color=("#cf222e", "#ff7b72"))

    def set_schemdraw_status(self, msg: str) -> None:
        self._status.configure(text=msg, text_color=("gray40", "gray60"))

    def set_schemdraw_error(self, msg: str) -> None:
        self._schemdraw_source = None
        self._schemdraw_zoom = None
        self._schemdraw_show_canvas_hint(f"無法預覽：\n{msg}")
        self._zoom_label.configure(text="—")
        self._status.configure(text="error", text_color=("#cf222e", "#ff7b72"))

    def set_schemdraw_image(self, image: Image.Image, status: str = "") -> None:
        self._update_title()
        self._schemdraw_source = image.copy()
        self._refresh_schemdraw_display(immediate=True)
        self._status.configure(text=status, text_color="gray")
