"""
Faces: where they are and whether the eyes are in focus.

Uses OpenCV's YuNet face detector (a 230 KB model bundled in ``core/models``,
MIT licence, runs in ~30 ms per photo on the CPU). For each face the eye area
is measured with the same edge-steepness sharpness as the rest of the app, so a
portrait whose background is crisp but whose eyes are soft is caught - and a
shallow depth-of-field portrait with sharp eyes is not called blurry.

Everything degrades gracefully: without the model or an OpenCV that has
``FaceDetectorYN`` (4.5.4+), ``detect`` returns None and the app works as before.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional

import cv2
import numpy as np

from . import blur_detector

MODEL_NAME = "face_detection_yunet_2023mar.onnx"
SCORE_THRESHOLD = 0.75
MIN_FACE_PX = 24  # at the 1024 px detection size; smaller faces are unreliable
MIN_FOCUS_PX = 40  # eye distance (px at the sharpness image) needed to judge focus
# Main face counts for the photo's sharpness when it covers at least this much of the frame (area fraction).
MAIN_FACE_MIN_AREA = 0.004

_local = threading.local()


def model_path() -> Optional[Path]:
    """The bundled model, also when running from a PyInstaller build."""
    here = Path(__file__).resolve().parent / "models" / MODEL_NAME
    if here.exists():
        return here
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = Path(base) / "photo_sorter" / "core" / "models" / MODEL_NAME
        if p.exists():
            return p
    return None


def available() -> bool:
    return hasattr(cv2, "FaceDetectorYN") and model_path() is not None


def _detector(w: int, h: int):
    det = getattr(_local, "det", None)
    if det is None:
        det = cv2.FaceDetectorYN.create(str(model_path()), "", (w, h), SCORE_THRESHOLD, 0.3, 5000)
        _local.det = det
    det.setInputSize((w, h))
    return det


def detect(bgr: np.ndarray, sharp_gray: Optional[np.ndarray] = None) -> Optional[List[Dict]]:
    """Faces in ``bgr`` (any size; ~1024 px is ideal). Returns None when face detection isn't available.

    Each face: ``box`` [x, y, w, h] and ``eyes`` [[x, y], [x, y]] as fractions of the image, ``score``
    (detector confidence) and ``focus`` (0-100 eye-area sharpness, or None when the face is too small to
    judge). ``sharp_gray`` is a larger grey version of the same image to measure focus on.
    """
    if not available():
        return None
    try:
        h, w = bgr.shape[:2]
        _n, faces = _detector(w, h).detect(np.ascontiguousarray(bgr))
    except Exception:
        return None
    out: List[Dict] = []
    if faces is None:
        return out
    g = sharp_gray if sharp_gray is not None else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    k = g.shape[1] / float(w)
    for f in np.asarray(faces).reshape(-1, 15):
        x, y, fw, fh = (float(v) for v in f[:4])
        if fw < MIN_FACE_PX or fh < MIN_FACE_PX:
            continue
        rx, ry, lx, ly = (float(v) for v in f[4:8])
        focus = eye_focus(g, rx * k, ry * k, lx * k, ly * k)
        out.append({
            "box": [round(x / w, 4), round(y / h, 4), round(fw / w, 4), round(fh / h, 4)],
            "eyes": [[round(rx / w, 4), round(ry / h, 4)], [round(lx / w, 4), round(ly / h, 4)]],
            "score": round(float(f[14]), 3),
            "focus": None if focus is None else round(focus, 1),
        })
    out.sort(key=lambda d: -d["box"][2] * d["box"][3])
    return out[:20]


def eye_strip(gray: np.ndarray, rx: float, ry: float, lx: float, ly: float) -> Optional[np.ndarray]:
    """The band across both eyes, levelled (1.9 x 0.6 eye-distance), or None if the face is too small."""
    d = float(np.hypot(lx - rx, ly - ry))
    if d < MIN_FOCUS_PX:
        return None
    cx, cy = (rx + lx) / 2.0, (ry + ly) / 2.0
    ang = float(np.degrees(np.arctan2(ly - ry, lx - rx)))
    W, H = int(1.9 * d), int(0.6 * d)
    m = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)
    m[0, 2] += W / 2.0 - cx
    m[1, 2] += H / 2.0 - cy
    return cv2.warpAffine(gray, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def eye_focus(gray: np.ndarray, rx: float, ry: float, lx: float, ly: float) -> Optional[float]:
    strip = eye_strip(gray, rx, ry, lx, ly)
    if strip is None:
        return None
    return blur_detector.patch_sharpness(strip)


# ---------------------------------------------------------------- summaries used by scoring and the UI

def main_face(faces: Optional[List[Dict]]) -> Optional[Dict]:
    """The biggest face, if it's big enough to matter for the photo."""
    if not faces:
        return None
    f = faces[0]
    return f if f["box"][2] * f["box"][3] >= MAIN_FACE_MIN_AREA else None


def face_focus(faces: Optional[List[Dict]]) -> Optional[float]:
    """Focus of the main face (None if no face or too small to judge)."""
    f = main_face(faces)
    return None if f is None else f.get("focus")


def describe(faces: Optional[List[Dict]], threshold: float = 55.0) -> str:
    if faces is None:
        return ""
    if not faces:
        return "No faces"
    n = len(faces)
    s = f"{n} face{'s' if n != 1 else ''}"
    ff = face_focus(faces)
    if ff is not None:
        s += f" · eyes {'sharp' if ff >= threshold + 15 else 'OK' if ff >= threshold else 'soft'} ({ff:.0f})"
    return s
