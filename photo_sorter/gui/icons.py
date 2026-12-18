"""A small set of line icons, drawn with Pillow so they look the same on every system.

Unicode symbols (⤓ ▦ ◐ …) come from whatever font Windows picks, at mismatched sizes and weights.
These are drawn on a 24-unit grid, 4x supersampled and scaled down, so the strokes are crisp at any
display scale. Each icon is cached per (name, size, colour).
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Callable, Dict, List, Sequence, Tuple

from PIL import Image, ImageDraw, ImageTk

SS = 4  # supersampling factor
Point = Tuple[float, float]


def _cache(master: tk.Misc) -> Dict[tuple, ImageTk.PhotoImage]:
    """Images belong to one Tk interpreter, so each root window keeps its own cache."""
    root = master._root()
    cache = getattr(root, "_icon_cache", None)
    if cache is None:
        cache = root._icon_cache = {}  # type: ignore[attr-defined]
    return cache


class _Pen:
    """Draws in 24-unit icon coordinates onto a supersampled RGBA canvas."""

    def __init__(self, size: int, color: str, stroke: float):
        self.n = size * SS
        self.k = self.n / 24.0
        self.color = color
        self.w = max(1, round(stroke * self.k))
        self.img = Image.new("RGBA", (self.n, self.n), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def _p(self, pt: Point) -> Tuple[float, float]:
        return pt[0] * self.k, pt[1] * self.k

    def _cap(self, pt: Point) -> None:
        x, y = self._p(pt)
        r = self.w / 2.0
        self.d.ellipse((x - r, y - r, x + r, y + r), fill=self.color)

    def line(self, *pts: Point) -> None:
        self.d.line([self._p(p) for p in pts], fill=self.color, width=self.w, joint="curve")
        for p in pts:  # round caps and joins
            self._cap(p)

    def rect(self, x0: float, y0: float, x1: float, y1: float, r: float = 2.0, fill: bool = False) -> None:
        box = (x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k)
        if fill:
            self.d.rounded_rectangle(box, radius=r * self.k, fill=self.color)
        else:
            self.d.rounded_rectangle(box, radius=r * self.k, outline=self.color, width=self.w)

    def circle(self, cx: float, cy: float, r: float, fill: bool = False) -> None:
        box = ((cx - r) * self.k, (cy - r) * self.k, (cx + r) * self.k, (cy + r) * self.k)
        if fill:
            self.d.ellipse(box, fill=self.color)
        else:
            self.d.ellipse(box, outline=self.color, width=self.w)

    def arc(self, cx: float, cy: float, r: float, start: float, end: float) -> None:
        """Arc in degrees, 0 = 3 o'clock, clockwise (Pillow's convention)."""
        pts = [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
               for a in _frange(start, end, 6.0)]
        self.line(*pts)

    def polygon(self, pts: Sequence[Point]) -> None:
        self.d.polygon([self._p(p) for p in pts], fill=self.color)

    def result(self, size: int) -> Image.Image:
        return self.img.resize((size, size), Image.LANCZOS)


def _frange(a: float, b: float, step: float) -> List[float]:
    n = max(2, int(abs(b - a) / step) + 1)
    return [a + (b - a) * i / (n - 1) for i in range(n)]


# ---------------------------------------------------------------- icon shapes
def _import(p: _Pen) -> None:
    p.line((4, 14), (4, 19), (20, 19), (20, 14))
    p.line((12, 4), (12, 14))
    p.line((8, 10.5), (12, 14.5), (16, 10.5))


def _cull(p: _Pen) -> None:
    for x, y in ((4, 4), (13.5, 4), (4, 13.5), (13.5, 13.5)):
        p.rect(x, y, x + 6.5, y + 6.5, r=1.5)


def _edit(p: _Pen) -> None:
    for y, knob in ((6, 15), (12, 8), (18, 13)):
        p.line((4, y), (knob - 2.6, y))
        p.line((knob + 2.6, y), (20, y))
        p.circle(knob, y, 2.2)


def _groups(p: _Pen) -> None:
    p.rect(8.5, 8.5, 20, 20, r=2)
    p.line((4, 15.5), (4, 6), (6, 4), (15.5, 4))


def _auto(p: _Pen) -> None:
    p.line((4, 20), (13, 11))
    p.polygon([(17, 2.5), (18.3, 5.7), (21.5, 7), (18.3, 8.3), (17, 11.5), (15.7, 8.3), (12.5, 7), (15.7, 5.7)])
    p.polygon([(7, 3), (7.8, 5.2), (10, 6), (7.8, 6.8), (7, 9), (6.2, 6.8), (4, 6), (6.2, 5.2)])


def _insights(p: _Pen) -> None:
    p.line((6, 19.5), (6, 13))
    p.line((12, 19.5), (12, 5))
    p.line((18, 19.5), (18, 10))


def _organize(p: _Pen) -> None:
    p.line((3.5, 18), (3.5, 6.5), (4.5, 5.5), (9.5, 5.5), (11.5, 8), (19.5, 8), (20.5, 9), (20.5, 18),
           (19.5, 19), (4.5, 19), (3.5, 18))


def _export(p: _Pen) -> None:
    p.line((5, 12), (5, 19), (6, 20), (18, 20), (19, 19), (19, 12))
    p.line((12, 3.5), (12, 14.5))
    p.line((8, 7.5), (12, 3.5), (16, 7.5))


def _history(p: _Pen) -> None:
    p.arc(12, 12, 8, -160, 160)
    p.line((3.2, 6.5), (4.5, 9.3), (7.4, 8.4))
    p.line((12, 8), (12, 12), (14.8, 13.8))


def _settings(p: _Pen) -> None:
    pts = []
    teeth = 8
    for i in range(teeth * 4):
        a = math.radians(i * 360 / (teeth * 4) - 90 + 360 / (teeth * 8))
        r = 9.2 if (i % 4) in (1, 2) else 7.0
        pts.append((12 + r * math.cos(a), 12 + r * math.sin(a)))
    p.line(*pts, pts[0])
    p.circle(12, 12, 3)


def _help(p: _Pen) -> None:
    p.circle(12, 12, 9)
    p.arc(12, 9.6, 2.8, 180, 360)
    p.arc(12, 9.6, 2.8, 0, 70)
    p.line((13, 12.2), (12, 13.3), (12, 14))
    p.circle(12, 17, 0.9, fill=True)


def _search(p: _Pen) -> None:
    p.circle(10.5, 10.5, 6)
    p.line((15, 15), (20, 20))


def _check(p: _Pen) -> None:
    p.line((5.5, 12.5), (10, 17), (18.5, 7.5))


def _cross(p: _Pen) -> None:
    p.line((6.5, 6.5), (17.5, 17.5))
    p.line((17.5, 6.5), (6.5, 17.5))


def _star(p: _Pen) -> None:
    pts = []
    for i in range(10):
        r = 9.5 if i % 2 == 0 else 4.2
        a = math.radians(-90 + i * 36)
        pts.append((12 + r * math.cos(a), 12.8 + r * math.sin(a)))
    p.polygon(pts)


def _folder_open(p: _Pen) -> None:
    p.line((3.5, 17.5), (3.5, 6.5), (4.5, 5.5), (9.5, 5.5), (11.5, 8), (18, 8), (19, 9), (19, 10.5))
    p.line((3.5, 18.5), (6.5, 11.5), (21, 11.5), (18, 18.5), (3.5, 18.5))


def _command(p: _Pen) -> None:
    p.rect(3.5, 5, 20.5, 19, r=2.5)
    p.line((7.5, 10), (10, 12), (7.5, 14))
    p.line((12, 14.5), (16.5, 14.5))


def _eye(p: _Pen) -> None:
    p.arc(12, 19, 11, 218, 322)
    p.arc(12, 5, 11, 38, 142)
    p.circle(12, 12, 2.8)


def _rotate(p: _Pen, left: bool) -> None:
    if left:
        p.arc(12, 13, 7, 200, 470)
        p.line((5.5, 5.5), (5.4, 10.6), (10.4, 10.3))
    else:
        p.arc(12, 13, 7, 70, 340)
        p.line((18.5, 5.5), (18.6, 10.6), (13.6, 10.3))


def _flip(p: _Pen) -> None:
    p.line((12, 3.5), (12, 20.5))
    p.line((9, 7), (3.5, 18), (9, 18), (9, 7))
    p.polygon([(15, 7), (20.5, 18), (15, 18)])


def _swap(p: _Pen) -> None:
    p.rect(4, 7, 14, 20, r=1.5)
    p.line((14, 4), (18.5, 4), (20, 5.5), (20, 10))
    p.line((17.5, 8), (20, 10.5), (22.5, 8))


def _refresh(p: _Pen) -> None:
    p.arc(12, 12, 7.5, -40, 250)
    p.line((18.2, 3.6), (17.75, 7.18), (14.2, 6.7))


def _crop(p: _Pen) -> None:
    p.line((7, 2.5), (7, 17), (21.5, 17))
    p.line((2.5, 7), (17, 7), (17, 21.5))


def _compare(p: _Pen) -> None:
    p.circle(12, 12, 8.5)
    p.d.pieslice((3.5 * p.k, 3.5 * p.k, 20.5 * p.k, 20.5 * p.k), 90, 270, fill=p.color)


def _logo(p: _Pen) -> None:
    """Aperture: six blades around an open centre."""
    p.circle(12, 12, 9.5)
    for i in range(6):
        a = math.radians(i * 60 + 15)
        b = math.radians(i * 60 + 15 + 100)
        p.line((12 + 3.6 * math.cos(a), 12 + 3.6 * math.sin(a)), (12 + 9.3 * math.cos(b), 12 + 9.3 * math.sin(b)))


def _sparkle(p: _Pen) -> None:
    p.polygon([(12, 3), (14, 10), (21, 12), (14, 14), (12, 21), (10, 14), (3, 12), (10, 10)])


_SHAPES: Dict[str, Callable[[_Pen], None]] = {
    "import": _import, "cull": _cull, "edit": _edit, "groups": _groups, "auto": _auto,
    "insights": _insights, "organize": _organize, "export": _export, "history": _history,
    "settings": _settings, "help": _help, "search": _search, "check": _check, "cross": _cross,
    "star": _star, "folder": _folder_open, "command": _command, "eye": _eye,
    "rotate-left": lambda p: _rotate(p, True), "rotate-right": lambda p: _rotate(p, False), "flip": _flip,
    "swap": _swap, "refresh": _refresh, "crop": _crop, "compare": _compare, "logo": _logo, "sparkle": _sparkle,
}
NAMES = tuple(_SHAPES)


def render(name: str, size: int, color: str, stroke: float = 1.7) -> Image.Image:
    """The icon as an RGBA Pillow image (``size`` x ``size`` pixels)."""
    pen = _Pen(size, color, stroke * 24.0 / max(16, min(32, size)) if size < 20 else stroke)
    _SHAPES[name](pen)
    return pen.result(size)


def get(master: tk.Misc, name: str, size: int, color: str) -> ImageTk.PhotoImage:
    """A cached Tk image of icon ``name``."""
    key = (name, size, color)
    cache = _cache(master)
    img = cache.get(key)
    if img is None:
        img = ImageTk.PhotoImage(render(name, size, color), master=master)
        cache[key] = img
    return img


# ---------------------------------------------------------------- check boxes and radio buttons
def _indicator(kind: str, size: int, gap: int, on: bool, box: str, fill: str, mark: str,
               mixed: bool = False) -> Image.Image:
    n = size * SS
    img = Image.new("RGBA", ((size + gap) * SS, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(SS, round(1.25 * SS * size / 16))
    pad = w / 2 + SS * 0.5
    if kind == "check":
        r = 3.2 * n / 16
        if on:
            d.rounded_rectangle((pad, pad, n - pad, n - pad), radius=r, fill=fill)
            pts = ([(0.3 * n, 0.5 * n), (0.7 * n, 0.5 * n)] if mixed
                   else [(0.27 * n, 0.52 * n), (0.43 * n, 0.68 * n), (0.74 * n, 0.35 * n)])
            d.line(pts, fill=mark, width=round(w * 1.35), joint="curve")
            for x, y in (pts[0], pts[-1]):
                rr = w * 1.35 / 2
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=mark)
        else:
            d.rounded_rectangle((pad, pad, n - pad, n - pad), radius=r, outline=box, width=w)
    else:
        d.ellipse((pad, pad, n - pad, n - pad), outline=fill if on else box, width=w)
        if on:
            c, rr = n / 2, n * 0.21
            d.ellipse((c - rr, c - rr, c + rr, c + rr), fill=fill)
    return img.resize((size + gap, size), Image.LANCZOS)


def indicator_images(master: tk.Misc, size: int, gap: int, box: str, box_hover: str, fill: str, mark: str,
                     disabled: str) -> Dict[str, ImageTk.PhotoImage]:
    """Images for the ttk check box and radio button indicators, keyed e.g. 'check-on', 'radio-hover'."""
    out = {}
    for kind in ("check", "radio"):
        variants = {
            "off": (False, box, fill), "hover": (False, box_hover, fill), "on": (True, box, fill),
            "disabled": (False, disabled, disabled), "disabled-on": (True, disabled, disabled),
        }
        for state, (on, b, f) in variants.items():
            key = f"{kind}-{state}"
            out[key] = ImageTk.PhotoImage(_indicator(kind, size, gap, on, b, f, mark), master=master)
    out["check-mixed"] = ImageTk.PhotoImage(_indicator("check", size, gap, True, box, fill, mark, mixed=True),
                                            master=master)
    _cache(master).update({("indicator", k, size): v for k, v in out.items()})  # keep references alive
    return out
