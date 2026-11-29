"""Editing widgets: Lightroom-style sliders and a live RGB histogram."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional, Tuple

import numpy as np

from . import theme as T
from .theme import px

# Track gradients for sliders whose direction means a colour.
GRADIENTS = {
    "temp": ("#4a7fd6", "#d8c24a"),
    "tint": ("#4fae4f", "#c454c4"),
    "saturation": ("#77777c", "#e0533f"),
    "vibrance": ("#77777c", "#d77ad8"),
}
_RAINBOW = ("#e5534b", "#e3c341", "#3fb96b", "#3fc1c9", "#4a8cff", "#a371f7", "#e5534b")
GRADIENTS["grade_shadow_hue"] = GRADIENTS["grade_highlight_hue"] = _RAINBOW


def _band_gradients() -> None:
    from ..core.develop import BANDS

    cols = [b[3] for b in BANDS]
    for i, (key, _label, _c, col) in enumerate(BANDS):
        prev_col, next_col = cols[i - 1], cols[(i + 1) % len(cols)]
        GRADIENTS[f"hue_{key}"] = (T.lerp_color(col, prev_col, 0.8), col, T.lerp_color(col, next_col, 0.8))
        GRADIENTS[f"sat_{key}"] = ("#77777c", col)
        GRADIENTS[f"lum_{key}"] = (T.lerp_color(col, "#000000", 0.75), col, T.lerp_color(col, "#ffffff", 0.7))


_band_gradients()


def _gradient_color(stops, t: float) -> str:
    """Colour at ``t`` (0-1) along evenly spaced ``stops``."""
    if len(stops) == 1:
        return stops[0]
    pos = t * (len(stops) - 1)
    i = min(len(stops) - 2, int(pos))
    return T.lerp_color(stops[i], stops[i + 1], pos - i)


class EditSlider(tk.Frame):
    """Label + value + a canvas track. Drag to set, double-click to reset, click the value to type one.

    ``on_change(key, value, final)`` is called while dragging (final=False) and once on release (final=True).
    """

    def __init__(self, parent, key: str, label: str, lo: float, hi: float, step: float, fmt: str,
                 on_change: Callable[[str, float, bool], None], default: float = 0.0, tip: str = "",
                 bg: str = T.PANEL):
        super().__init__(parent, bg=bg)
        self.key, self.lo, self.hi, self.step, self.fmt = key, lo, hi, step, fmt
        self.default, self.on_change = default, on_change
        self.value = default
        self._bg = bg
        top = tk.Frame(self, bg=bg)
        top.pack(fill="x")
        self.label = tk.Label(top, text=label, bg=bg, fg=T.MUTE, font=T.font("small"), anchor="w", cursor="hand2")
        self.label.pack(side="left")
        self.val = tk.Label(top, text="", bg=bg, fg=T.TEXT, font=T.font("small"), anchor="e", cursor="xterm",
                            width=7)
        self.val.pack(side="right")
        self.canvas = tk.Canvas(self, height=px(16), bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack(fill="x", pady=(0, px(4)))
        self.canvas.bind("<Configure>", lambda e: self._draw())
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        for w in (self.label, self.canvas):
            w.bind("<Double-Button-1>", lambda e: self.reset())
        self.val.bind("<Button-1>", self._edit_value)
        self.label.bind("<Enter>", lambda e: self.label.configure(fg=T.TEXT))
        self.label.bind("<Leave>", lambda e: self.label.configure(fg=T.MUTE if self.value == self.default else T.TEXT))
        if tip:
            T.tip(self.label, tip + "\nDouble-click to reset.")
        self._dragging = False
        self._entry: Optional[tk.Entry] = None
        self.set(default)

    # ------------------------------------------------------------ value
    def set(self, v: float, draw: bool = True) -> None:
        self.value = max(self.lo, min(self.hi, float(v)))
        self.val.configure(text=self.fmt.format(self.value) if self.value or self.lo < 0 else self.fmt.format(0))
        self.label.configure(fg=T.MUTE if self.value == self.default else T.TEXT)
        if draw:
            self._draw()

    def reset(self) -> None:
        self.set(self.default)
        self.on_change(self.key, self.value, True)

    def _snap(self, v: float) -> float:
        v = round(v / self.step) * self.step
        # A little magnetism around the default makes it easy to get back to zero.
        if abs(v - self.default) < (self.hi - self.lo) * 0.012:
            v = self.default
        return max(self.lo, min(self.hi, v))

    # ------------------------------------------------------------ drawing
    def _geom(self) -> Tuple[int, int, int]:
        w = max(10, self.canvas.winfo_width())
        pad = px(7)
        return pad, w - pad, max(4, self.canvas.winfo_height()) // 2

    def _x(self, v: float) -> float:
        x0, x1, _ = self._geom()
        return x0 + (v - self.lo) / (self.hi - self.lo) * (x1 - x0)

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        x0, x1, cy = self._geom()
        th = px(2)
        grad = GRADIENTS.get(self.key)
        if grad:
            n = 24
            for i in range(n):
                a, b = x0 + (x1 - x0) * i / n, x0 + (x1 - x0) * (i + 1) / n
                c.create_rectangle(a, cy - th, b + 1, cy + th, fill=_gradient_color(grad, i / (n - 1)), width=0)
        else:
            c.create_rectangle(x0, cy - th + 1, x1, cy + th - 1, fill=T.SURF2, width=0)
            zx = self._x(self.default if self.lo < self.default < self.hi else self.lo)
            vx = self._x(self.value)
            if abs(vx - zx) > 0.5:
                c.create_rectangle(min(zx, vx), cy - th, max(zx, vx), cy + th, fill=T.ACC_DIM, width=0)
        if self.lo < self.default < self.hi:
            zx = self._x(self.default)
            c.create_line(zx, cy - px(5), zx, cy + px(5), fill=T.FAINT)
        vx = self._x(self.value)
        r = px(6) if self._dragging else px(5)
        on = self.value != self.default
        c.create_oval(vx - r, cy - r, vx + r, cy + r, fill=T.ACC if on or self._dragging else T.TEXT,
                      outline=self._bg, width=px(2))

    # ------------------------------------------------------------ interaction
    def _value_at(self, x: float) -> float:
        x0, x1, _ = self._geom()
        t = (x - x0) / max(1, (x1 - x0))
        return self._snap(self.lo + max(0.0, min(1.0, t)) * (self.hi - self.lo))

    def _press(self, e) -> None:
        self._dragging = True
        self._grab_dx = 0.0
        vx = self._x(self.value)
        if abs(e.x - vx) <= px(8):
            self._grab_dx = vx - e.x  # grabbed the knob: don't jump
        else:
            self.set(self._value_at(e.x))
            self.on_change(self.key, self.value, False)
        self._draw()

    def _drag(self, e) -> None:
        if not self._dragging:
            return
        fine = bool(e.state & 0x1)  # Shift = fine adjustment
        if fine:
            x0, x1, _ = self._geom()
            v = self.value + (e.x - getattr(self, "_last_x", e.x)) / max(1, (x1 - x0)) * (self.hi - self.lo) * 0.2
            v = max(self.lo, min(self.hi, round(v / self.step) * self.step))
        else:
            v = self._value_at(e.x + self._grab_dx)
        self._last_x = e.x
        if v != self.value:
            self.set(v)
            self.on_change(self.key, self.value, False)

    def _release(self, _e) -> None:
        if self._dragging:
            self._dragging = False
            self._last_x = None
            self._draw()
            self.on_change(self.key, self.value, True)

    def _edit_value(self, _e) -> None:
        if self._entry is not None:
            return
        e = tk.Entry(self.val.master, width=7, bg=T.SURF, fg=T.TEXT, insertbackground=T.TEXT, relief="flat",
                     font=T.font("small"), justify="right")
        e.insert(0, f"{self.value:g}")
        e.select_range(0, "end")
        e.place(in_=self.val, relx=1.0, rely=0.5, anchor="e")
        e.focus_set()
        self._entry = e

        def done(commit: bool):
            if self._entry is None:
                return
            txt = e.get().replace("°", "").replace("+", "").strip()
            self._entry = None
            e.destroy()
            if commit:
                try:
                    self.set(float(txt))
                    self.on_change(self.key, self.value, True)
                except ValueError:
                    pass

        e.bind("<Return>", lambda ev: done(True))
        e.bind("<KP_Enter>", lambda ev: done(True))
        e.bind("<Escape>", lambda ev: done(False))
        e.bind("<FocusOut>", lambda ev: done(True))


class Histogram(tk.Canvas):
    """RGB + luminance histogram with clipping indicators in the corners."""

    BINS = 128

    def __init__(self, parent, height: int = 96, on_clip_click: Optional[Callable[[], None]] = None):
        super().__init__(parent, height=px(height), bg=T.GRID_BG, highlightthickness=0, bd=0)
        self.data: Optional[Tuple[np.ndarray, ...]] = None
        self.clip = (0.0, 0.0)
        self.clip_on = False
        self.on_clip_click = on_clip_click
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._click)

    @staticmethod
    def compute(rgb: np.ndarray, bins: int = BINS) -> Tuple[Tuple[np.ndarray, ...], Tuple[float, float]]:
        """(r, g, b, luminance) histograms and (shadow %, highlight %) clipped. Runs off the UI thread."""
        step = max(1, int((rgb.shape[0] * rgb.shape[1] / 250_000) ** 0.5))
        a = rgb[::step, ::step].reshape(-1, 3)
        q = (a.astype(np.uint16) * bins) >> 8
        hs = [np.bincount(q[:, i], minlength=bins).astype(np.float32) for i in range(3)]
        lum = ((a[:, 0].astype(np.uint32) * 54 + a[:, 1].astype(np.uint32) * 183 + a[:, 2].astype(np.uint32) * 19)
               >> 8).astype(np.uint16)
        hs.append(np.bincount((lum * bins) >> 8, minlength=bins).astype(np.float32))
        lo = float(np.mean(a.max(axis=1) <= 2)) * 100
        hi = float(np.mean(a.max(axis=1) >= 254)) * 100
        return tuple(hs), (lo, hi)

    def set(self, data, clip) -> None:
        self.data, self.clip = data, clip
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        W, H = self.winfo_width(), self.winfo_height()
        if W < 10:
            return
        for i in (1, 2, 3):
            x = W * i / 4
            self.create_line(x, 0, x, H, fill="#1a1b1f")
        if self.data is None:
            return
        r, g, b, lum = self.data
        # Ignore the very ends when scaling so a clipped spike doesn't flatten everything else.
        peak = max(1.0, float(max(h[2:-2].max() for h in self.data)) * 1.05)
        n = len(lum)

        def pts(h):
            out = [0, H]
            for i, v in enumerate(h):
                out += [i * (W - 1) / (n - 1), H - min(1.0, v / peak) * (H - px(4))]
            return out + [W, H]

        self.create_polygon(pts(lum), fill="#3b3d45", outline="")
        for h, col in ((r, "#e5534b"), (g, "#3fb96b"), (b, "#4a8cff")):
            p = pts(h)[2:-2]
            self.create_line(p, fill=col, width=1, smooth=False)
        lo, hi = self.clip
        s = px(9)
        self.create_polygon(2, 2, 2 + s, 2, 2, 2 + s, fill=T.INFO if lo > 0.2 else "#2c2e35", outline="")
        self.create_polygon(W - 2, 2, W - 2 - s, 2, W - 2, 2 + s, fill=T.REJECT if hi > 0.1 else "#2c2e35",
                            outline="")
        if self.clip_on:
            self.create_rectangle(1, 1, W - 1, H - 1, outline=T.ACC_DIM)

    def _click(self, e) -> None:
        W = self.winfo_width()
        if self.on_clip_click and (e.x < px(24) or e.x > W - px(24)) and e.y < px(24):
            self.on_clip_click()


class IconButton(tk.Label):
    """Flat text/icon button with hover, for toolbars."""

    def __init__(self, parent, text: str, command: Callable, tip: str = "", bg: str = T.PANEL, fg: str = T.MUTE,
                 font: str = "body", padx: int = 9, pady: int = 4):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=T.font(font), padx=px(padx), pady=px(pady),
                         cursor="hand2")
        self._bg, self._fg, self.command = bg, fg, command
        self.active = False
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self.configure(bg=T.SURF2 if not self.active else T.ACC, fg=T.TEXT if not self.active else T.ACC_TEXT))
        self.bind("<Leave>", lambda e: self._paint())
        if tip:
            T.tip(self, tip)

    def set_active(self, on: bool) -> None:
        self.active = on
        self._paint()

    def _paint(self) -> None:
        self.configure(bg=T.ACC if self.active else self._bg, fg=T.ACC_TEXT if self.active else self._fg)
