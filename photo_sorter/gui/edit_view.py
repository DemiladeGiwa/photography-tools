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
from ..core import looks as lk
from ..core.library import FLAG_PICK, FLAG_REJECT, Photo
from . import theme as T
from .images import save_edit_thumb
from .theme import px
from .viewer import Filmstrip
from .widgets import CurveEditor, EditSlider, Histogram, IconButton

WORK_DIM = 1800  # long edge of the image kept in memory while editing
FAST_DIM = 900  # proxy rendered while a slider is being dragged
GEOMETRY_KEYS = ("crop", "rotate", "flip", "straighten", "aspect")
# What Copy / Paste / Sync carry over: everything except the crop and rotation, which belong to one photo.
PASTE_KEYS = [f.name for f in fields(dv.EditSettings) if f.name not in GEOMETRY_KEYS]
HANDLE = 10  # crop handle grab distance (px, unscaled)
ZOOM_STEPS = [0.5, 1.0, 2.0, 4.0]  # zoom levels (1.0 = 100%: one image pixel per screen pixel)
NAV_SIZE = 150  # long edge of the zoom navigator in the corner


_GRID_RGB = tuple(int(T.GRID_BG.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))


def _clip_marks(img: np.ndarray) -> np.ndarray:
    """Blown highlights in red, crushed shadows in blue."""
    out = img.copy()
    mx = img.max(axis=2)
    out[mx >= 254] = (255, 40, 60)
    out[mx <= 2] = (40, 110, 255)
    return out


def _paste(dst: np.ndarray, src: np.ndarray, x: int, y: int) -> None:
    """Copy ``src`` into ``dst`` at (x, y), clipped to ``dst``'s bounds."""
    H, W = dst.shape[:2]
    h, w = src.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 > x0 and y1 > y0:
        dst[y0:y1, x0:x1] = src[y0 - y:y1 - y, x0 - x:x1 - x]


class _Renderer:
    """Background thread: decodes the photo being edited and renders the latest settings (older requests drop)."""

    def __init__(self):
        self.out: "queue.Queue[tuple]" = queue.Queue()
        self._cv = threading.Condition()
        self._load = None
        self._render = None
        self._zoom = None
        self._full: Optional[Tuple[int, dv.Source]] = None  # (token, full-resolution source) for 100% views
        self._oriented: Optional[Tuple[tuple, np.ndarray]] = None  # (geometry key, rotated full frame)
        threading.Thread(target=self._run, name="develop", daemon=True).start()

    def load(self, token: int, photo: Photo) -> None:
        with self._cv:
            self._load = (token, photo)
            self._render = None
            self._zoom = None
            self._cv.notify()

    def render(self, job: tuple) -> None:
        with self._cv:
            self._render = job
            self._cv.notify()

    def zoom(self, job: tuple) -> None:
        with self._cv:
            self._zoom = job
            self._cv.notify()

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._load is None and self._render is None and self._zoom is None:
                    self._cv.wait()
                if self._load is not None:
                    job, kind, self._load = self._load, "load", None
                elif self._zoom is not None:
                    job, kind, self._zoom = self._zoom, "zoom", None
                else:
                    job, kind, self._render = self._render, "render", None
            try:
                if kind == "zoom":
                    self._run_zoom(job)
                elif kind == "load":
                    token, photo = job
                    self._full = self._oriented = None  # free the previous photo's full-size frame
                    src, err = dv.load_photo_source(photo, WORK_DIM)
                    before = dv.develop(src, dv.EditSettings(), crop=False) if src is not None else None
                    self.out.put(("loaded", token, src, before, err))
                else:
                    token, seq, src, s, crop_mode = job
                    rgb = dv.develop(src, s, crop=not crop_mode)
                    hist = Histogram.compute(rgb)
                    self.out.put(("rendered", token, seq, rgb, hist, crop_mode))
            except Exception as e:  # noqa: BLE001 - never let the thread die
                self.out.put(("error" if kind != "zoom" else "zoom-error", job[0], f"{type(e).__name__}: {e}"))

    def _run_zoom(self, job: tuple) -> None:
        """Render one part of the photo at full resolution (scaled by the zoom), exactly as it will export."""
        token, zseq, photo, s, box, z, key = job
        if self._full is None or self._full[0] != token:
            self._full = self._oriented = None
            src, err = dv.load_photo_source(photo, None)
            if src is None:
                self.out.put(("zoom-error", token, err or "couldn't read the full-size image"))
                return
            self._full = (token, src)
            self.out.put(("full-ready", token))
        src = self._full[1]
        geo = (token, s.rotate % 4, s.flip, round(s.straighten, 3))
        if self._oriented is None or self._oriented[0] != geo:
            self._oriented = (geo, dv.orient(src.data, s))
        x0, y0, x1, y1 = box
        rgb = dv.develop(src, s, region=(y0, y1, x0, x1), oriented=self._oriented[1])
        if z != 1.0:
            size = (max(1, int(round(rgb.shape[1] * z))), max(1, int(round(rgb.shape[0] * z))))
            rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_NEAREST if z >= 2 else cv2.INTER_AREA)
        self.out.put(("zoomed", token, zseq, rgb, key, box, z))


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
        self._preview_settings: Optional[dv.EditSettings] = None  # a look being previewed (hover)
        # 100% zoom: None = fit to window, else screen px per full-resolution px
        self.zoom: Optional[float] = None
        self.zoom_center = (0.5, 0.5)  # middle of the view, as a fraction of the picture
        self.zoom_img = None  # (key, box, z, rgb) - the last sharp render of part of the picture
        self._zseq = 0
        self._zoom_shown = 0
        self._zoom_req_key = None
        self._full_ready = False
        self._zoom_error: Optional[str] = None
        self._click = None  # press position for click-to-zoom / pan
        self._nav_rect = None  # (x0, y0, x1, y1) of the navigator on the canvas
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
        self.canvas.bind("<MouseWheel>", lambda e: self._wheel(1 if e.delta > 0 else -1, e))
        self.canvas.bind("<Button-4>", lambda e: self._wheel(1, e))
        self.canvas.bind("<Button-5>", lambda e: self._wheel(-1, e))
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
        self.btn_crop = IconButton(right, "Crop", self.toggle_crop, "Crop and straighten  ·  R", icon="crop")
        self.btn_crop.pack(side="right")
        self.btn_before = IconButton(right, "Before", self.toggle_before, "Show the original  ·  \\", icon="compare")
        self.btn_before.pack(side="right")
        tk.Frame(right, bg=T.LINE, width=1).pack(side="right", fill="y", padx=px(8), pady=px(6))
        self.btn_100 = IconButton(right, "100%", lambda: self.set_zoom(1.0),
                                  "Actual pixels, as exported - judge sharpening and noise here  ·  Z, Space or click")
        self.btn_100.pack(side="right")
        self.btn_fit = IconButton(right, "Fit", lambda: self.set_zoom(None), "Whole photo  ·  Z, Space or click")
        self.btn_fit.pack(side="right")
        self.btn_fit.set_active(True)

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

        tk.Frame(panel, bg=T.LINE, height=1).pack(fill="x", pady=(px(8), 0))
        sf = T.ScrollFrame(panel, bg=T.PANEL)
        sf.pack(fill="both", expand=True)
        body = sf.inner

        # --- auto + treatment
        row = tk.Frame(body, bg=T.PANEL)
        row.pack(fill="x", padx=px(14), pady=(px(12), px(2)))
        b = ttk.Button(row, text="Auto", style="Accent.TButton", command=self.auto_tone)
        b.pack(side="left", expand=True, fill="x")
        T.tip(b, "Lightroom-style Auto: sets exposure, contrast, highlights, shadows, whites and blacks for this "
                 "photo (A). Works from the RAW data for RAW files.")
        b = ttk.Button(row, text="Auto WB", command=self.auto_wb)
        b.pack(side="left", padx=(px(4), 0))
        T.tip(b, "Neutralise the colour cast (W)")
        self.treatment = tk.StringVar(value="color")
        T.Segmented(body, self.treatment, [("color", "Colour"), ("bw", "Black & white")], command=self._treatment,
                    bg=T.PANEL).pack(anchor="w", padx=px(14), pady=(px(8), 0))

        self._build_looks(body)
        groups: Dict[str, List[dv.Slider]] = {}
        for sl in dv.SLIDERS:
            groups.setdefault(sl.group, []).append(sl)
        order = ["White balance", "Light", "Tone curve", "Presence", "Colour mixer", "Colour grading", "Detail", "Effects", "Crop"]
        for group in order + [g for g in groups if g not in order]:
            if group == "Colour mixer":
                self._build_mixer(body)
                continue
            if group == "Tone curve":
                self._build_curve(body)
                continue
            sliders = groups.get(group, [])
            if not sliders:
                continue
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

    def _build_looks(self, body: tk.Frame) -> None:
        sec = self._section(body, "Looks", list(lk.CREATIVE_KEYS))
        self.looks_box = tk.Frame(sec, bg=T.PANEL)
        self.looks_box.pack(fill="x")
        self._preview_settings: Optional[dv.EditSettings] = None
        self.populate_looks()

    def populate_looks(self) -> None:
        for w in self.looks_box.winfo_children():
            w.destroy()
        user = lk.load_user_looks()
        names = lk.look_names()
        cols = 2
        for c in range(cols):
            self.looks_box.columnconfigure(c, weight=1, uniform="looks")
        for i, name in enumerate(names + ["+  Save current…"]):
            mine = name in user
            chip = tk.Label(self.looks_box, text=name, bg=T.SURF, fg=T.TEXT if not name.startswith("+") else T.ACC,
                            font=T.font("small"), padx=px(6), pady=px(4), cursor="hand2", anchor="w")
            chip.grid(row=i // cols, column=i % cols, sticky="ew", padx=(0, px(3)), pady=(0, px(3)))
            if name.startswith("+"):
                chip.bind("<Button-1>", lambda e: self.save_look())
                T.tip(chip, "Save the current colour and tone settings as a look you can reuse (crop and rotation "
                            "aren't included)")
            else:
                chip.bind("<Button-1>", lambda e, n=name: self.apply_look(n))
                chip.bind("<Enter>", lambda e, n=name, c=chip: (c.configure(bg=T.SURF2), self._preview_look(n)))
                chip.bind("<Leave>", lambda e, c=chip: (c.configure(bg=T.SURF), self._end_preview()))
                if mine:
                    chip.configure(fg=T.ACC)
                    chip.bind("<Button-3>", lambda e, n=name: self._look_menu(e, n))
                    T.tip(chip, "Your look. Hover to preview, click to apply, right-click to delete.")

    def _build_curve(self, body: tk.Frame) -> None:
        sec = self._section(body, "Tone curve", ["curve"])
        self.curve = CurveEditor(sec, self.on_curve)
        self.curve.pack(fill="x")
        tk.Label(sec, text="Click to add a point, drag to shape. Double-click a point to remove it.", bg=T.PANEL,
                 fg=T.FAINT, font=T.font("tiny"), anchor="w", justify="left", wraplength=px(272)).pack(
            fill="x", pady=(px(4), 0))

    def on_curve(self, points: Optional[tuple], final: bool) -> None:
        if self.photo is None:
            return
        self.settings.curve = dv.clean_curve(points)
        if final:
            self.curve.set(self.settings.curve)
            self.commit()
            self.request_render()
        elif self.zoom is not None and not self.crop_mode:
            self.display()
        else:
            self.request_render(fast=True)

    def _build_mixer(self, body: tk.Frame) -> None:
        sec = self._section(body, "Colour mixer", list(dv.HSL_KEYS))
        self.mix_kind = tk.StringVar(value="sat")
        T.Segmented(sec, self.mix_kind, [("hue", "Hue"), ("sat", "Saturation"), ("lum", "Luminance")],
                    command=self._show_mix_kind, bg=T.PANEL, compact=True).pack(anchor="w", pady=(0, px(6)))
        self.mix_frames: Dict[str, tk.Frame] = {}
        for kind in ("hue", "sat", "lum"):
            f = tk.Frame(sec, bg=T.PANEL)
            self.mix_frames[kind] = f
            for key, label, _c, _col in dv.BANDS:
                k = f"{kind}_{key}"
                tip = {"hue": f"Shift {label.lower()}s towards their neighbouring colours",
                       "sat": f"More or less colourful {label.lower()}s",
                       "lum": f"Lighter or darker {label.lower()}s (in black & white too)"}[kind]
                w = EditSlider(f, k, label, -100, 100, 1, "{:+.0f}", self.on_slider, tip=tip)
                w.pack(fill="x")
                self.sliders[k] = w
        self._show_mix_kind()

    def _show_mix_kind(self) -> None:
        for kind, f in self.mix_frames.items():
            if kind == self.mix_kind.get():
                f.pack(fill="x")
            else:
                f.pack_forget()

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
        b = IconButton(r, "", self.swap_aspect, "Swap portrait / landscape", padx=5, icon="swap")
        b.pack(side="left")
        r = tk.Frame(sec, bg=T.PANEL)
        r.pack(fill="x", pady=(0, px(6)))
        for icon, cmd, tiptext in (("rotate-left", lambda: self.rotate(-1), "Rotate left"),
                                   ("rotate-right", lambda: self.rotate(1), "Rotate right"),
                                   ("flip", self.flip, "Flip horizontally")):
            IconButton(r, "", cmd, tiptext, padx=6, pady=4, icon=icon, icon_size=17).pack(side="left",
                                                                                         padx=(0, px(2)))
        IconButton(r, "Level", self.auto_straighten, "Auto straighten: levels the horizon or the verticals",
                   font="small", padx=6, pady=3).pack(side="left", padx=(px(4), 0))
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
        self.zoom_img = None
        self._preview_settings = None
        self._zoom_req_key = None
        self._full_ready = False
        self._zoom_error = None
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
                    if getattr(self, "_zoom_used", False):
                        # You've been zooming: get the full-size image ready while you look at this one.
                        tok = self.token
                        self.after(900, lambda tok=tok: tok == self.token and self.zoom is None and self._prefetch_full())
                elif kind == "rendered":
                    _, _, seq, rgb, hist, crop_mode = msg
                    if seq < self._shown_seq:
                        continue
                    self._shown_seq = seq
                    self.rgb, self.rgb_crop_mode = rgb, crop_mode
                    self.hist.set(*hist)
                    self.curve.set_histogram(hist[0][3])
                    self.display()
                    final = seq == self.seq and not self._full_pending()
                    if (final and not crop_mode and self._thumb_dirty and self.photo is not None
                            and self._preview_settings is None):
                        self._update_thumb(rgb)
                elif kind == "zoomed":
                    _, _, zseq, rgb, key, box, z = msg
                    if key is not None and zseq >= self._zoom_shown:
                        self._zoom_shown = zseq
                        self.zoom_img = (key, box, z, rgb)
                        if self._zoom_req_key == key:
                            self._zoom_req_key = None
                        if self.zoom is not None:
                            self.display()
                elif kind == "full-ready":
                    self._full_ready = True
                elif kind == "zoom-error":
                    self._zoom_error = msg[2]
                    if self.zoom is not None:
                        self.display()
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
        s = self._preview_settings if self._preview_settings is not None else self.settings
        self.renderer.render((self.token, self.seq, src, s.copy(), self.crop_mode))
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
        self._nav_rect = None
        if self.zoom is not None and not self.crop_mode and self.src is not None and self.rgb is not None:
            self._display_zoom(W, H)
            return
        m = px(18)
        h, w = img.shape[:2]
        s = min((W - 2 * m) / w, (H - 2 * m) / h)
        dw, dh = max(1, int(w * s)), max(1, int(h * s))
        fitted = cv2.resize(img, (dw, dh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        if self.clip_overlay and not self.show_before:
            fitted = _clip_marks(fitted)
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
            on_nav = self._nav_rect is not None and self._in_nav(e.x, e.y)
            self.canvas.configure(cursor="hand2" if on_nav else ("" if self.zoom is not None or self.rgb is None
                                                                 else "plus"))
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
        if not self.crop_mode:
            if self._nav_rect is not None and self._in_nav(e.x, e.y):
                self._click = ("nav", e.x, e.y)
                self._nav_jump(e.x, e.y)
            elif self.rgb is not None:
                self._click = ("view", e.x, e.y, self.zoom_center, False)
            return
        if self.rgb is None:
            return
        h = self._hit(e.x, e.y)
        if h is None:
            return
        self._drag = (h, e.x, e.y, self.settings.crop or (0.0, 0.0, 1.0, 1.0))

    def _motion(self, e) -> None:
        if self._click is not None:
            if self._click[0] == "nav":
                self._nav_jump(e.x, e.y)
                return
            _, sx, sy, (u0, v0), moved = self._click
            if not moved and abs(e.x - sx) + abs(e.y - sy) <= 3:
                return
            self._click = ("view", sx, sy, (u0, v0), True)
            if self.zoom is not None:
                FW, FH = self._full_size()
                self.zoom_center = (u0 - (e.x - sx) / self.zoom / FW, v0 - (e.y - sy) / self.zoom / FH)
                self.canvas.configure(cursor="fleur")
                self.display()
            return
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

    def _release(self, e) -> None:
        click, self._click = self._click, None
        if click is not None:
            if click[0] == "view" and not click[4]:
                self.set_zoom(None if self.zoom is not None else 1.0, at=(e.x, e.y))
            elif self.zoom is not None:
                self.canvas.configure(cursor="")
            return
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
        self.curve.set(s.curve)

    def on_slider(self, key: str, value: float, final: bool) -> None:
        if self.photo is None:
            return
        setattr(self.settings, key, value)
        if final:
            self.commit()
            self.request_render()
        elif self.zoom is not None and not self.crop_mode:
            self.display()  # asks for a fresh render of just the zoomed area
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
        if self.zoom is not None:
            self.display()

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
        if self.crop_mode and self.zoom is not None:
            self.set_zoom(None)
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

    # ================================================================ 100% zoom
    def _full_size(self) -> Tuple[int, int]:
        """(width, height) of the developed picture at full resolution."""
        if self.src is None:
            return 1, 1
        return dv.output_size(self.src, self.settings)

    def _view_settings(self) -> dv.EditSettings:
        """What the zoomed view shows: the edit, or with Before on, the original in the same crop."""
        if not self.show_before:
            return self.settings
        s = self.settings
        return dv.EditSettings(rotate=s.rotate, flip=s.flip, straighten=s.straighten, crop=s.crop)

    def _fit_scale(self) -> float:
        W, H = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        FW, FH = self._full_size()
        return min((W - 2 * px(18)) / FW, (H - 2 * px(18)) / FH)

    def set_zoom(self, z: Optional[float], at: Optional[Tuple[int, int]] = None) -> None:
        """Zoom to ``z`` (None = fit), keeping the point under the cursor (``at``) where it was."""
        if self.photo is None or self.src is None:
            return
        if self.crop_mode and z is not None:
            self.toggle_crop()
        if z is not None and at is not None:
            if self.zoom is None:
                ox, oy, dw, dh = self._img_rect
                self.zoom_center = (min(1.0, max(0.0, (at[0] - ox) / max(1, dw))),
                               min(1.0, max(0.0, (at[1] - oy) / max(1, dh))))
            else:
                # Keep the picture point under the cursor fixed while changing zoom.
                W, H = self.canvas.winfo_width(), self.canvas.winfo_height()
                FW, FH = self._full_size()
                u, v = self.zoom_center
                px_x = u * FW + (at[0] - W / 2) / self.zoom
                px_y = v * FH + (at[1] - H / 2) / self.zoom
                self.zoom_center = ((px_x - (at[0] - W / 2) / z) / FW, (px_y - (at[1] - H / 2) / z) / FH)
        if z is not None:
            self._zoom_used = True
        self.zoom = z
        self.btn_fit.set_active(z is None)
        self.btn_100.set_active(z is not None)
        self.btn_100.configure(text=f"{z * 100:.0f}%" if z is not None else "100%")
        self.display()

    def toggle_zoom(self) -> None:
        self.set_zoom(None if self.zoom is not None else 1.0)

    def zoom_step(self, d: int) -> None:
        """+/- keys: next zoom level in or out, around the middle of the view."""
        if self.src is None or self.crop_mode:
            return
        fit = self._fit_scale()
        cur = self.zoom if self.zoom is not None else fit
        if d > 0:
            nxt = next((z for z in ZOOM_STEPS if z > cur * 1.01), cur if self.zoom is not None else None)
        else:
            nxt = next((z for z in reversed(ZOOM_STEPS) if z < cur * 0.99), None)
            if nxt is not None and nxt <= fit:
                nxt = None
        self.set_zoom(nxt)

    def _wheel(self, d: int, e) -> None:
        if self.crop_mode or self.src is None:
            return
        import time

        now = time.monotonic()
        if now - getattr(self, "_last_wheel", 0.0) < 0.12:  # touchpads send a burst of events per gesture
            return
        self._last_wheel = now
        cur = self.zoom if self.zoom is not None else self._fit_scale()
        if d > 0:
            nxt = next((z for z in ZOOM_STEPS if z > cur * 1.01), None)
            if nxt is None:
                return
        else:
            nxt = next((z for z in reversed(ZOOM_STEPS) if z < cur * 0.99), None)
            if nxt is None or nxt <= self._fit_scale():
                nxt = None
        self.set_zoom(nxt, at=(e.x, e.y))

    def _zoom_view(self, W: int, H: int):
        """Where the view is: zoom, picture size, the picture px at the canvas origin, and the box to render."""
        z = self.zoom
        FW, FH = self._full_size()
        vw, vh = W / z, H / z
        u, v = self.zoom_center
        cx = FW / 2 if vw >= FW else min(max(u * FW, vw / 2), FW - vw / 2)
        cy = FH / 2 if vh >= FH else min(max(v * FH, vh / 2), FH - vh / 2)
        self.zoom_center = (cx / FW, cy / FH)
        vx0, vy0 = cx - vw / 2, cy - vh / 2
        box = (max(0, int(vx0)), max(0, int(vy0)), min(FW, int(np.ceil(vx0 + vw))), min(FH, int(np.ceil(vy0 + vh))))
        return z, FW, FH, vx0, vy0, box

    def _display_zoom(self, W: int, H: int) -> None:
        c = self.canvas
        z, FW, FH, vx0, vy0, box = self._zoom_view(W, H)
        frame = np.empty((H, W, 3), dtype=np.uint8)
        frame[:] = _GRID_RGB
        bx0, by0, bx1, by1 = box
        # 1) Stand-in straight away: the screen-size render, enlarged.
        base = self.rgb if not self.show_before and not self.rgb_crop_mode else None
        if base is not None:
            k = base.shape[1] / FW
            sub = base[int(by0 * k):max(int(by0 * k) + 1, int(np.ceil(by1 * k))),
                       int(bx0 * k):max(int(bx0 * k) + 1, int(np.ceil(bx1 * k)))]
            size = (max(1, int(round((bx1 - bx0) * z))), max(1, int(round((by1 - by0) * z))))
            _paste(frame, cv2.resize(sub, size, interpolation=cv2.INTER_LINEAR),
                   int(round((bx0 - vx0) * z)), int(round((by0 - vy0) * z)))
        # 2) The sharp full-resolution render on top (even if it's for a slightly different area or edit).
        key = (box, z, self.show_before, dv.settings_hash(self._view_settings().to_json()))
        sharp = False
        if self.zoom_img is not None and self.zoom_img[2] == z:
            k_old, ob, _z, img = self.zoom_img
            _paste(frame, img, int(round((ob[0] - vx0) * z)), int(round((ob[1] - vy0) * z)))
            sharp = k_old == key
        if self.clip_overlay and not self.show_before:
            frame = _clip_marks(frame)
        self._tk_img = ImageTk.PhotoImage(Image.fromarray(frame))
        c.create_image(0, 0, image=self._tk_img, anchor="nw")
        if not sharp:
            self._request_zoom(key, box, z)
        # 3) Labels and the navigator.
        if self.show_before:
            self._badge(px(12), px(12), "BEFORE", fg=T.ACC_TEXT, bg=T.ACC)
        if self._zoom_error:
            self._badge(W // 2, px(14), f"Full size unavailable: {self._zoom_error}", anchor="n", fg=T.REJECT)
        elif not sharp:
            self._badge(W // 2, px(14), "Rendering full resolution…" if self._full_ready
                        else "Loading full resolution…", anchor="n", fg=T.MUTE)
        self._badge(W - px(12), H - px(12), f"{z * 100:.0f}%   ·   click to fit, drag to move", anchor="se")
        self._draw_navigator(W, H, FW, FH, vx0, vy0, z)

    def _prefetch_full(self) -> None:
        """Decode the full-resolution image in the background (a 1x1 zoom render forces the load)."""
        if self.photo is None or self.src is None or self._full_ready:
            return
        self._zseq += 1
        self.renderer.zoom((self.token, self._zseq, self.photo, self.settings.copy(), (0, 0, 1, 1), 1.0, None))

    def _request_zoom(self, key, box, z) -> None:
        if key == self._zoom_req_key or self.photo is None:
            return
        self._zoom_req_key = key
        self._zseq += 1
        self.renderer.zoom((self.token, self._zseq, self.photo, self._view_settings().copy(), box, z, key))

    def _draw_navigator(self, W, H, FW, FH, vx0, vy0, z) -> None:
        if self.rgb is None or (W / z >= FW and H / z >= FH):
            return
        h, w = self.rgb.shape[:2]
        s = min(px(NAV_SIZE), int(min(W, H) * 0.25)) / max(w, h)
        nw, nh = max(1, int(w * s)), max(1, int(h * s))
        cache = getattr(self, "_nav_cache", None)
        if cache is None or cache[0] is not self.rgb or cache[1] != (nw, nh):
            small = cv2.resize(self.rgb, (nw, nh), interpolation=cv2.INTER_AREA)
            self._nav_cache = (self.rgb, (nw, nh), ImageTk.PhotoImage(Image.fromarray(small)))
        x0, y0 = px(14), H - px(14) - nh
        c = self.canvas
        c.create_rectangle(x0 - 2, y0 - 2, x0 + nw + 2, y0 + nh + 2, fill="#000000", outline=T.LINE)
        c.create_image(x0, y0, image=self._nav_cache[2], anchor="nw")
        rx0 = x0 + max(0.0, vx0) / FW * nw
        ry0 = y0 + max(0.0, vy0) / FH * nh
        rx1 = x0 + min(FW, vx0 + W / z) / FW * nw
        ry1 = y0 + min(FH, vy0 + H / z) / FH * nh
        c.create_rectangle(rx0, ry0, rx1, ry1, outline="#000000", width=3)
        c.create_rectangle(rx0, ry0, rx1, ry1, outline=T.ACC, width=1)
        self._nav_rect = (x0, y0, x0 + nw, y0 + nh)

    def _in_nav(self, x, y) -> bool:
        x0, y0, x1, y1 = self._nav_rect
        return x0 - 4 <= x <= x1 + 4 and y0 - 4 <= y <= y1 + 4

    def _nav_jump(self, x, y) -> None:
        if self._nav_rect is None:
            return
        x0, y0, x1, y1 = self._nav_rect
        self.zoom_center = (min(1.0, max(0.0, (x - x0) / max(1, x1 - x0))), min(1.0, max(0.0, (y - y0) / max(1, y1 - y0))))
        self.display()

    # ================================================================ looks
    def _preview_look(self, name: str) -> None:
        look = lk.all_looks().get(name)
        if look is None or self.src is None:
            return
        self._preview_settings = dv.EditSettings.from_json(lk.apply_look(self.settings.to_json(), look))
        self.status.configure(text=f"Preview: {name} - click to apply")
        self.request_render(fast=True)

    def _end_preview(self) -> None:
        if self._preview_settings is None:
            return
        self._preview_settings = None
        self.status.configure(text="")
        self.request_render()

    def apply_look(self, name: str) -> None:
        look = lk.all_looks().get(name)
        if look is None or self.photo is None:
            return
        self._preview_settings = None
        self._apply(dv.EditSettings.from_json(lk.apply_look(self.settings.to_json(), look)), f"Look: {name}")

    def save_look(self) -> None:
        from tkinter import simpledialog

        if self.settings.without_geometry().is_default:
            return self.app.toast("Make some colour or tone changes first, then save them as a look.", "info")
        name = simpledialog.askstring("Save look", "Name for this look:", parent=self)
        if not name:
            return
        saved = lk.save_user_look(name, self.settings.to_json())
        self.populate_looks()
        self.app.toast(f"Saved look \"{saved}\". It's also in Cull › right-click › Edits › Apply look.", "ok")

    def _look_menu(self, e, name: str) -> None:
        m = tk.Menu(self, tearoff=0, bg=T.SURF, fg=T.TEXT, activebackground=T.ACC_DIM, activeforeground=T.TEXT)
        m.add_command(label=f"Apply \"{name}\"", command=lambda: self.apply_look(name))
        m.add_command(label="Update with current settings",
                      command=lambda: (lk.save_user_look(name, self.settings.to_json()), self.populate_looks()))
        m.add_command(label="Delete", command=lambda: (lk.delete_user_look(name), self.populate_looks()))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def auto_straighten(self) -> None:
        if self.src is None:
            return
        a = dv.auto_straighten(self.src, self.settings)
        if a is None:
            return self.app.toast("No clear horizon or vertical lines found to level this photo by.", "info")
        s = self.settings.copy()
        s.straighten = a
        self._apply(s, f"Levelled: straighten {a:+.1f}°")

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
