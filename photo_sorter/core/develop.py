"""
Non-destructive photo editing ("Develop"): Lightroom-style sliders, Auto tone and
Auto white balance, crop / straighten - applied when you export JPEGs.

* Edits are a small dict of slider values stored with the photo's decisions
  (``library_state.json``), never written into the original file.
* RAW files (CR2, NEF, ARW...) are developed from the sensor data in 16-bit
  linear light, so highlights the camera JPEG clipped can be pulled back and
  white balance behaves like it does in Lightroom. JPEG/PNG/HEIC are
  linearised and run through the same pipeline (with no edits they come out
  unchanged).
* The pipeline works on horizontal strips with a few low-resolution "guide"
  maps (local brightness, haze) computed once, so a 30 MP export needs a few
  hundred MB instead of several GB, and the preview at screen size takes
  ~50-150 ms.

Pure engine: numpy + OpenCV, no UI code.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from . import image_loader
from .constants import RAW_EXTS

GAMMA = 2.2
# Extra exposure given to RAW data so "as shot" looks about as bright as the camera's own JPEG.
RAW_BASELINE_EV = 1.2
# Mild S-curve built into the RAW rendering (camera JPEGs have one too); same scale as the Contrast slider / 100.
RAW_BASE_CONTRAST = 0.28
RAW_BLACK_POINT = 0.025  # small black point so RAW shadows aren't milky
RAW_BASE_SATURATION = 1.12
_LUM = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_GUIDE_DIM = 320  # long edge of the low-resolution guide maps


# ---------------------------------------------------------------- settings

@dataclass(frozen=True)
class Slider:
    key: str
    label: str
    lo: float
    hi: float
    step: float
    group: str
    tip: str = ""
    fmt: str = "{:+.0f}"


SLIDERS: List[Slider] = [
    Slider("temp", "Temperature", -100, 100, 1, "White balance", "Cooler (blue) ← → warmer (yellow)"),
    Slider("tint", "Tint", -100, 100, 1, "White balance", "Greener ← → more magenta"),
    Slider("exposure", "Exposure", -4, 4, 0.05, "Light", "Overall brightness in stops (EV)", "{:+.2f}"),
    Slider("contrast", "Contrast", -100, 100, 1, "Light"),
    Slider("highlights", "Highlights", -100, 100, 1, "Light", "Pull back (left) or brighten the bright areas"),
    Slider("shadows", "Shadows", -100, 100, 1, "Light", "Open up (right) or deepen the dark areas"),
    Slider("whites", "Whites", -100, 100, 1, "Light", "Sets the brightest point"),
    Slider("blacks", "Blacks", -100, 100, 1, "Light", "Sets the darkest point"),
    Slider("clarity", "Clarity", -100, 100, 1, "Presence", "Mid-tone local contrast (punch / softness)"),
    Slider("dehaze", "Dehaze", -100, 100, 1, "Presence", "Cuts through haze, or adds atmosphere"),
    Slider("vibrance", "Vibrance", -100, 100, 1, "Presence", "Boosts muted colours more than strong ones"),
    Slider("saturation", "Saturation", -100, 100, 1, "Presence"),
    Slider("sharpen", "Sharpening", 0, 150, 1, "Detail", "Edge sharpening (best judged at 100%)", "{:.0f}"),
    Slider("denoise", "Noise reduction", 0, 100, 1, "Detail", "Smooths grain in flat areas", "{:.0f}"),
    Slider("color_denoise", "Colour noise", 0, 100, 1, "Detail", "Removes coloured speckles (high ISO)",
           "{:.0f}"),
    Slider("grade_shadow_hue", "Shadows hue", 0, 360, 1, "Colour grading", "Colour added to the shadows", "{:.0f}°"),
    Slider("grade_shadow_sat", "Shadows amount", 0, 100, 1, "Colour grading", "", "{:.0f}"),
    Slider("grade_highlight_hue", "Highlights hue", 0, 360, 1, "Colour grading", "Colour added to the highlights",
           "{:.0f}°"),
    Slider("grade_highlight_sat", "Highlights amount", 0, 100, 1, "Colour grading", "", "{:.0f}"),
    Slider("grade_balance", "Balance", -100, 100, 1, "Colour grading",
           "Moves the split between shadows and highlights"),
    Slider("vignette", "Vignette", -100, 100, 1, "Effects", "Darken (left) or lighten the corners"),
    Slider("grain", "Grain", 0, 100, 1, "Effects", "Film-like grain (looks the same at any export size)", "{:.0f}"),
    Slider("straighten", "Straighten", -45, 45, 0.1, "Crop", "Rotate by a few degrees; the edges are cropped",
           "{:+.1f}°"),
]
# Colour mixer (HSL): eight hue bands like Lightroom's, each with hue / saturation / luminance.
BANDS: List[Tuple[str, str, float, str]] = [
    ("red", "Red", 0, "#e5534b"),
    ("orange", "Orange", 30, "#ef8a3a"),
    ("yellow", "Yellow", 60, "#e3c341"),
    ("green", "Green", 120, "#3fb96b"),
    ("aqua", "Aqua", 180, "#3fc1c9"),
    ("blue", "Blue", 240, "#4a8cff"),
    ("purple", "Purple", 270, "#8a63e6"),
    ("magenta", "Magenta", 300, "#d455c8"),
]
_BAND_CENTERS = np.array([b[2] for b in BANDS] + [360.0], dtype=np.float32)
HSL_SLIDERS: List[Slider] = [
    Slider(f"{kind}_{key}", label, -100, 100, 1, "Colour mixer")
    for kind in ("hue", "sat", "lum") for key, label, _c, _col in BANDS
]
HSL_KEYS = tuple(sl.key for sl in HSL_SLIDERS)
GRADE_KEYS = ("grade_shadow_hue", "grade_shadow_sat", "grade_highlight_hue", "grade_highlight_sat", "grade_balance")
SLIDER_BY_KEY = {s.key: s for s in SLIDERS + HSL_SLIDERS}
TONE_KEYS = ("exposure", "contrast", "highlights", "shadows", "whites", "blacks")

ASPECTS: Dict[str, Optional[float]] = {
    "Original": None, "Free": 0.0, "1:1": 1.0, "4:5": 4 / 5, "5:7": 5 / 7, "2:3": 2 / 3, "3:4": 3 / 4,
    "9:16": 9 / 16, "16:9": 16 / 9,
}


@dataclass
class EditSettings:
    temp: float = 0.0
    tint: float = 0.0
    exposure: float = 0.0
    contrast: float = 0.0
    highlights: float = 0.0
    shadows: float = 0.0
    whites: float = 0.0
    blacks: float = 0.0
    clarity: float = 0.0
    dehaze: float = 0.0
    vibrance: float = 0.0
    saturation: float = 0.0
    sharpen: float = 0.0
    denoise: float = 0.0
    color_denoise: float = 0.0
    vignette: float = 0.0
    grain: float = 0.0
    bw: bool = False
    grade_shadow_hue: float = 0.0
    grade_shadow_sat: float = 0.0
    grade_highlight_hue: float = 0.0
    grade_highlight_sat: float = 0.0
    grade_balance: float = 0.0
    hue_red: float = 0.0
    hue_orange: float = 0.0
    hue_yellow: float = 0.0
    hue_green: float = 0.0
    hue_aqua: float = 0.0
    hue_blue: float = 0.0
    hue_purple: float = 0.0
    hue_magenta: float = 0.0
    sat_red: float = 0.0
    sat_orange: float = 0.0
    sat_yellow: float = 0.0
    sat_green: float = 0.0
    sat_aqua: float = 0.0
    sat_blue: float = 0.0
    sat_purple: float = 0.0
    sat_magenta: float = 0.0
    lum_red: float = 0.0
    lum_orange: float = 0.0
    lum_yellow: float = 0.0
    lum_green: float = 0.0
    lum_aqua: float = 0.0
    lum_blue: float = 0.0
    lum_purple: float = 0.0
    lum_magenta: float = 0.0
    rotate: int = 0  # quarter turns clockwise
    flip: bool = False  # mirror left-right
    straighten: float = 0.0  # degrees, positive = clockwise
    crop: Optional[Tuple[float, float, float, float]] = None  # x0, y0, x1, y1 (0-1, after rotate/straighten)
    curve: Optional[Tuple[Tuple[float, float], ...]] = None  # tone curve points (input, output), 0-1, ends included
    aspect: str = "Original"  # crop aspect the crop tool keeps (UI only)

    # ---- serialisation
    def to_json(self) -> dict:
        """Only the values that differ from the defaults (so the state file stays small)."""
        out = {}
        default = EditSettings()
        for f in fields(self):
            v = getattr(self, f.name)
            if v == getattr(default, f.name):
                continue
            if f.name == "crop":
                v = [round(float(c), 5) for c in v]
            elif f.name == "curve":
                v = [[round(float(x), 4), round(float(y), 4)] for x, y in v]
            elif isinstance(v, float):
                v = round(v, 4)
            out[f.name] = v
        return out

    @staticmethod
    def from_json(d: Optional[dict]) -> "EditSettings":
        s = EditSettings()
        for k, v in (d or {}).items():
            if not hasattr(s, k):
                continue  # written by a newer version
            try:
                if k == "crop":
                    v = None if v is None else tuple(float(c) for c in v)[:4]
                    if v is not None and (len(v) != 4 or not (v[2] > v[0] and v[3] > v[1])):
                        v = None
                elif k == "curve":
                    v = clean_curve(v)
                elif k == "bw" or k == "flip":
                    v = bool(v)
                elif k == "rotate":
                    v = int(v) % 4
                elif k == "aspect":
                    v = str(v) if str(v) in ASPECTS else "Original"
                else:
                    sl = SLIDER_BY_KEY.get(k)
                    v = float(v)
                    if sl:
                        v = max(sl.lo, min(sl.hi, v))
            except (TypeError, ValueError):
                continue
            setattr(s, k, v)
        return s

    def copy(self) -> "EditSettings":
        return EditSettings.from_json(self.to_json())

    @property
    def is_default(self) -> bool:
        return not any(k != "aspect" for k in self.to_json())

    @property
    def has_mix(self) -> bool:
        return any(getattr(self, k) for k in HSL_KEYS)

    @property
    def has_geometry(self) -> bool:
        return bool(self.rotate or self.flip or abs(self.straighten) > 1e-3 or self.crop)

    def without_geometry(self) -> "EditSettings":
        s = self.copy()
        s.rotate, s.flip, s.straighten, s.crop, s.aspect = 0, False, 0.0, None, "Original"
        return s

    def describe(self) -> str:
        """Short human summary, e.g. 'Exposure +0.40 · Shadows +35 · Crop'."""
        parts = []
        d = self.to_json()
        for sl in SLIDERS:
            if sl.key in d and sl.group != "Colour grading":
                parts.append(f"{sl.label} {sl.fmt.format(d[sl.key])}")
        if any(k in d for k in HSL_KEYS):
            parts.append("Colour mixer")
        if self.grade_shadow_sat or self.grade_highlight_sat:
            parts.append("Colour grading")
        if self.curve:
            parts.append("Tone curve")
        if self.bw:
            parts.append("B&W")
        if self.crop:
            parts.append("Crop")
        if self.rotate or self.flip:
            parts.append("Rotated" if self.rotate else "Flipped")
        return " · ".join(parts)


# ---------------------------------------------------------------- tone curve

CURVE_MAX_POINTS = 12
CURVE_LUT_SIZE = 1024


def clean_curve(points) -> Optional[Tuple[Tuple[float, float], ...]]:
    """Validated tone-curve points: sorted by input, clamped to 0-1, ends at x=0 and x=1, at most
    ``CURVE_MAX_POINTS``; None for a missing, broken or straight (identity) curve."""
    if not points:
        return None
    pts = []
    for pt in points:
        x, y = float(pt[0]), float(pt[1])
        if not (np.isfinite(x) and np.isfinite(y)):
            raise ValueError("curve point is not a number")
        pts.append((min(1.0, max(0.0, x)), min(1.0, max(0.0, y))))
    pts.sort()
    out: List[Tuple[float, float]] = []
    for x, y in pts:  # two points can't share an input value
        if out and x - out[-1][0] < 0.01:
            continue
        out.append((x, y))
    if out[0][0] > 0.0:
        out.insert(0, (0.0, 0.0))
    if out[-1][0] < 1.0:
        out.append((1.0, 1.0))
    if len(out) > CURVE_MAX_POINTS:
        out = out[:CURVE_MAX_POINTS - 1] + [out[-1]]
    if all(abs(x - y) < 1e-4 for x, y in out):
        return None
    return tuple(out)


def _pchip_slopes(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Fritsch-Carlson slopes: a smooth curve through every point that never overshoots between them."""
    h = np.diff(x)
    d = np.diff(y) / h
    m = np.zeros_like(y)
    if len(x) == 2:
        return np.full_like(y, d[0])
    for i in range(1, len(x) - 1):
        if d[i - 1] * d[i] <= 0:
            m[i] = 0.0
        else:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    m[0] = d[0]
    m[-1] = d[-1]
    return m


@functools.lru_cache(maxsize=16)
def curve_lut(points: Tuple[Tuple[float, float], ...], n: int = CURVE_LUT_SIZE) -> np.ndarray:
    """The curve sampled at ``n`` evenly spaced inputs (float32, 0-1)."""
    x = np.array([p[0] for p in points], np.float64)
    y = np.array([p[1] for p in points], np.float64)
    m = _pchip_slopes(x, y)
    t = np.linspace(0.0, 1.0, n)
    i = np.clip(np.searchsorted(x, t, side="right") - 1, 0, len(x) - 2)
    h = x[i + 1] - x[i]
    u = (t - x[i]) / h
    h00, h10 = (1 + 2 * u) * (1 - u) ** 2, u * (1 - u) ** 2
    h01, h11 = u * u * (3 - 2 * u), u * u * (u - 1)
    out = h00 * y[i] + h10 * h * m[i] + h01 * y[i + 1] + h11 * h * m[i + 1]
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def _apply_curve(p: np.ndarray, lut: np.ndarray) -> np.ndarray:
    """Apply a sampled curve to every channel of ``p`` (values 0-1), interpolating between samples."""
    f = p * (len(lut) - 1)
    i = np.minimum(f.astype(np.int32), len(lut) - 2)
    frac = f - i
    return lut[i] * (1.0 - frac) + lut[i + 1] * frac


def settings_hash(d: Optional[dict]) -> str:
    return hashlib.sha1(json.dumps(d or {}, sort_keys=True).encode()).hexdigest()[:12]


def merge(base: dict, changes: dict, keys: Optional[Sequence[str]] = None) -> dict:
    """Paste ``changes`` onto ``base`` (only ``keys`` if given). Returns a new edit dict."""
    s = EditSettings.from_json(base)
    src = EditSettings.from_json(changes)
    for f in fields(EditSettings):
        if keys is None or f.name in keys:
            setattr(s, f.name, getattr(src, f.name))
    return s.to_json()


# ---------------------------------------------------------------- source images

@dataclass
class Source:
    """A decoded photo in a compact form (uint8 sRGB or uint16 linear RAW), plus how to linearise it."""

    data: np.ndarray  # H x W x 3, RGB
    is_raw: bool
    full_long_edge: int  # long edge of the original at full resolution
    gain: float = 1.0  # RAW: multiplier from uint16 to scene-linear (includes the baseline exposure)
    path: Optional[Path] = None

    @property
    def shape(self):
        return self.data.shape

    def linear(self, rows: slice = slice(None), cols: slice = slice(None)) -> np.ndarray:
        a = self.data[rows, cols]
        if self.is_raw:
            return a.astype(np.float32) * np.float32(self.gain)
        return _LUT_TO_LIN[a]

    def scaled(self, max_dim: int) -> "Source":
        d = self.data
        long_edge = max(d.shape[:2])
        if long_edge > 3 * max_dim:
            # Skip most pixels before the area resize: a full-resolution frame shrinks in a few ms this way.
            step = long_edge // (2 * max_dim)
            d = d[::step, ::step]
        d = np.ascontiguousarray(d)
        return Source(image_loader.resize_to_max_dim(d, max_dim), self.is_raw, self.full_long_edge, self.gain,
                      self.path)


_LUT_TO_LIN = ((np.arange(256, dtype=np.float32) / 255.0) ** GAMMA).astype(np.float32)


def source_path(photo) -> Tuple[Path, bool]:
    """Which file to develop: the RAW when there is one (and RAW support is installed), else the display file."""
    if image_loader.HAS_RAWPY:
        raw = next((f for f in photo.files if f.suffix.lower() in RAW_EXTS), None)
        if raw is not None:
            return raw, True
    return photo.display, photo.display.suffix.lower() in RAW_EXTS


def load_source(path: Path, max_dim: Optional[int] = None, raw: Optional[bool] = None) -> Tuple[Optional[Source], Optional[str]]:
    """Decode ``path`` for editing. RAW files are demosaiced to 16-bit linear (half size when that's enough)."""
    path = Path(path)
    if raw is None:
        raw = path.suffix.lower() in RAW_EXTS
    if raw:
        if not image_loader.HAS_RAWPY:
            return None, "RAW editing needs the 'rawpy' package"
        try:
            return _load_raw(path, max_dim), None
        except Exception as e:  # noqa: BLE001
            return None, f"RAW decode failed: {e}"
    bgr, err = image_loader.load_bgr(path, max_dim)
    if bgr is None:
        return None, err
    full = max(bgr.shape[:2])
    if max_dim:
        try:
            from PIL import Image

            with Image.open(str(path)) as im:
                full = max(im.size)
        except Exception:
            pass
    return Source(np.ascontiguousarray(bgr[:, :, ::-1]), False, int(full), 1.0, path), None


def _load_raw(path: Path, max_dim: Optional[int]) -> Source:
    rawpy = image_loader.rawpy
    with rawpy.imread(str(path)) as r:
        w, h = int(r.sizes.width or 0), int(r.sizes.height or 0)
        full = max(w, h) or 1
        half = bool(max_dim) and max_dim <= full // 2
        rgb = r.postprocess(use_camera_wb=True, half_size=half, output_bps=16, no_auto_bright=True, gamma=(1, 1))
        # LibRaw scales to the format's white level; many cameras saturate a little lower. Rescale so a
        # clipped highlight lands at the same place for every camera.
        corr = 1.0
        try:
            black = float(np.mean(r.black_level_per_channel))
            white = float(r.white_level)
            cam = r.camera_white_level_per_channel
            if cam is not None and min(cam) > black and white > black:
                corr = max(1.0, min(2.0, (white - black) / (float(min(cam)) - black)))
        except Exception:
            corr = 1.0
    if max_dim:
        rgb = image_loader.resize_to_max_dim(rgb, max_dim)
    gain = corr * (2.0 ** RAW_BASELINE_EV) / 65535.0
    return Source(np.ascontiguousarray(rgb), True, full, gain, path)


def load_photo_source(photo, max_dim: Optional[int] = None) -> Tuple[Optional[Source], Optional[str]]:
    path, raw = source_path(photo)
    src, err = load_source(path, max_dim, raw)
    if src is None and raw and path != photo.display:  # RAW failed: fall back to the companion JPEG
        return load_source(photo.display, max_dim, False)
    return src, err


# ---------------------------------------------------------------- geometry

def straighten_scale(w: int, h: int, deg: float) -> float:
    """Zoom needed so an image rotated by ``deg`` still fills its own w x h frame (no empty corners)."""
    t = math.radians(abs(deg))
    c, s = math.cos(t), math.sin(t)
    return max(c + (h / max(1, w)) * s, c + (w / max(1, h)) * s)


def orient(data: np.ndarray, s: EditSettings) -> np.ndarray:
    """Quarter turns, mirror and straighten (everything except the crop)."""
    if s.rotate % 4 == 1:
        data = cv2.rotate(data, cv2.ROTATE_90_CLOCKWISE)
    elif s.rotate % 4 == 2:
        data = cv2.rotate(data, cv2.ROTATE_180)
    elif s.rotate % 4 == 3:
        data = cv2.rotate(data, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if s.flip:
        data = cv2.flip(data, 1)
    if abs(s.straighten) > 1e-3:
        h, w = data.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -s.straighten, straighten_scale(w, h, s.straighten))
        data = cv2.warpAffine(data, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return np.ascontiguousarray(data)


def crop_box(w: int, h: int, crop) -> Tuple[int, int, int, int]:
    if not crop:
        return 0, 0, w, h
    x0, y0, x1, y1 = (max(0.0, min(1.0, float(c))) for c in crop)
    X0, Y0 = int(round(x0 * w)), int(round(y0 * h))
    X1, Y1 = max(X0 + 1, int(round(x1 * w))), max(Y0 + 1, int(round(y1 * h)))
    return X0, Y0, min(w, X1), min(h, Y1)


def apply_geometry(data: np.ndarray, s: EditSettings, crop: bool = True) -> np.ndarray:
    data = orient(data, s)
    if crop and s.crop:
        x0, y0, x1, y1 = crop_box(data.shape[1], data.shape[0], s.crop)
        data = np.ascontiguousarray(data[y0:y1, x0:x1])
    return data


def fit_crop(aspect: Optional[float], w: int, h: int) -> Optional[Tuple[float, float, float, float]]:
    """The biggest centred crop of ``aspect`` (width/height) in a w x h image, normalised; None = whole image."""
    if not aspect:
        return None
    img_aspect = w / max(1, h)
    if aspect > img_aspect:
        ch = img_aspect / aspect
        return (0.0, (1 - ch) / 2, 1.0, (1 + ch) / 2)
    cw = aspect / img_aspect
    return ((1 - cw) / 2, 0.0, (1 + cw) / 2, 1.0)


# ---------------------------------------------------------------- the pipeline

def _smoothstep(e0: float, e1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _wb_gains(s: EditSettings) -> np.ndarray:
    t, n = s.temp / 100.0, s.tint / 100.0
    g = np.array([2.0 ** (0.45 * t), 2.0 ** (-0.38 * n), 2.0 ** (-0.6 * t)], dtype=np.float32)
    return g / float(g @ _LUM)  # keep overall brightness


def _to_perceptual(lin: np.ndarray, is_raw: bool) -> np.ndarray:
    p = np.power(np.maximum(lin, 0.0, out=lin), 1.0 / GAMMA, out=lin)
    if is_raw:
        # Soft shoulder: highlights roll off instead of clipping, so a RAW keeps its headroom.
        k, a = 0.75, 1.03
        hi = p > k
        if hi.any():
            p[hi] = k + (a - k) * (1.0 - np.exp(-(p[hi] - k) / (a - k)))
    return p


def _contrast(p: np.ndarray, amount: float) -> np.ndarray:
    """S-curve around mid-grey; amount -1..1 (monotonic over the whole range)."""
    if abs(amount) < 1e-4:
        return p
    np.clip(p, 0.0, 1.0, out=p)
    k = amount if amount > 0 else amount * 0.7
    return p + k * p * (1.0 - p) * (2.0 * p - 1.0)


def _blur_small(img: np.ndarray, sigma_frac: float) -> np.ndarray:
    """Gaussian blur with sigma = sigma_frac x long edge, done on a small copy (fast at any size)."""
    h, w = img.shape[:2]
    long_edge = max(h, w)
    sigma = max(0.8, sigma_frac * long_edge)
    return cv2.GaussianBlur(img, (0, 0), sigma)


@dataclass
class _Guides:
    """Low-resolution maps used for local adjustments (computed once per render)."""

    shape: Tuple[int, int]  # guide map size (h, w)
    base_lum: Optional[np.ndarray] = None  # blurred perceptual luminance before highlights/shadows
    clarity: Optional[np.ndarray] = None  # blurred luminance after tone (for clarity)
    haze: Optional[np.ndarray] = None  # blurred dark channel (for dehaze)

    def full(self, name: str, out_hw: Tuple[int, int], rows: slice, cols: slice = slice(None)) -> Optional[np.ndarray]:
        """The guide map scaled to the output size, for just the block ``rows`` x ``cols``.

        Sampled directly for the block (same result as upscaling the whole map, without allocating a
        full-resolution copy - that matters for zoomed renders of 40+ MP files).
        """
        g = getattr(self, name)
        if g is None:
            return None
        H, W = out_hw
        gh, gw = g.shape[:2]
        r0, r1, _ = rows.indices(H)
        c0, c1, _ = cols.indices(W)
        ys = (np.arange(r0, r1, dtype=np.float32) + 0.5) * np.float32(gh / H) - 0.5
        xs = (np.arange(c0, c1, dtype=np.float32) + 0.5) * np.float32(gw / W) - 0.5
        mapx = np.ascontiguousarray(np.broadcast_to(xs[None, :], (len(ys), len(xs))))
        mapy = np.ascontiguousarray(np.broadcast_to(ys[:, None], (len(ys), len(xs))))
        return cv2.remap(g, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _stage_a(lin: np.ndarray, s: EditSettings) -> np.ndarray:
    """White balance + exposure, in linear light (in place)."""
    gains = _wb_gains(s) * np.float32(2.0 ** s.exposure)
    if not np.allclose(gains, 1.0):
        lin *= gains
    return lin


def _hs_delta(base_p: np.ndarray, s: EditSettings) -> Optional[np.ndarray]:
    """Per-pixel exposure change (in stops) from Highlights / Shadows, from local brightness."""
    if not s.highlights and not s.shadows:
        return None
    d = np.zeros_like(base_p)
    if s.highlights:
        m = _smoothstep(0.45, 0.95, base_p)
        h = s.highlights / 100.0
        d += m * (h * (0.7 if h > 0 else 1.6))
    if s.shadows:
        m = 1.0 - _smoothstep(0.08, 0.55, base_p)
        sh = s.shadows / 100.0
        d += m * (sh * (1.5 if sh > 0 else 0.9))
    return d


def _stage_b(lin: np.ndarray, s: EditSettings, is_raw: bool, hs: Optional[np.ndarray]) -> np.ndarray:
    """Highlights/shadows (local, in stops), then into display space with whites/blacks/contrast."""
    if hs is not None:
        lin *= np.exp2(hs)[..., None]
    p = _to_perceptual(lin, is_raw)
    if is_raw:
        p -= RAW_BLACK_POINT
        p *= np.float32(1.0 / (1.0 - RAW_BLACK_POINT))
    if s.whites:
        w = s.whites / 100.0
        pc = np.clip(p, 0.0, 1.0)
        p += (0.22 * w) * pc ** 3
    if s.blacks:
        b = s.blacks / 100.0
        pc = np.clip(p, 0.0, 1.0)
        p += (0.10 * b) * (1.0 - pc) ** 3
    c = s.contrast / 100.0 + (RAW_BASE_CONTRAST if is_raw else 0.0)
    return _contrast(p, c)


def _lum(p: np.ndarray) -> np.ndarray:
    return p @ _LUM


def compute_guides(src: Source, s: EditSettings) -> _Guides:
    """Run the first stages on a small copy to get the local-brightness and haze maps."""
    small = src.scaled(_GUIDE_DIM)
    need_hs = bool(s.highlights or s.shadows)
    need_cl = bool(s.clarity)
    need_dh = bool(s.dehaze)
    g = _Guides(shape=small.shape[:2])
    if not (need_hs or need_cl or need_dh):
        return g
    lin = _stage_a(small.linear(), s)
    p0 = np.clip(_lum(lin), 0, None) ** (1.0 / GAMMA)
    if need_hs:
        g.base_lum = 0.65 * _blur_small(p0, 0.035) + 0.35 * _blur_small(p0, 0.006)
    if need_cl or need_dh:
        hs = _hs_delta(g.base_lum, s) if need_hs else None
        p = _stage_b(lin, s, src.is_raw, hs)
        if need_cl:
            g.clarity = _blur_small(np.clip(_lum(p), 0, 1).astype(np.float32), 0.02)
        if need_dh:
            dark = cv2.erode(np.clip(p.min(axis=2), 0, 1).astype(np.float32), np.ones((7, 7), np.uint8))
            g.haze = _blur_small(dark, 0.03)
    return g


def _mix_weights(p: np.ndarray, s: EditSettings) -> Dict[str, np.ndarray]:
    """Per-pixel hue / saturation / luminance shifts from the colour mixer (blended between neighbouring bands)."""
    hsv = cv2.cvtColor(np.clip(p, 0.0, 1.0).astype(np.float32), cv2.COLOR_RGB2HSV)  # H 0-360, S 0-1, V 0-1
    h, sat = hsv[..., 0], hsv[..., 1]
    i = np.clip(np.searchsorted(_BAND_CENTERS, h, side="right") - 1, 0, len(BANDS) - 1)
    t = (h - _BAND_CENTERS[i]) / (_BAND_CENTERS[i + 1] - _BAND_CENTERS[i])
    j = (i + 1) % len(BANDS)
    # Greys have no hue: fade the effect out for unsaturated pixels.
    m = _smoothstep(0.02, 0.25, sat)
    out = {"hsv": hsv, "m": m}
    for kind in ("hue", "sat", "lum"):
        vals = np.array([getattr(s, f"{kind}_{b[0]}") for b in BANDS], dtype=np.float32) / 100.0
        out[kind] = ((1.0 - t) * vals[i] + t * vals[j]) * m
    return out


def _apply_mix(p: np.ndarray, s: EditSettings, mix: Dict[str, np.ndarray]) -> np.ndarray:
    hsv = mix["hsv"]
    if np.any(mix["hue"]) or np.any(mix["sat"]):
        hsv = hsv.copy()
        hsv[..., 0] = np.mod(hsv[..., 0] + mix["hue"] * 30.0, 360.0)
        hsv[..., 1] = np.clip(hsv[..., 1] * (1.0 + mix["sat"]), 0.0, 1.0)
        p = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)
    if np.any(mix["lum"]):
        p = p * (1.0 + 0.5 * mix["lum"])[..., None]
    return p


def _hue_rgb(hue: float) -> np.ndarray:
    """The zero-luminance chroma direction of a hue (adds colour without changing brightness)."""
    hsv = np.array([[[hue % 360.0, 1.0, 1.0]]], dtype=np.float32)
    rgb = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)[0, 0]
    c = rgb - float(rgb @ _LUM)
    return (c / max(1e-6, float(np.abs(c).max()))).astype(np.float32)


def _color_grade(p: np.ndarray, s: EditSettings) -> np.ndarray:
    """Split toning: tint the shadows and highlights separately."""
    L = np.clip(_lum(p), 0.0, 1.0)
    b = s.grade_balance / 100.0
    wh = _smoothstep(0.2 - 0.25 * b, 0.85 - 0.25 * b, L)
    if s.grade_shadow_sat:
        p = p + ((1.0 - wh) * (0.22 * s.grade_shadow_sat / 100.0))[..., None] * _hue_rgb(s.grade_shadow_hue)
    if s.grade_highlight_sat:
        p = p + (wh * (0.22 * s.grade_highlight_sat / 100.0))[..., None] * _hue_rgb(s.grade_highlight_hue)
    return p


def _hash01(ix: np.ndarray, iy: np.ndarray) -> np.ndarray:
    """Deterministic pseudo-random value in [-1, 1] for integer lattice points (same at any tile/region)."""
    h = (ix.astype(np.uint32) * np.uint32(374761393)) ^ (iy.astype(np.uint32) * np.uint32(668265263))
    h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
    h = h ^ (h >> np.uint32(16))
    return (h & np.uint32(0xFFFF)).astype(np.float32) / 32767.5 - 1.0


def _grain(y0: int, x0: int, h: int, w: int, detail_scale: float) -> np.ndarray:
    """Value-noise grain for an output block. Grain size is fixed relative to the full-size image, so a
    preview and the export look alike; values only depend on absolute position, so tiles line up."""
    cell = max(1.0, 1.7 * detail_scale)  # ~1.7 px grains at full resolution
    ys = (np.arange(y0, y0 + h, dtype=np.float32) + 0.5) / cell
    xs = (np.arange(x0, x0 + w, dtype=np.float32) + 0.5) / cell
    iy, fy = np.floor(ys).astype(np.int64), ys - np.floor(ys)
    ix, fx = np.floor(xs).astype(np.int64), xs - np.floor(xs)
    fy, fx = (fy * fy * (3 - 2 * fy))[:, None], (fx * fx * (3 - 2 * fx))[None, :]
    IY, IX = iy[:, None] + 100000, ix[None, :] + 100000
    a, b = _hash01(IX, IY), _hash01(IX + 1, IY)
    c, d = _hash01(IX, IY + 1), _hash01(IX + 1, IY + 1)
    return (a + (b - a) * fx) * (1 - fy) + (c + (d - c) * fx) * fy


def _process_strip(lin: np.ndarray, s: EditSettings, is_raw: bool, guides: _Guides, out_hw: Tuple[int, int],
                   rows: slice, detail_scale: float, cols: slice = slice(None)) -> np.ndarray:
    """Everything after decoding, for one block of the output (``lin`` may include overlap pixels)."""
    lin = _stage_a(lin, s)
    hs = None
    if guides.base_lum is not None:
        base = guides.full("base_lum", out_hw, rows, cols)
        hs = _hs_delta(base, s)
    p = _stage_b(lin, s, is_raw, hs)

    # --- noise reduction (perceptual space, before any sharpening)
    if s.color_denoise > 0 or s.denoise > 0:
        np.clip(p, 0.0, 1.0, out=p)
        ycc = cv2.cvtColor(p, cv2.COLOR_RGB2YCrCb)
        if s.color_denoise > 0:
            sig = max(0.6, (0.6 + 3.4 * s.color_denoise / 100.0) * detail_scale * 2.0)
            for ch in (1, 2):
                ycc[..., ch] = cv2.GaussianBlur(ycc[..., ch], (0, 0), sig)
        if s.denoise > 0:
            a = s.denoise / 100.0
            d = int(max(3, min(9, round(7 * detail_scale * 2)))) | 1
            y = np.ascontiguousarray(ycc[..., 0])
            smooth = cv2.bilateralFilter(y, d, 0.02 + 0.10 * a, d)
            ycc[..., 0] = y + (smooth - y) * min(1.0, 0.35 + 0.65 * a)
        p = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2RGB)

    # --- presence
    if guides.clarity is not None:
        L = _lum(p)
        detail = L - guides.full("clarity", out_hw, rows, cols)
        mid = 1.0 - np.square(np.clip(2.0 * L - 1.0, -1.0, 1.0))
        c = s.clarity / 100.0
        p += ((0.9 if c > 0 else 0.7) * c * detail * mid)[..., None]
    if guides.haze is not None:
        dh = s.dehaze / 100.0
        if dh > 0:
            t = np.clip(guides.full("haze", out_hw, rows, cols) * (0.85 * dh), 0.0, 0.8)[..., None]
            p = (p - t) / (1.0 - t)
        else:
            a = -dh * 0.35
            p = p * (1.0 - a) + a * 0.78
    mix = _mix_weights(p, s) if s.has_mix else None
    if s.vibrance or s.saturation or s.bw or is_raw or mix is not None:
        if mix is not None and not s.bw:
            p = _apply_mix(p, s, mix)
        L = _lum(p)[..., None]
        if s.bw:
            if mix is not None:
                # Black & white mix: the luminance sliders lighten / darken each colour's grey.
                L = L * (1.0 + 0.6 * mix["lum"])[..., None]
            p = np.repeat(L, 3, axis=2)
        else:
            chroma = p - L
            factor = (1.0 + s.saturation / 100.0) * (RAW_BASE_SATURATION if is_raw else 1.0)
            if s.vibrance:
                mx, mn = p.max(axis=2), p.min(axis=2)
                sat = np.clip((mx - mn) / np.maximum(mx, 1e-4), 0.0, 1.0)
                v = s.vibrance / 100.0
                factor = factor * (1.0 + v * (1.0 - sat) * (1.1 if v > 0 else 1.0))[..., None]
            p = L + chroma * factor
    if s.grade_shadow_sat or s.grade_highlight_sat:
        p = _color_grade(p, s)
    if s.curve:
        np.clip(p, 0.0, 1.0, out=p)
        p = _apply_curve(p, curve_lut(s.curve))

    # --- vignette (relative to the whole cropped frame)
    if s.vignette:
        H, W = out_hw
        y0 = rows.start or 0
        ys = (np.arange(y0, y0 + p.shape[0], dtype=np.float32) - H / 2.0) / (H / 2.0)
        x0 = cols.indices(W)[0]
        xs = (np.arange(x0, x0 + p.shape[1], dtype=np.float32) - W / 2.0) / (W / 2.0)
        r2 = (ys[:, None] ** 2 + xs[None, :] ** 2) / 2.0
        m = _smoothstep(0.15, 1.0, r2)
        v = s.vignette / 100.0
        p *= (1.0 + (0.75 if v < 0 else 0.6) * v * m)[..., None]

    # --- sharpening (luminance only)
    if s.sharpen > 0:
        L = _lum(p)
        sig = max(0.6, 1.0 * detail_scale)
        detail = L - cv2.GaussianBlur(L, (0, 0), sig)
        detail *= _smoothstep(0.003, 0.012, np.abs(detail))  # leave flat (noisy) areas alone
        p += ((s.sharpen / 100.0) * 1.3 * detail)[..., None]
    if s.grain > 0:
        y0 = rows.indices(out_hw[0])[0]
        x0 = cols.indices(out_hw[1])[0]
        g = _grain(y0, x0, p.shape[0], p.shape[1], detail_scale)
        L = np.clip(_lum(p), 0.0, 1.0)
        amt = (s.grain / 100.0) * 0.09 * (0.35 + 1.3 * L * (1.0 - L))  # strongest in the mid-tones, like film
        p += (g * amt)[..., None]
    return p


def develop(src: Source, s: EditSettings, crop: bool = True, strip_px: int = 1_500_000,
            region: Optional[Tuple[int, int, int, int]] = None, oriented: Optional[np.ndarray] = None) -> np.ndarray:
    """Apply ``s`` to ``src``. Returns uint8 RGB (H x W x 3).

    ``region`` = (y0, y1, x0, x1) in output pixels renders just that part, exactly as it looks in the
    whole picture (local adjustments and the vignette still see the full frame) - used for 100% zoom.
    ``oriented`` = ``orient(src.data, s)`` computed earlier, to skip re-rotating a big frame.
    """
    data = oriented if oriented is not None else orient(src.data, s)
    if crop and s.crop:
        x0, y0, x1, y1 = crop_box(data.shape[1], data.shape[0], s.crop)
        data = data[y0:y1, x0:x1]
    out_h, out_w = data.shape[:2]
    if region is None:
        ry0, ry1, rx0, rx1 = 0, out_h, 0, out_w
    else:
        ry0, ry1 = max(0, min(out_h - 1, int(region[0]))), max(1, min(out_h, int(region[1])))
        rx0, rx1 = max(0, min(out_w - 1, int(region[2]))), max(1, min(out_w, int(region[3])))
        ry1, rx1 = max(ry1, ry0 + 1), max(rx1, rx0 + 1)
    if not src.is_raw and s.without_geometry().is_default:
        return np.array(data[ry0:ry1, rx0:rx1], copy=True)
    work = Source(data, src.is_raw, src.full_long_edge, src.gain, src.path)
    # Pixel scale of this render compared with the original (radii are defined at full resolution).
    detail_scale = max(src.data.shape[:2]) / max(1.0, float(src.full_long_edge))
    detail_scale = max(0.15, min(1.0, detail_scale))
    guides = compute_guides(work, s)
    out = np.empty((ry1 - ry0, rx1 - rx0, 3), dtype=np.uint8)
    band = max(64, strip_px // max(1, rx1 - rx0))
    margin = 16 if (s.sharpen or s.denoise or s.color_denoise) else 0
    b0, b1 = max(0, rx0 - margin), min(out_w, rx1 + margin)
    for y0 in range(ry0, ry1, band):
        y1 = min(ry1, y0 + band)
        a0, a1 = max(0, y0 - margin), min(out_h, y1 + margin)
        lin = work.linear(slice(a0, a1), slice(b0, b1))
        p = _process_strip(lin, s, work.is_raw, guides, (out_h, out_w), slice(a0, a1), detail_scale, slice(b0, b1))
        p = p[y0 - a0: y0 - a0 + (y1 - y0), rx0 - b0: rx0 - b0 + (rx1 - rx0)]
        np.clip(p, 0.0, 1.0, out=p)
        out[y0 - ry0:y1 - ry0] = (p * 255.0 + 0.5).astype(np.uint8)
    return out


def output_size(src: Source, s: EditSettings, full: bool = True) -> Tuple[int, int]:
    """(width, height) of the developed picture: at full resolution (``full``) or at ``src``'s size."""
    h, w = src.data.shape[:2]
    if s.rotate % 2:
        w, h = h, w
    k = src.full_long_edge / max(1, max(w, h)) if full else 1.0
    W, H = int(round(w * k)), int(round(h * k))
    if s.crop:
        x0, y0, x1, y1 = crop_box(W, H, s.crop)
        return x1 - x0, y1 - y0
    return W, H


def _crop_frac(s: EditSettings) -> float:
    """Smallest side of the crop (0-1): decoding at max_dim / this always leaves max_dim pixels after cropping."""
    if not s.crop:
        return 1.0
    x0, y0, x1, y1 = s.crop
    return max(0.05, min(x1 - x0, y1 - y0))


def render_photo(photo, edit: Optional[dict], max_dim: Optional[int] = None) -> Tuple[Optional[np.ndarray], Optional[str]]:
    """Decode and develop a library photo. ``max_dim`` None = full resolution. Returns (uint8 RGB, error)."""
    s = EditSettings.from_json(edit)
    # Decode a bit bigger when cropping so the crop still has ``max_dim`` pixels.
    decode_dim = None
    if max_dim:
        decode_dim = int(max_dim / _crop_frac(s)) if s.crop else max_dim
    src, err = load_photo_source(photo, decode_dim)
    if src is None:
        return None, err
    try:
        out = develop(src, s)
    except Exception as e:  # noqa: BLE001
        return None, f"edit failed: {type(e).__name__}: {e}"
    if max_dim:
        out = image_loader.resize_to_max_dim(out, max_dim)
    return out, None


# ---------------------------------------------------------------- auto adjustments

def _proxy(src: Source, dim: int = 512) -> Source:
    return src.scaled(dim)


def auto_white_balance(src: Source, s: Optional[EditSettings] = None) -> Tuple[float, float]:
    """Temperature and tint that make the scene's near-neutral tones neutral.

    Starts from the average colour of the mid-tones, then repeatedly keeps only the pixels that look
    nearly grey under the current correction, so a field of green grass or a pink flower doesn't
    get "corrected" away. The result is softened and limited.
    """
    small = _proxy(src, 400)
    lin = small.linear().reshape(-1, 3)
    Y = lin @ _LUM
    lo, hi = np.percentile(Y, [15, 98])
    pts = lin[(Y > lo) & (Y < hi) & (lin.max(axis=1) < 0.98 * max(1e-6, float(lin.max())))]
    if len(pts) < 100:
        return 0.0, 0.0
    def solve(sel: np.ndarray) -> Tuple[float, float]:
        r, gg, b = np.mean(sel, axis=0).tolist()
        if min(r, gg, b) <= 1e-6:
            return 0.0, 0.0
        t = math.log2(b / r) / (0.45 + 0.6) * 100.0
        gR, gB = 2 ** (0.45 * t / 100), 2 ** (-0.6 * t / 100)
        n = -math.log2(((r * gR + b * gB) / 2.0) / gg) / 0.38 * 100.0
        return max(-100.0, min(100.0, t)), max(-100.0, min(100.0, n))

    # Start from the camera's own white balance and refine on what looks nearly grey under it.
    temp = tint = 0.0
    frac = 0.0
    for _ in range(2):
        c = pts * _wb_gains(EditSettings(temp=temp, tint=tint))
        mx, mn = c.max(axis=1), c.min(axis=1)
        sat = (mx - mn) / np.maximum(mx, 1e-6)
        mask = sat < 0.16
        frac = float(mask.mean())
        if mask.sum() < 40:
            break
        temp, tint = solve(pts[mask])
    if frac < 0.02:
        # Hardly anything neutral (a colourful scene, or a strong cast): lean on the average colour, gently.
        gt, gn = solve(pts)
        w = 0.35 * (1.0 - frac / 0.02)
        temp, tint = temp * (1 - w) + gt * w, tint * (1 - w) + gn * w
    # Keep some of the light's mood, and never swing wildly.
    temp = max(-60.0, min(60.0, temp * 0.8))
    tint = max(-30.0, min(30.0, tint * 0.5))
    return float(round(temp)), float(round(tint))


def _display_lum(src: Source, s: EditSettings) -> np.ndarray:
    out = develop(src, s.without_geometry(), crop=False)
    return (out.astype(np.float32) / 255.0) @ _LUM


def auto_tone(src: Source, s: Optional[EditSettings] = None) -> Dict[str, float]:
    """Lightroom-style Auto: exposure, contrast, highlights, shadows, whites, blacks and a touch of vibrance.

    Measured on a small proxy through the real pipeline, so it accounts for the RAW rendering.
    Keeps white balance, presence, detail and crop from ``s``.
    """
    base = (s or EditSettings()).copy()
    for k in TONE_KEYS:
        setattr(base, k, 0.0)
    small = _proxy(src, 480)
    if base.crop or base.rotate or abs(base.straighten) > 1e-3:
        small = Source(apply_geometry(small.data, base), small.is_raw, small.full_long_edge, small.gain)
    probe = base.without_geometry()

    # 1) exposure: bring the log-average brightness to a pleasant mid-grey
    Y = _display_lum(small, probe)
    key = float(np.exp(np.mean(np.log(np.clip(Y, 1e-3, 1.0)))))
    target = 0.42
    lin_key, lin_target = key ** GAMMA, target ** GAMMA
    ev = math.log2(lin_target / max(lin_key, 1e-4))
    probe.exposure = float(np.clip(ev * 0.9, -3.0, 3.0))

    # 2) highlights / shadows from how much sits near the ends
    Y = _display_lum(small, probe)
    bright = float(np.mean(Y > 0.92))
    dark = float(np.mean(Y < 0.12))
    probe.highlights = float(-np.clip(bright * 600 + 15, 0, 100)) if bright > 0.002 else -10.0
    probe.shadows = float(np.clip(dark * 250 + 5, 0, 70)) if dark > 0.03 else 5.0

    # 3) whites / blacks: stretch the ends to just short of clipping
    Y = _display_lum(small, probe)
    lo, hi = np.percentile(Y, [0.5, 99.5])
    probe.whites = float(np.clip((0.97 - hi) * 260, -60, 60))
    probe.blacks = float(np.clip((0.025 - lo) * 350, -40, 40))

    # 4) contrast: flat scenes get more, already-contrasty ones less
    Y = _display_lum(small, probe)
    spread = float(np.std(Y))
    probe.contrast = float(np.clip((0.22 - spread) * 220, -25, 30))
    out = {k: round(float(getattr(probe, k)), 2 if k == "exposure" else 0) for k in TONE_KEYS}
    if not base.vibrance:
        out["vibrance"] = 12.0
    return out


# ---------------------------------------------------------------- auto straighten

def auto_straighten(src: Source, s: Optional[EditSettings] = None, max_angle: float = 12.0) -> Optional[float]:
    """Straighten angle (degrees, same sign as ``EditSettings.straighten``) that levels the horizon or the
    verticals, from the dominant long straight lines. None when nothing reliable is found.
    """
    base = (s or EditSettings())
    small = src.scaled(1200)
    rgb = small.data
    if rgb.dtype != np.uint8:
        rgb = (np.clip(small.linear() ** (1 / GAMMA), 0, 1) * 255).astype(np.uint8)
    if base.rotate % 4 or base.flip:
        rgb = orient(rgb, EditSettings(rotate=base.rotate, flip=base.flip))
    gray = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    v = float(np.median(gray))
    edges = cv2.Canny(gray, int(max(10, 0.66 * v)), int(min(255, 1.33 * v + 30)))
    h, w = gray.shape
    min_len = 0.08 * max(h, w)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=50, minLineLength=min_len, maxLineGap=0.015 * max(h, w))
    if lines is None:
        return None
    angles, weights = [], []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):  # (N,1,4) in OpenCV 4, (N,4) in 5
        dx, dy = float(x2 - x1), float(y2 - y1)
        length = (dx * dx + dy * dy) ** 0.5
        a = np.degrees(np.arctan2(dy, dx))  # image y points down: positive = sloping down to the right
        a = (a + 90.0) % 180.0 - 90.0  # -90..90
        if abs(a) <= max_angle:  # near-horizontal
            dev = a
        elif abs(abs(a) - 90.0) <= max_angle:  # near-vertical
            dev = a - 90.0 if a > 0 else a + 90.0
            length *= 0.8  # verticals can lean on purpose (perspective); trust horizons a bit more
        else:
            continue
        angles.append(dev)
        weights.append(length)
    if not weights or sum(weights) < 0.3 * max(h, w):
        return None
    angles, weights = np.array(angles), np.array(weights)
    order = np.argsort(angles)
    cum = np.cumsum(weights[order])
    median = float(angles[order][np.searchsorted(cum, cum[-1] / 2.0)])
    # Ignore lines that disagree with the weighted median, then average the rest.
    keep = np.abs(angles - median) < 1.5
    # Not confident unless most of the line length agrees (e.g. flower stems point every which way).
    if weights[keep].sum() < 0.55 * weights.sum() or weights[keep].sum() < 0.3 * max(h, w):
        return None
    angle = float(np.average(angles[keep], weights=weights[keep]))
    if abs(angle) < 0.05:
        return 0.0
    # A line sloping down to the right needs an anticlockwise turn, i.e. a negative straighten.
    return round(-angle, 1)
