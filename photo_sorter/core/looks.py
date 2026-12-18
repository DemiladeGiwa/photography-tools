"""Edit presets ("looks"): built-in styles plus your own, saved in ~/.photo_sorter/edit_presets.json.

A look only carries style - never a crop or rotation. Applying one replaces the
creative settings of the previous look (colour mixer, colour grading, grain,
vignette, black & white) so looks don't pile up, and keeps everything else you
set by hand (white balance, exposure, Auto...) unless the look sets it too.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional

from .develop import GRADE_KEYS, HSL_KEYS, EditSettings

LOOKS_FILE = Path.home() / ".photo_sorter" / "edit_presets.json"
GEOMETRY_KEYS = ("crop", "rotate", "flip", "straighten", "aspect")
# Reset whenever a look is applied, so switching looks doesn't stack their effects.
CREATIVE_KEYS = ("bw", "vignette", "grain", "curve") + HSL_KEYS + GRADE_KEYS

BUILTIN_LOOKS: Dict[str, dict] = {
    "Vivid": {"contrast": 18, "vibrance": 30, "saturation": 6, "clarity": 12},
    "Soft & bright": {"exposure": 0.25, "contrast": -15, "highlights": -25, "shadows": 25, "clarity": -12,
                      "vibrance": 12},
    "Warm portrait": {"temp": 12, "clarity": -15, "vibrance": 10, "sat_orange": -8, "lum_orange": 12,
                      "sat_red": -6, "sharpen": 25},
    "Matte film": {"contrast": -12, "blacks": 30, "saturation": -12, "grade_shadow_hue": 210,
                   "grade_shadow_sat": 18, "grade_highlight_hue": 40, "grade_highlight_sat": 14, "grain": 22},
    "Teal & orange": {"contrast": 15, "grade_shadow_hue": 195, "grade_shadow_sat": 32, "grade_highlight_hue": 32,
                      "grade_highlight_sat": 26, "sat_orange": 10, "hue_aqua": -20, "sat_blue": -10},
    "Moody": {"exposure": -0.2, "contrast": 25, "highlights": -35, "shadows": -10, "clarity": 15, "dehaze": 8,
              "saturation": -18, "vignette": -30},
    "Landscape pop": {"highlights": -45, "shadows": 30, "clarity": 25, "dehaze": 15, "vibrance": 25,
                      "sat_blue": 15, "lum_blue": -15, "sat_green": 10},
    "Black & white": {"bw": True, "contrast": 25, "clarity": 15},
    "B&W high contrast": {"bw": True, "contrast": 50, "whites": 20, "blacks": -25, "clarity": 30,
                          "lum_blue": -45, "lum_aqua": -30, "grain": 15},
    "Clean & sharp": {"sharpen": 45, "denoise": 15, "color_denoise": 25},
}


def _clean(d: dict) -> dict:
    """A look's settings, normalised (valid keys only, no geometry)."""
    s = EditSettings.from_json({k: v for k, v in (d or {}).items() if k not in GEOMETRY_KEYS})
    return s.without_geometry().to_json()


def load_user_looks() -> Dict[str, dict]:
    try:
        data = json.loads(LOOKS_FILE.read_text(encoding="utf-8"))
        return {str(k): _clean(v) for k, v in data.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}


def all_looks() -> Dict[str, dict]:
    """Built-in looks first, then yours (yours win on a name clash)."""
    out = {k: _clean(v) for k, v in BUILTIN_LOOKS.items()}
    out.update(load_user_looks())
    return out


def is_builtin(name: str) -> bool:
    return name in BUILTIN_LOOKS and name not in load_user_looks()


def save_user_look(name: str, settings: dict) -> str:
    """Save ``settings`` (an edit dict) as a look; returns the name used."""
    name = re.sub(r"\s+", " ", name).strip()[:40] or "My look"
    data = {}
    try:
        data = json.loads(LOOKS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    data[name] = _clean(settings)
    LOOKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOOKS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return name


def delete_user_look(name: str) -> bool:
    try:
        data = json.loads(LOOKS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if name in data:
        del data[name]
        LOOKS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    return False


def apply_look(current: Optional[dict], look: dict) -> dict:
    """``current`` edit with ``look`` applied (see the module docstring for what is kept)."""
    s = EditSettings.from_json(current)
    default = EditSettings()
    for k in CREATIVE_KEYS:
        setattr(s, k, getattr(default, k))
    lk = EditSettings.from_json(_clean(look))
    for k in _clean(look):
        setattr(s, k, getattr(lk, k))
    return s.to_json()


def look_names() -> List[str]:
    return list(all_looks().keys())
