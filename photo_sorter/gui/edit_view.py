"""Edit screen: Lightroom-style develop sliders, Auto tone / Auto WB, crop and straighten.

Edits are non-destructive: they're stored with the photo's decisions and applied
when you save JPEGs (Ctrl+J, Export). RAW files are developed from the sensor data.

Decoding and rendering happen on one background thread. While a slider moves, a
~900 px proxy is rendered (tens of ms); when it stops, the full preview follows.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from dataclasses import fields
from tkinter import ttk
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageTk

from ..core import develop as dv
from ..core.library import FLAG_PICK, FLAG_REJECT, Photo
from . import theme as T
from .images import save_edit_thumb
from .theme import px
from .viewer import Filmstrip
from .widgets import EditSlider, Histogram, IconButton

WORK_DIM = 1800  # long edge of the image kept in memory while editing
FAST_DIM = 900  # proxy rendered while a slider is being dragged
GEOMETRY_KEYS = ("crop", "rotate", "flip", "straighten", "aspect")
# What Copy / Paste / Sync carry over: everything except the crop and rotation, which belong to one photo.
PASTE_KEYS = [f.name for f in fields(dv.EditSettings) if f.name not in GEOMETRY_KEYS]
HANDLE = 10  # crop handle grab distance (px, unscaled)


class _Renderer:
    """Background thread: decodes the photo being edited and renders the latest settings (older requests drop)."""

    def __init__(self):
        self.out: "queue.Queue[tuple]" = queue.Queue()
        self._cv = threading.Condition()
        self._load = None
        self._render = None
        threading.Thread(target=self._run, name="develop", daemon=True).start()

    def load(self, token: int, photo: Photo) -> None:
        with self._cv:
            self._load = (token, photo)
            self._render = None
            self._cv.notify()

    def render(self, job: tuple) -> None:
        with self._cv:
            self._render = job
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._load is None and self._render is None:
                    self._cv.wait()
                job, kind = (self._load, "load") if self._load is not None else (self._render, "render")
                if kind == "load":
                    self._load = None
                else:
                    self._render = None
            try:
                if kind == "load":
                    token, photo = job
                    src, err = dv.load_photo_source(photo, WORK_DIM)
                    before = dv.develop(src, dv.EditSettings(), crop=False) if src is not None else None
                    self.out.put(("loaded", token, src, before, err))
                else:
                    token, seq, src, s, crop_mode = job
                    rgb = dv.develop(src, s, crop=not crop_mode)
                    hist = Histogram.compute(rgb)
                    self.out.put(("rendered", token, seq, rgb, hist, crop_mode))
            except Exception as e:  # noqa: BLE001 - never let the thread die
                self.out.put(("error", job[0], f"{type(e).__name__}: {e}"))


class EditView(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=T.BG)
        self.app = app
        self.photo: Optional[Photo] = None
        self.order: List[Photo] = []
        self.settings = dv.EditSettings()
        self.src: Optional[dv.Source] = None
        self.src_fast: Optional[dv.Source] = None
        self.before: Optional[np.ndarray] = None
        self.rgb: Optional[np.ndarray] = None  # latest render
        self.rgb_crop_mode = False
        self.error: Optional[str] = None
        self.token = 0
        self.seq = 0
        self._shown_seq = 0
        self._full_job = None
        self._thumb_dirty = False
        self.history: List[dict] = [{}]
        self.hidx = 0
        self.show_before = False
        self.crop_mode = False
        self.clip_overlay = False
        self.crop_swap = False
        self._img_rect = (0, 0, 1, 1)
        self._drag = None
        self._last_edit: Optional[dict] = None  # settings of the photo edited before this one ("Previous")
        self._tk_img = None
        self.renderer = _Renderer()
        self.sliders: Dict[str, EditSlider] = {}

        self._build_toolbar()
        tk.Frame(self, bg=T.LINE, height=1).pack(fill="x")
        self._build_panel()
        tk.Frame(self, bg=T.LINE, width=1).pack(side="right", fill="y")
        self.center = tk.Frame(self, bg=T.GRID_BG)
        self.center.pack(side="left", fill="both", expand=True)
        self.strip = Filmstrip(self.center, app.images, on_pick=self.navigate_to)
        self.strip.pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self.center, bg=T.GRID_BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.display())
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<Double-Button-1>", self._double)
        self.canvas.bind("<Motion>", self._hover)
        self.after(20, self._poll)

    # ================================================================ building
    def _build_toolbar(self) -> None:
        bar = tk.Frame(self, bg=T.PANEL)
        bar.pack(fill="x")
        IconButton(bar, "←  Cull", lambda: self.app.switch_view("cull"), "Back to the grid (Esc)").pack(
            side="left", padx=(px(6), 0), pady=px(5))
        self.title = tk.Label(bar, text="", bg=T.PANEL, fg=T.TEXT, font=T.font("h3"))
        self.title.pack(side="left", padx=(px(10), px(4)))
        self.badge = tk.Label(bar, text="", bg=T.SURF2, fg=T.MUTE, font=T.font("tiny"), padx=px(6), pady=px(1))
        self.badge.pack(side="left", padx=px(4))
        self.sub = tk.Label(bar, text="", bg=T.PANEL, fg=T.MUTE, font=T.font("small"))
        self.sub.pack(side="left", padx=px(6))
        right = tk.Frame(bar, bg=T.PANEL)
        right.pack(side="right", padx=px(6))
        ttk.Button(right, text="Save JPG…", style="Accent.TButton", command=self.save_jpg).pack(side="right",
                                                                                               padx=(px(8), 0))
        self.btn_clip = IconButton(right, "Clipping", self.toggle_clip, "Show blown highlights (red) and crushed "
                                                                        "shadows (blue)  ·  K")
        self.btn_clip.pack(side="right")
        self.btn_crop = IconButton(right, "⛶  Crop", self.toggle_crop, "Crop and straighten  ·  R")
        self.btn_crop.pack(side="right")
        self.btn_before = IconButton(right, "◐  Before", self.toggle_before, "Show the original  ·  \\")
        self.btn_before.pack(side="right")

    def _build_panel(self) -> None:
        panel = tk.Frame(self, bg=T.PANEL, width=px(304))
        panel.pack(side="right", fill="y")
        panel.pack_propagate(False)
        top = tk.Frame(panel, bg=T.PANEL)
        top.pack(fill="x", padx=px(14), pady=(px(12), 0))
        self.hist = Histogram(top, on_clip_click=self.toggle_clip)
        self.hist.pack(fill="x")
        self.info = tk.Label(top, text="", bg=T.PANEL, fg=T.FAINT, font=T.font("tiny"), anchor="w", justify="left",
                             wraplength=px(272))
        self.info.pack(fill="x", pady=(px(4), 0))

        # --- fixed actions at the bottom
        bottom = tk.Frame(panel, bg=T.PANEL)
        bottom.pack(side="bottom", fill="x", padx=px(14), pady=(px(6), px(12)))
        tk.Frame(panel, bg=T.LINE, height=1).pack(side="bottom", fill="x")
        r1 = tk.Frame(bottom, bg=T.PANEL)
        r1.pack(fill="x")
        for text, cmd, tiptext in (("Copy", self.copy_settings, "Copy these edits (Ctrl+Shift+C)"),
                                   ("Paste", self.paste_settings, "Paste copied edits - crop and rotation are "
                                                                  "left alone (Ctrl+Shift+V)"),
                                   ("Previous", self.paste_previous, "Use the edits of the photo you edited "
                                                                     "before this one")):
            b = ttk.Button(r1, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", expand=True, fill="x", padx=(0, px(3)))
            T.tip(b, tiptext)
        r2 = tk.Frame(bottom, bg=T.PANEL)
        r2.pack(fill="x", pady=(px(4), 0))
        self.sync_btn = ttk.Button(r2, text="Sync to selected", style="Small.TButton", command=self.sync_selected)
        self.sync_btn.pack(side="left", expand=True, fill="x", padx=(0, px(3)))
        T.tip(self.sync_btn, "Apply these edits (except crop and rotation) to the other photos selected in Cull")
        ttk.Button(r2, text="Reset all", style="Small.TButton", command=self.reset_all).pack(side="left", expand=True,
                                                                                           fill="x")
        self.status = tk.Label(bottom, text="", bg=T.PANEL, fg=T.MUTE, font=T.font("tiny"), anchor="w",
                               justify="left", wraplength=px(272), height=2)
        self.status.pack(fill="x", pady=(px(6), 0))

        sf = T.ScrollFrame(panel, bg=T.PANEL)
        sf.pack(fill="both", expand=True)
        body = sf.inner

        # --- auto + treatment
        row = tk.Frame(body, bg=T.PANEL)
        row.pack(fill="x", padx=px(14), pady=(px(12), px(2)))
        b = ttk.Button(row, text="✦ Auto", style="Accent.TButton", command=self.auto_tone)
        b.pack(side="left", expand=True, fill="x")
        T.tip(b, "Lightroom-style Auto: sets exposure, contrast, highlights, shadows, whites and blacks for this "
                 "photo (A). Works from the RAW data for RAW files.")
        b = ttk.Button(row, text="Auto WB", command=self.auto_wb)
        b.pack(side="left", padx=(px(4), 0))
        T.tip(b, "Neutralise the colour cast (W)")
        self.treatment = tk.StringVar(value="color")
        T.Segmented(body, self.treatment, [("color", "Colour"), ("bw", "Black & white")], command=self._treatment,
                    bg=T.PANEL).pack(anchor="w", padx=px(14), pady=(px(8), 0))

        groups: Dict[str, List[dv.Slider]] = {}
        for sl in dv.SLIDERS:
            groups.setdefault(sl.group, []).append(sl)
        for group, sliders in groups.items():
            sec = self._section(body, group, [sl.key for sl in sliders])
            if group == "Crop":
                self._build_crop_controls(sec)
            for sl in sliders:
                w = EditSlider(sec, sl.key, sl.label, sl.lo, sl.hi, sl.step, sl.fmt, self.on_slider, tip=sl.tip)
                w.pack(fill="x")
                self.sliders[sl.key] = w
        tk.Label(body, text="Edits never change your original files. They're applied when you save JPGs "
                            "(Ctrl+J or Export).", bg=T.PANEL, fg=T.FAINT, font=T.font("tiny"), justify="left",
                 anchor="w", wraplength=px(260)).pack(fill="x", padx=px(14), pady=(px(14), px(16)))

    def _section(self, parent, title: str, keys: List[str]) -> tk.Frame:
        head = tk.Frame(parent, bg=T.PANEL)
        head.pack(fill="x", padx=px(14), pady=(px(14), px(4)))
        tk.Label(head, text=title.upper(), bg=T.PANEL, fg=T.FAINT, font=T.font("tiny"), anchor="w").pack(side="left")
        tk.Frame(head, bg=T.LINE, height=1).pack(side="left", fill="x", expand=True, padx=(px(8), px(6)), pady=px(1))
        r = tk.Label(head, text="↺", bg=T.PANEL, fg=T.FAINT, font=T.font("small"), cursor="hand2")
        r.pack(side="right")
        r.bind("<Button-1>", lambda e, k=keys, t=title: self.reset_keys(k + (["crop", "rotate", "flip", "aspect"]
                                                                          if t == "Crop" else []), t))
        r.bind("<Enter>", lambda e: r.configure(fg=T.TEXT))
        r.bind("<Leave>", lambda e: r.configure(fg=T.FAINT))
        T.tip(r, f"Reset {title.lower()}")
        body = tk.Frame(parent, bg=T.PANEL)
        body.pack(fill="x", padx=px(14))
        return body

    def _build_crop_controls(self, sec: tk.Frame) -> None:
        r = tk.Frame(sec, bg=T.PANEL)
        r.pack(fill="x", pady=(0, px(6)))
        tk.Label(r, text="Aspect", bg=T.PANEL, fg=T.MUTE, font=T.font("small")).pack(side="left")
        self.aspect = ttk.Combobox(r, state="readonly", values=list(dv.ASPECTS.keys()), width=9)
        self.aspect.set("Original")
        self.aspect.pack(side="left", padx=px(6))
        self.aspect.bind("<<ComboboxSelected>>", lambda e: self.set_aspect(self.aspect.get()))
        b = IconButton(r, "⇄", self.swap_aspect, "Swap portrait / landscape", padx=6)
        b.pack(side="left")
        r = tk.Frame(sec, bg=T.PANEL)
        r.pack(fill="x", pady=(0, px(6)))
        for text, cmd, tiptext in (("⟲", lambda: self.rotate(-1), "Rotate left"),
                                   ("⟳", lambda: self.rotate(1), "Rotate right"),
                                   ("⇋", self.flip, "Flip horizontally")):
            IconButton(r, text, cmd, tiptext, font="h3", padx=8, pady=1).pack(side="left", padx=(0, px(2)))
        self.crop_tool_btn = ttk.Button(r, text="Crop tool", style="Small.TButton", command=self.toggle_crop)
        self.crop_tool_btn.pack(side="right")

    # ================================================================ opening photos
    def on_show(self) -> None:
        lib = self.app.lib
        if lib is None:
            return
        src_view = self.app.views["cull"]
        cur = src_view.grid.current
        order = list(src_view.grid.order)
        if cur is None and order:
            cur = order[0]
        if cur is None:
            self._clear()
            return
        if self.photo is None or cur is not self.photo or self.photo.key not in lib.by_key:
            self.open(cur, order)
        else:
            self.order = order
            self._update_strip()
            self.refresh()
        n = len(src_view.grid.selected_photos())
        self.sync_btn.configure(text=f"Sync to {n - 1} selected" if n > 1 else "Sync to selected",
                                state="normal" if n > 1 else "disabled")
        self.canvas.focus_set()

    def _clear(self) -> None:
        self.photo = None
        self.title.configure(text="No photo")
        self.canvas.delete("all")
        self.canvas.create_text(self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2,
                                text="Select a photo in Cull to edit it.", fill=T.MUTE, font=T.font("h2"))

    def open(self, photo: Photo, order: Optional[List[Photo]] = None) -> None:
        self._leave_photo()
        if order is not None:
            self.order = order
        if photo not in self.order:
            self.order = [photo] + [p for p in self.order]
        self.photo = photo
        self.settings = dv.EditSettings.from_json(photo.edit)
        self.history, self.hidx = [self.settings.to_json()], 0
        self.token += 1
        self.src = self.src_fast = None
        self.before = self.rgb = None
        self.error = None
        self.crop_mode = False
        self.btn_crop.set_active(False)
        self._sync_controls()
        self._update_title()
        self._update_strip()
        self.status.configure(text="")
        self.display()
        self.renderer.load(self.token, photo)

    def _leave_photo(self) -> None:
        p = self.photo
        if p is None:
            return
        if self.crop_mode:
            self.crop_mode = False
            self.commit()
        if p.edited:
            self._last_edit = dict(p.edit)
        if self._thumb_dirty:
            # The grid thumbnail wasn't refreshed from a final render yet: let the grid rebuild it.
            self.app.images.invalidate(p.key)
            self._thumb_dirty = False
        self.app.views["cull"].grid.redraw_keys([p.key])

    def navigate(self, d: int) -> None:
        if not self.order or self.photo is None:
            return
        try:
            i = self.order.index(self.photo)
        except ValueError:
            i = 0
        j = max(0, min(len(self.order) - 1, i + d))
        if j != i:
            self.navigate_to(self.order[j])

    def navigate_to(self, p: Photo) -> None:
        if p is self.photo:
            return
        cull = self.app.views["cull"]
        if p.key in cull.grid.index:
            cull.grid.select(p)
        self.open(p)

    def _update_strip(self) -> None:
        if self.photo is not None and self.photo in self.order:
            self.strip.set(self.order, self.order.index(self.photo))

    def _update_title(self) -> None:
        p = self.photo
        if p is None:
            return
        marks = []
        if p.flag == FLAG_PICK:
            marks.append("✓ Pick")
        elif p.flag == FLAG_REJECT:
            marks.append("✕ Reject")
        if p.rating:
            marks.append("★" * p.rating)
        self.title.configure(text=p.name + ("    " + "  ".join(marks) if marks else ""))
        path, raw = dv.source_path(p)
        self.badge.configure(text=f"Editing {path.suffix.upper().lstrip('.')}" + (" (RAW)" if raw else ""),
                             fg=T.ACC if raw else T.MUTE)
        idx = self.order.index(p) + 1 if p in self.order else 1
        self.sub.configure(text=f"{idx} of {len(self.order)}")
        self.info.configure(text=p.meta.format_exif_summary() if p.meta else "")

    def refresh(self, keys=None) -> None:
        """After decisions changed (P, X, stars) on this photo."""
        self._update_title()
        self.strip.redraw()

    def selection(self) -> List[Photo]:
        return [self.photo] if self.photo is not None else []

    # ================================================================ rendering
    def _poll(self) -> None:
        try:
            for _ in range(10):
                msg = self.renderer.out.get_nowait()
                kind, token = msg[0], msg[1]
                if token != self.token:
                    continue
                if kind == "loaded":
                    _, _, src, before, err = msg
                    if src is None:
                        self.error = err or "couldn't read this photo"
                        self.display()
                        continue
                    self.src, self.before = src, before
                    self.src_fast = src.scaled(FAST_DIM)
                    self.request_render()
                elif kind == "rendered":
                    _, _, seq, rgb, hist, crop_mode = msg
                    if seq < self._shown_seq:
                        continue
                    self._shown_seq = seq
                    self.rgb, self.rgb_crop_mode = rgb, crop_mode
                    self.hist.set(*hist)
                    self.display()
                    final = seq == self.seq and not self._full_pending()
                    if final and not crop_mode and self._thumb_dirty and self.photo is not None:
                        self._update_thumb(rgb)
                elif kind == "error":
                    self.error = msg[2]
                    self.display()
        except queue.Empty:
            pass
        self.after(16, self._poll)

    def _full_pending(self) -> bool:
        return self._full_job is not None

    def request_render(self, fast: bool = False) -> None:
        if self.src is None:
            return
        self.seq += 1
        src = self.src_fast if fast and self.src_fast is not None else self.src
        self.renderer.render((self.token, self.seq, src, self.settings.copy(), self.crop_mode))
        if fast:
            if self._full_job is not None:
                self.after_cancel(self._full_job)
            self._full_job = self.after(260, self._render_full)

    def _render_full(self) -> None:
        self._full_job = None
        self.request_render(fast=False)

    def _update_thumb(self, rgb: np.ndarray) -> None:
        p = self.photo
        lib = self.app.lib
        img = Image.fromarray(rgb)
        img.thumbnail((360, 360))
        if p.edited and lib is not None:
            save_edit_thumb(lib.edit_thumb_path(p), img)
            self.app.images.set_thumb(p, img)
        else:
            self.app.images.invalidate(p.key)
        self._thumb_dirty = False
        self.strip.redraw()

    def display(self) -> None:
        c = self.canvas
        c.delete("all")
        W, H = max(1, c.winfo_width()), max(1, c.winfo_height())
        if self.photo is None:
            return
        img = self.before if self.show_before and self.before is not None else self.rgb
        if self.crop_mode and self.rgb is not None and not self.rgb_crop_mode and not self.show_before:
            img = None  # waiting for the uncropped render
        if img is None:
            thumb = self.app.images.cached_thumb(self.photo)
            if thumb is not None:
                img = np.asarray(thumb.convert("RGB"))
        if self.error:
            c.create_text(W // 2, H // 2, text=f"Couldn't open this photo for editing.\n\n{self.error}",
                          fill=T.REJECT, font=T.font("body"), justify="center")
            return
        if img is None:
            c.create_text(W // 2, H // 2, text="Loading…", fill=T.MUTE, font=T.font("h2"))
            return
        m = px(18)
        h, w = img.shape[:2]
        s = min((W - 2 * m) / w, (H - 2 * m) / h)
        dw, dh = max(1, int(w * s)), max(1, int(h * s))
        fitted = cv2.resize(img, (dw, dh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        if self.clip_overlay and not self.show_before:
            fitted = fitted.copy()
            mx = fitted.max(axis=2)
            fitted[mx >= 254] = (255, 40, 60)
            fitted[fitted.max(axis=2) <= 2] = (40, 110, 255)
        self._tk_img = ImageTk.PhotoImage(Image.fromarray(fitted))
        ox, oy = (W - dw) // 2, (H - dh) // 2
        self._img_rect = (ox, oy, dw, dh)
        c.create_image(ox, oy, image=self._tk_img, anchor="nw")
        if self.src is None:
            self._badge(W // 2, oy + px(14), "Loading full quality…" if not self.error else "", anchor="n")
        if self.show_before:
            self._badge(ox + px(12), oy + px(12), "BEFORE", fg=T.ACC_TEXT, bg=T.ACC)
        elif self.crop_mode and self.rgb_crop_mode and img is self.rgb:
            self._draw_crop_overlay()

    def _badge(self, x, y, text, anchor="nw", fg=T.TEXT, bg="#1c1d22"):
        if not text:
            return
        t = self.canvas.create_text(x, y, text=text, fill=fg, font=T.font("small"), anchor=anchor)
        b = self.canvas.bbox(t)
        r = self.canvas.create_rectangle(b[0] - px(7), b[1] - px(3), b[2] + px(7), b[3] + px(3), fill=bg, outline="")
        self.canvas.tag_raise(t, r)

    # ================================================================ crop tool
    def _crop_px(self) -> Tuple[float, float, float, float]:
        ox, oy, dw, dh = self._img_rect
        x0, y0, x1, y1 = self.settings.crop or (0.0, 0.0, 1.0, 1.0)
        return ox + x0 * dw, oy + y0 * dh, ox + x1 * dw, oy + y1 * dh

    def _draw_crop_overlay(self) -> None:
        c = self.canvas
        ox, oy, dw, dh = self._img_rect
        x0, y0, x1, y1 = self._crop_px()
        shade = dict(fill="#000000", stipple="gray50", outline="", tags="crop")
        c.create_rectangle(ox, oy, ox + dw, y0, **shade)
        c.create_rectangle(ox, y1, ox + dw, oy + dh, **shade)
        c.create_rectangle(ox, y0, x0, y1, **shade)
        c.create_rectangle(x1, y0, ox + dw, y1, **shade)
        for i in (1, 2):
            x = x0 + (x1 - x0) * i / 3
            y = y0 + (y1 - y0) * i / 3
            c.create_line(x, y0, x, y1, fill="#d0d0d0", stipple="gray50", tags="crop")
            c.create_line(x0, y, x1, y, fill="#d0d0d0", stipple="gray50", tags="crop")
        c.create_rectangle(x0, y0, x1, y1, outline="#f2f2f2", width=1, tags="crop")
        L, t = px(16), px(3)
        for (cx, cy, sx, sy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            c.create_line(cx, cy + sy * L, cx, cy, cx + sx * L, cy, fill=T.ACC, width=t, tags="crop")
        for (mx, my) in (((x0 + x1) / 2, y0), ((x0 + x1) / 2, y1)):
            c.create_line(mx - L / 2, my, mx + L / 2, my, fill=T.ACC, width=t, tags="crop")
        for (mx, my) in ((x0, (y0 + y1) / 2), (x1, (y0 + y1) / 2)):
            c.create_line(mx, my - L / 2, mx, my + L / 2, fill=T.ACC, width=t, tags="crop")
        w_px, h_px = self._crop_size_px()
        self._badge((x0 + x1) / 2, y1 - px(10), f"{w_px} × {h_px}   ·   Enter or double-click to apply",
                    anchor="s")

    def _crop_size_px(self) -> Tuple[int, int]:
        fw = self.src.full_long_edge if self.src is not None else 0
        h, w = self.rgb.shape[:2] if self.rgb is not None else (1, 1)
        scale = fw / max(w, h) if fw else 1.0
        x0, y0, x1, y1 = self.settings.crop or (0.0, 0.0, 1.0, 1.0)
        return int((x1 - x0) * w * scale), int((y1 - y0) * h * scale)

    def _hit(self, x: float, y: float) -> Optional[str]:
        x0, y0, x1, y1 = self._crop_px()
        d = px(HANDLE)
        near_l, near_r = abs(x - x0) <= d, abs(x - x1) <= d
        near_t, near_b = abs(y - y0) <= d, abs(y - y1) <= d
        inside_x, inside_y = x0 - d <= x <= x1 + d, y0 - d <= y <= y1 + d
        v = "n" if near_t and inside_x else ("s" if near_b and inside_x else "")
        h = "w" if near_l and inside_y else ("e" if near_r and inside_y else "")
        if v or h:
            return v + h
        if x0 < x < x1 and y0 < y < y1:
            return "move"
        return None

    def _hover(self, e) -> None:
        if not self.crop_mode:
            self.canvas.configure(cursor="")
            return
        h = self._hit(e.x, e.y)
        cursors = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "e": "sb_h_double_arrow",
                   "w": "sb_h_double_arrow", "nw": "top_left_corner", "se": "bottom_right_corner",
                   "ne": "top_right_corner", "sw": "bottom_left_corner", "move": "fleur"}
        self.canvas.configure(cursor=cursors.get(h or "", ""))

    def _aspect_value(self) -> Optional[float]:
        """Crop aspect as width/height in image pixels, or None for free."""
        name = self.settings.aspect
        a = dv.ASPECTS.get(name)
        W, H = self._oriented_size()
        if name == "Original":
            a = W / max(1, H)
        if not a:
            return None
        # Match the photo's orientation unless swapped.
        if (W >= H) != (a >= 1) and a != 1:
            a = 1 / a
        if self.crop_swap and a != 1:
            a = 1 / a
        return a

    def _oriented_size(self) -> Tuple[int, int]:
        if self.src is None:
            return 3, 2
        h, w = self.src.data.shape[:2]
        return (h, w) if self.settings.rotate % 2 else (w, h)

    def _press(self, e) -> None:
        self.canvas.focus_set()
        if not self.crop_mode or self.rgb is None:
            return
        h = self._hit(e.x, e.y)
        if h is None:
            return
        self._drag = (h, e.x, e.y, self.settings.crop or (0.0, 0.0, 1.0, 1.0))

    def _motion(self, e) -> None:
        if self._drag is None:
            return
        h, sx, sy, (x0, y0, x1, y1) = self._drag
        ox, oy, dw, dh = self._img_rect
        dx, dy = (e.x - sx) / dw, (e.y - sy) / dh
        if h == "move":
            w, hh = x1 - x0, y1 - y0
            nx0 = min(max(0.0, x0 + dx), 1.0 - w)
            ny0 = min(max(0.0, y0 + dy), 1.0 - hh)
            crop = (nx0, ny0, nx0 + w, ny0 + hh)
        else:
            crop = self._resize_crop(h, (x0, y0, x1, y1), dx, dy, dw / max(1, dh))
        self.settings.crop = crop
        self.display()

    def _resize_crop(self, h: str, rect, dx: float, dy: float, img_aspect: float):
        x0, y0, x1, y1 = rect
        if "w" in h:
            x0 = x0 + dx
        if "e" in h:
            x1 = x1 + dx
        if "n" in h:
            y0 = y0 + dy
        if "s" in h:
            y1 = y1 + dy
        mn = 0.04
        x0, x1 = max(0.0, min(x0, x1 - mn)), min(1.0, max(x1, x0 + mn))
        y0, y1 = max(0.0, min(y0, y1 - mn)), min(1.0, max(y1, y0 + mn))
        a = self._aspect_value()
        if a:
            r = a / img_aspect  # wanted (normalised width) / (normalised height)
            w, hh = x1 - x0, y1 - y0
            if h in ("n", "s"):
                w = hh * r
            elif h in ("e", "w"):
                hh = w / r
            elif w / hh > r:
                w = hh * r
            else:
                hh = w / r
            # Anchor on the side opposite the handle; edges grow around the centre of the other axis,
            # and shrink both sides together if that would leave the image.
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            max_w = x1 if "w" in h else (1.0 - x0 if "e" in h else 2 * min(cx, 1.0 - cx))
            max_h = y1 if "n" in h else (1.0 - y0 if "s" in h else 2 * min(cy, 1.0 - cy))
            k = min(1.0, max_w / max(w, 1e-6), max_h / max(hh, 1e-6))
            w, hh = w * k, hh * k
            if "w" in h:
                x0 = x1 - w
            elif "e" in h:
                x1 = x0 + w
            else:
                x0, x1 = cx - w / 2, cx + w / 2
            if "n" in h:
                y0 = y1 - hh
            elif "s" in h:
                y1 = y0 + hh
            else:
                y0, y1 = cy - hh / 2, cy + hh / 2
        return (x0, y0, x1, y1)

    def _release(self, _e) -> None:
        if self._drag is not None:
            self._drag = None
            if self.settings.crop and self.settings.crop == (0.0, 0.0, 1.0, 1.0):
                self.settings.crop = None
            self.commit()

    def _double(self, e) -> None:
        if self.crop_mode:
            self.toggle_crop()

    # ================================================================ changes
    def _sync_controls(self) -> None:
        s = self.settings
        for k, w in self.sliders.items():
            w.set(getattr(s, k))
        self.treatment.set("bw" if s.bw else "color")
        self.aspect.set(s.aspect)

    def on_slider(self, key: str, value: float, final: bool) -> None:
        if self.photo is None:
            return
        setattr(self.settings, key, value)
        if final:
            self.commit()
            self.request_render()
        else:
            self.request_render(fast=True)

    def commit(self, note: str = "") -> None:
        """Save the current settings with the photo and add an undo step."""
        p, lib = self.photo, self.app.lib
        if p is None or lib is None:
            return
        d = self.settings.to_json()
        if d != self.history[self.hidx]:
            del self.history[self.hidx + 1:]
            self.history.append(d)
            self.hidx = len(self.history) - 1
            del self.history[:-100]
            self.hidx = len(self.history) - 1
        new = d if not self.settings.is_default else None
        if (p.edit or None) != new:
            lib.set_edit([p], new)
            self._thumb_dirty = True
            self.app.refresh_counts()
        if note:
            self.status.configure(text=note)

    def _apply(self, settings: dv.EditSettings, note: str = "") -> None:
        self.settings = settings
        self._sync_controls()
        self.commit(note)
        self.request_render()

    def undo(self) -> None:
        if self.hidx > 0:
            self.hidx -= 1
            self._apply(dv.EditSettings.from_json(self.history[self.hidx]), "Undone")

    def redo(self) -> None:
        if self.hidx < len(self.history) - 1:
            self.hidx += 1
            self._apply(dv.EditSettings.from_json(self.history[self.hidx]), "Redone")

    def auto_tone(self) -> None:
        if self.src is None:
            return self.app.toast("Still loading the photo…", "info")
        vals = dv.auto_tone(self.src, self.settings)
        s = self.settings.copy()
        for k, v in vals.items():
            setattr(s, k, v)
        self._apply(s, "Auto: " + " · ".join(f"{dv.SLIDER_BY_KEY[k].label} {dv.SLIDER_BY_KEY[k].fmt.format(v)}"
                                             for k, v in vals.items() if v))

    def auto_wb(self) -> None:
        if self.src is None:
            return
        t, n = dv.auto_white_balance(self.src, self.settings)
        s = self.settings.copy()
        s.temp, s.tint = t, n
        self._apply(s, f"Auto WB: temperature {t:+.0f}, tint {n:+.0f}")

    def _treatment(self) -> None:
        s = self.settings.copy()
        s.bw = self.treatment.get() == "bw"
        self._apply(s)

    def toggle_bw(self) -> None:
        self.treatment.set("color" if self.settings.bw else "bw")
        self._treatment()

    def reset_keys(self, keys: List[str], title: str = "") -> None:
        s = self.settings.copy()
        d = dv.EditSettings()
        for k in keys:
            setattr(s, k, getattr(d, k))
        self._apply(s, f"Reset {title.lower()}" if title else "")

    def reset_all(self) -> None:
        self._apply(dv.EditSettings(), "All edits reset")

    def rotate(self, d: int) -> None:
        s = self.settings.copy()
        s.rotate = (s.rotate + d) % 4
        if s.crop:
            x0, y0, x1, y1 = s.crop
            s.crop = (1 - y1, x0, 1 - y0, x1) if d > 0 else (y0, 1 - x1, y1, 1 - x0)
        self._apply(s)

    def flip(self) -> None:
        s = self.settings.copy()
        s.flip = not s.flip
        if s.crop:
            x0, y0, x1, y1 = s.crop
            s.crop = (1 - x1, y0, 1 - x0, y1)
        self._apply(s)

    def set_aspect(self, name: str) -> None:
        s = self.settings.copy()
        s.aspect = name
        self.settings = s
        a = self._aspect_value()
        if name == "Original" and not self.crop_mode:
            s.crop = None
        elif a:
            W, H = self._oriented_size()
            s.crop = dv.fit_crop(a, W, H)
        self._apply(s)
        if not self.crop_mode and name != "Original":
            self.toggle_crop()

    def swap_aspect(self) -> None:
        self.crop_swap = not self.crop_swap
        if self.settings.aspect != "Free":
            self.set_aspect(self.settings.aspect)

    def toggle_crop(self) -> None:
        if self.photo is None:
            return
        self.crop_mode = not self.crop_mode
        self.btn_crop.set_active(self.crop_mode)
        self.crop_tool_btn.configure(text="Done" if self.crop_mode else "Crop tool",
                                     style="Accent.TButton" if self.crop_mode else "Small.TButton")
        if not self.crop_mode:
            self.commit()
        self.status.configure(text="Drag the corners or edges; drag inside to move. Enter applies." if self.crop_mode
                              else "")
        self.request_render()
        self.display()

    def toggle_before(self) -> None:
        self.show_before = not self.show_before
        self.btn_before.set_active(self.show_before)
        self.display()

    def toggle_clip(self) -> None:
        self.clip_overlay = not self.clip_overlay
        self.btn_clip.set_active(self.clip_overlay)
        self.hist.clip_on = self.clip_overlay
        self.hist.redraw()
        self.display()

    # ================================================================ copy / paste / sync
    def copy_settings(self) -> None:
        self.app.edit_clipboard = self.settings.to_json()
        self.app.toast("Edits copied. Paste them here, or right-click photos in Cull › Paste edits.", "ok")

    def paste_settings(self) -> None:
        clip = getattr(self.app, "edit_clipboard", None)
        if not clip and clip != {}:
            return self.app.toast("Copy some edits first.", "info")
        self._apply(dv.EditSettings.from_json(dv.merge(self.settings.to_json(), clip, PASTE_KEYS)), "Pasted edits")

    def paste_previous(self) -> None:
        if not self._last_edit:
            return self.app.toast("Edit another photo first - its settings can then be reused here.", "info")
        self._apply(dv.EditSettings.from_json(dv.merge(self.settings.to_json(), self._last_edit, PASTE_KEYS)),
                    "Applied the previous photo's edits")

    def sync_selected(self) -> None:
        targets = [p for p in self.app.views["cull"].grid.selected_photos() if p is not self.photo]
        if not targets:
            return self.app.toast("Select several photos in Cull first (Ctrl+click), then open Edit.", "info")
        self.app.apply_edits_to(targets, self.settings.to_json(), PASTE_KEYS,
                                f"Synced edits to {len(targets)} photo{'s' if len(targets) != 1 else ''}.")

    def save_jpg(self) -> None:
        if self.photo is not None:
            if self.crop_mode:
                self.toggle_crop()
            self.app.save_selected_as_jpg([self.photo])
