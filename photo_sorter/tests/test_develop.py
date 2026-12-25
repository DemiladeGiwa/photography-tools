import numpy as np
import pytest
from PIL import Image

from photo_sorter.core import develop as dv
from photo_sorter.core import web_export as we
from photo_sorter.core.library import Library

from .conftest import make_scene, write_jpeg


def _src(rgb: np.ndarray) -> dv.Source:
    return dv.Source(np.ascontiguousarray(rgb), False, max(rgb.shape[:2]))


def _gradient(h=120, w=180) -> np.ndarray:
    x = np.linspace(0, 255, w, dtype=np.float32)
    g = np.tile(x, (h, 1))
    return np.dstack([g, g * 0.8 + 20, 255 - g]).clip(0, 255).astype(np.uint8)


def test_settings_roundtrip_and_defaults():
    s = dv.EditSettings()
    assert s.is_default and s.to_json() == {}
    s.exposure, s.crop, s.bw = 0.5, (0.1, 0.2, 0.9, 0.8), True
    d = s.to_json()
    assert d == {"exposure": 0.5, "crop": [0.1, 0.2, 0.9, 0.8], "bw": True}
    back = dv.EditSettings.from_json(d)
    assert back.exposure == 0.5 and back.crop == (0.1, 0.2, 0.9, 0.8) and back.bw
    # unknown keys (newer version) and out-of-range values are tolerated
    t = dv.EditSettings.from_json({"exposure": 99, "future": 1, "crop": [0.5, 0.5, 0.2, 0.2]})
    assert t.exposure == 4 and t.crop is None
    assert dv.EditSettings.from_json({"aspect": "1:1"}).is_default  # aspect alone isn't an edit


def test_no_edit_is_identity_for_jpeg():
    rgb = _gradient()
    out = dv.develop(_src(rgb), dv.EditSettings())
    assert np.array_equal(out, rgb)
    # a pipeline pass with zeroed sliders also round-trips (within rounding)
    s = dv.EditSettings(vignette=0.0, sharpen=0.0)
    s.temp = 0.0001
    out = dv.develop(_src(rgb), s)
    assert np.abs(out.astype(int) - rgb.astype(int)).max() <= 2


def test_sliders_move_in_the_right_direction():
    rgb = (make_scene(3)[:, :, ::-1] * 0.6 + 40).astype(np.uint8)
    src = _src(rgb)
    base = dv.develop(src, dv.EditSettings()).astype(float)
    brighter = dv.develop(src, dv.EditSettings(exposure=1.0)).astype(float)
    assert brighter.mean() > base.mean() + 20
    warmer = dv.develop(src, dv.EditSettings(temp=60)).astype(float)
    assert warmer[..., 0].mean() - warmer[..., 2].mean() > base[..., 0].mean() - base[..., 2].mean() + 10
    contrast = dv.develop(src, dv.EditSettings(contrast=80)).astype(float)
    assert contrast.std() > base.std()
    bw = dv.develop(src, dv.EditSettings(bw=True))
    assert np.abs(bw[..., 0].astype(int) - bw[..., 2].astype(int)).max() <= 1
    shadows = dv.develop(src, dv.EditSettings(shadows=80)).astype(float)
    dark = base.mean(axis=2) < 70
    assert shadows.mean(axis=2)[dark].mean() > base.mean(axis=2)[dark].mean() + 5
    # every slider at its extremes runs and stays in range
    for sl in dv.SLIDERS:
        for v in (sl.lo, sl.hi):
            out = dv.develop(src, dv.EditSettings.from_json({sl.key: v}))
            assert out.dtype == np.uint8 and out.ndim == 3


def test_geometry_crop_rotate_straighten():
    rgb = _gradient(100, 200)
    src = _src(rgb)
    out = dv.develop(src, dv.EditSettings(crop=(0.0, 0.0, 0.5, 1.0)))
    assert out.shape[:2] == (100, 100)
    out = dv.develop(src, dv.EditSettings(rotate=1))
    assert out.shape[:2] == (200, 100)
    out = dv.develop(src, dv.EditSettings(straighten=10))
    assert out.shape[:2] == (100, 200)  # same frame, zoomed so no empty corners
    assert dv.fit_crop(1.0, 200, 100) == (0.25, 0.0, 0.75, 1.0)
    assert dv.straighten_scale(200, 100, 0) == pytest.approx(1.0)


def test_auto_tone_brightens_dark_photo_and_auto_wb_removes_cast():
    rgb = (make_scene(5)[:, :, ::-1].astype(np.float32) * 0.18).astype(np.uint8)
    src = _src(rgb)
    a = dv.auto_tone(src)
    assert a["exposure"] > 0.8
    out = dv.develop(src, dv.EditSettings.from_json(a))
    assert out.mean() > rgb.mean() * 2
    g = np.full((90, 120, 3), 128, np.uint8)
    g[:45] = 200
    g[:, :30] = 60
    warm = np.clip(g * np.array([1.15, 1.0, 0.8]), 0, 255).astype(np.uint8)
    temp, tint = dv.auto_white_balance(_src(warm))
    assert temp < -10  # cools a warm cast
    assert abs(tint) < 15


def test_strips_match_single_pass():
    rgb = (make_scene(7)[:, :, ::-1]).astype(np.uint8)
    src = _src(rgb)
    s = dv.EditSettings(exposure=0.3, highlights=-40, shadows=30, clarity=30, sharpen=50, denoise=20,
                        color_denoise=20, vignette=-30, dehaze=20)
    whole = dv.develop(src, s, strip_px=10_000_000).astype(int)
    strips = dv.develop(src, s, strip_px=20_000).astype(int)
    assert np.abs(whole - strips).max() <= 2


def test_merge_keeps_crop_when_pasting_tone():
    base = {"crop": [0.1, 0.1, 0.9, 0.9], "exposure": 0.2}
    pasted = dv.merge(base, {"exposure": 1.0, "crop": [0, 0, 0.5, 0.5]},
                      keys=[k for k in dv.EditSettings().__dict__ if k not in ("crop", "rotate", "flip", "straighten")])
    assert pasted["exposure"] == 1.0 and pasted["crop"] == [0.1, 0.1, 0.9, 0.9]


def test_edits_persist_and_apply_on_jpg_export(tmp_path):
    src = tmp_path / "shoot"
    src.mkdir()
    write_jpeg(src / "A.jpg", make_scene(1))
    write_jpeg(src / "B.jpg", make_scene(2))
    (src / "A.CR2").write_bytes(b"not really a raw")  # unreadable RAW: falls back to the JPEG
    lib = Library(src)
    lib.scan()
    a = next(p for p in lib.photos if p.stem == "A")
    b = next(p for p in lib.photos if p.stem == "B")
    lib.set_edit([a], {"exposure": 1.0, "crop": [0, 0, 0.5, 0.5]})
    assert a.edited and not b.edited
    lib.save_state()
    lib.close()

    lib2 = Library(src)
    lib2.scan()
    a2 = next(p for p in lib2.photos if p.stem == "A")
    assert a2.edit == {"exposure": 1.0, "crop": [0, 0, 0.5, 0.5]}
    assert lib2.counts()["edited"] == 1
    out = tmp_path / "out"
    n, _journal, errors = we.save_as_jpg(lib2, lib2.photos, out)
    assert n == 2 and not errors
    with Image.open(out / "A.jpg") as im_a, Image.open(src / "A.jpg") as orig:
        assert im_a.size == (orig.width // 2, orig.height // 2)
        assert np.asarray(im_a).mean() > np.asarray(orig.crop((0, 0, orig.width // 2, orig.height // 2))).mean() + 15
    # Without edits the original pixels come through
    out2 = tmp_path / "out2"
    we.save_as_jpg(lib2, [a2], out2, apply_edits=False)
    with Image.open(out2 / "A.jpg") as im, Image.open(src / "A.jpg") as orig:
        assert im.size == orig.size
    # Clearing the edit removes it from the state file
    lib2.set_edit([a2], None)
    lib2.save_state()
    assert "e" not in lib2._read_state()["decisions"].get(a2.key, {})
    lib2.close()


def test_region_render_matches_the_whole_picture():
    rgb = (make_scene(9)[:, :, ::-1]).astype(np.uint8)
    src = _src(rgb)
    s = dv.EditSettings(exposure=0.4, highlights=-50, shadows=40, clarity=35, dehaze=15, vignette=-40, sharpen=70,
                        denoise=20, color_denoise=30, straighten=4, crop=(0.05, 0.1, 0.95, 0.9))
    whole = dv.develop(src, s).astype(int)
    h, w = whole.shape[:2]
    y0, y1, x0, x1 = h // 4, h // 2, w // 3, w - 7
    part = dv.develop(src, s, region=(y0, y1, x0, x1), oriented=dv.orient(src.data, s)).astype(int)
    assert part.shape[:2] == (y1 - y0, x1 - x0)
    assert np.abs(whole[y0:y1, x0:x1] - part).max() <= 1
    assert dv.output_size(src, s, full=True) == (w, h)
    # unedited JPEG: the region is just the pixels
    plain = dv.develop(src, dv.EditSettings(), region=(10, 20, 30, 50))
    assert np.array_equal(plain, rgb[10:20, 30:50])
