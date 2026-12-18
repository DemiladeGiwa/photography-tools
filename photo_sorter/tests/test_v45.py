"""Looks, colour mixer, auto straighten, copyright EXIF, proofing gallery, faces."""

import json

import cv2
import numpy as np
import pytest
from PIL import Image

from photo_sorter.core import develop as dv
from photo_sorter.core import faces, grouping, looks, proofing, scoring, selection
from photo_sorter.core import web_export as we
from photo_sorter.core.library import FLAG_PICK, FLAG_REJECT, Library

from .conftest import make_scene, write_jpeg


def _src(rgb):
    return dv.Source(np.ascontiguousarray(rgb), False, max(rgb.shape[:2]))


# ---------------------------------------------------------------- looks

def test_apply_look_replaces_creative_settings_and_keeps_corrections(tmp_path, monkeypatch):
    monkeypatch.setattr(looks, "LOOKS_FILE", tmp_path / "edit_presets.json")
    current = {"exposure": 0.7, "crop": [0.1, 0.1, 0.9, 0.9], "bw": True, "grain": 40, "sat_red": -30}
    out = looks.apply_look(current, looks.BUILTIN_LOOKS["Vivid"])
    assert out["exposure"] == 0.7 and out["crop"] == [0.1, 0.1, 0.9, 0.9]  # kept
    assert "bw" not in out and "grain" not in out and "sat_red" not in out  # previous look's creative bits reset
    assert out["vibrance"] == 30
    name = looks.save_user_look("  My   look ", {"contrast": 20, "crop": [0, 0, 0.5, 0.5], "temp": 10})
    assert name == "My look"
    saved = looks.load_user_looks()["My look"]
    assert "crop" not in saved and saved["contrast"] == 20
    assert "My look" in looks.look_names() and not looks.is_builtin("My look")
    assert looks.delete_user_look("My look") and "My look" not in looks.load_user_looks()


# ---------------------------------------------------------------- colour mixer / grading / grain

def test_colour_mixer_grading_and_grain():
    img = np.zeros((60, 90, 3), np.uint8)
    img[:, :30] = (200, 40, 40)  # red
    img[:, 30:60] = (40, 160, 40)  # green
    img[:, 60:] = (128, 128, 128)  # grey
    src = _src(img)
    out = dv.develop(src, dv.EditSettings(sat_red=-100)).astype(int)
    assert np.ptp(out[30, 10]) < np.ptp(img[30, 10].astype(int)) * 0.4  # red desaturated
    assert np.abs(out[30, 45] - img[30, 45]).max() <= 3  # green untouched
    assert np.abs(out[30, 75] - img[30, 75]).max() <= 2  # grey untouched
    shifted = dv.develop(src, dv.EditSettings(hue_green=100)).astype(int)
    assert shifted[30, 45, 2] > img[30, 45, 2] + 15  # green pushed towards aqua (more blue)
    bw = dv.develop(src, dv.EditSettings(bw=True, lum_red=100)).astype(int)
    bw0 = dv.develop(src, dv.EditSettings(bw=True)).astype(int)
    assert bw[30, 10, 0] > bw0[30, 10, 0] + 10 and abs(bw[30, 75, 0] - bw0[30, 75, 0]) <= 2
    dark = np.full((40, 40, 3), 40, np.uint8)
    graded = dv.develop(_src(dark), dv.EditSettings(grade_shadow_hue=220, grade_shadow_sat=80)).astype(int)
    assert graded[20, 20, 2] > graded[20, 20, 0] + 8  # blue-tinted shadows
    flat = np.full((80, 120, 3), 128, np.uint8)
    g1 = dv.develop(_src(flat), dv.EditSettings(grain=80))
    g2 = dv.develop(_src(flat), dv.EditSettings(grain=80))
    assert np.array_equal(g1, g2) and g1.std() > 1.0  # deterministic, visible
    part = dv.develop(_src(flat), dv.EditSettings(grain=80), region=(10, 50, 20, 90))
    assert np.array_equal(part, g1[10:50, 20:90])
    d = dv.EditSettings(sat_red=-20, grade_shadow_sat=10).describe()
    assert "Colour mixer" in d and "Colour grading" in d


def test_auto_straighten_levels_a_horizon():
    img = np.zeros((600, 900, 3), np.uint8)
    img[:300] = (120, 170, 200)
    img[300:] = (40, 90, 60)
    m = cv2.getRotationMatrix2D((450, 300), 4.0, 1.3)
    tilted = cv2.warpAffine(img, m, (900, 600), borderMode=cv2.BORDER_REFLECT)
    a = dv.auto_straighten(_src(tilted))
    assert a == pytest.approx(4.0, abs=0.3)
    assert dv.auto_straighten(_src(np.full((300, 400, 3), 90, np.uint8))) is None  # nothing to go by


# ---------------------------------------------------------------- copyright metadata

def test_artist_and_copyright_written_to_exif(tmp_path):
    src = tmp_path / "s"
    src.mkdir()
    write_jpeg(src / "A.jpg", make_scene(1))
    lib = Library(src)
    lib.scan()
    out = tmp_path / "o"
    n, _j, errors = we.save_as_jpg(lib, lib.photos, out, artist="Demi Test", copyright="(c) 2026 Demi Test")
    assert n == 1 and not errors
    with Image.open(out / "A.jpg") as im:
        ex = im.getexif()
        assert ex.get(we.EXIF_ARTIST) == "Demi Test" and ex.get(we.EXIF_COPYRIGHT) == "(c) 2026 Demi Test"
    lib.close()


# ---------------------------------------------------------------- proofing gallery

def test_proofing_gallery_and_importing_the_selection(tmp_path):
    src = tmp_path / "shoot"
    src.mkdir()
    for i in range(4):
        write_jpeg(src / f"IMG_{i:04d}.jpg", make_scene(i))
    lib = Library(src)
    lib.scan()
    lib.set_edit([lib.photos[0]], {"bw": True})
    opts = proofing.GalleryOptions(destination=tmp_path / "Smith - gallery", title="Smith <Wedding>", long_edge=400,
                                   email="me@example.com", make_zip=True)
    index, n, errors = proofing.make_gallery(lib, lib.photos, opts)
    assert n == 4 and not errors
    html = index.read_text(encoding="utf-8")
    assert "Smith &lt;Wedding&gt;" in html and "me@example.com" in html and "<script>" in html
    data = json.loads(html.split("const PHOTOS = ", 1)[1].split(", GID", 1)[0])
    assert sorted(d["f"] for d in data) == [f"IMG_{i:04d}.jpg" for i in range(4)]
    assert len(list((index.parent / "thumbs").glob("*.jpg"))) == 4
    with Image.open(index.parent / "images" / "IMG_0000.jpg") as im:
        assert max(im.size) == 400 and np.ptp(np.asarray(im)[..., :3].mean(axis=(0, 1))) < 3  # edits applied (B&W)
    assert (tmp_path / "Smith - gallery.zip").exists()
    text = "Photo selection - Smith\nIMG_0001.jpg\n  - IMG_0003 (1).jpg\nthanks!! also img_0002\nIMG_9999.jpg"
    stems = proofing.parse_selection(text)
    assert stems == ["IMG_0001", "IMG_0003 (1)", "img_0002", "IMG_9999"]
    matched, missing = proofing.match_selection(lib, stems)
    assert sorted(p.stem for p in matched) == ["IMG_0001", "IMG_0002", "IMG_0003"] and missing == ["IMG_9999"]
    m2, miss2 = proofing.match_selection(lib, proofing.parse_selection("we loved 0002 and 3 - our 2026 wedding!"))
    assert [p.stem for p in m2] == ["IMG_0002"] and miss2 == []
    proofing.apply_selection(lib, matched, "label:Purple")
    assert all(p.label == "Purple" for p in matched)
    proofing.apply_selection(lib, matched, "pick")
    assert all(p.flag == FLAG_PICK for p in matched)
    lib.close()


# ---------------------------------------------------------------- faces

def test_patch_sharpness_and_face_detection_degrade_gracefully():
    from photo_sorter.core import blur_detector

    sharp = cv2.cvtColor(make_scene(4), cv2.COLOR_BGR2GRAY)[100:180, 100:300]
    soft = cv2.GaussianBlur(sharp, (0, 0), 3)
    assert blur_detector.patch_sharpness(sharp) > blur_detector.patch_sharpness(soft) + 25
    assert blur_detector.patch_sharpness(np.full((40, 120), 128, np.uint8)) is None
    if faces.available():
        assert faces.detect(make_scene(2)) == []  # shapes, no people
    assert faces.describe(None) == "" and faces.describe([]) == "No faces"
    f = [{"box": [0.3, 0.2, 0.2, 0.3], "eyes": [[0.35, 0.3], [0.45, 0.3]], "score": 0.9, "focus": 30.0}]
    assert faces.face_focus(f) == 30.0 and "soft" in faces.describe(f)
    tiny = [{"box": [0.3, 0.2, 0.02, 0.03], "eyes": [], "score": 0.9, "focus": 80.0}]
    assert faces.face_focus(tiny) is None  # too small to matter for the photo


def test_face_focus_drives_scoring_best_of_group_and_auto_cull(tmp_path, monkeypatch):
    blur = {"composite_score": 70.0, "top_score": 80.0, "median_score": 60.0, "edge_regions": 20, "motion_ratio": 0.0}
    exp = None
    sharp_bg = scoring.compute_quality(blur, exp)
    soft_face = scoring.compute_quality(blur, exp, face_focus=20.0)
    sharp_face = scoring.compute_quality(blur, exp, face_focus=90.0)
    assert soft_face.sharpness_score < sharp_bg.sharpness_score < sharp_face.sharpness_score
    assert "face_soft" in soft_face.tags and "eyes_sharp" in sharp_face.tags
    landscape = scoring.compute_quality(blur, exp, focus_profile="landscape_edge", face_focus=20.0)
    assert "face_soft" not in landscape.tags
    items = [grouping.GroupInput(key="a", name="a", sharpness=100, exposure=80, quality=80, face_focus=40),
             grouping.GroupInput(key="b", name="b", sharpness=80, exposure=80, quality=80, face_focus=85)]
    assert grouping.best_in_group(items, [0, 1]) == 1  # sharper eyes beat a sharper background

    src = tmp_path / "s"
    src.mkdir()
    for i in range(3):
        write_jpeg(src / f"F{i}.jpg", make_scene(10 + i))
    lib = Library(src)
    lib.scan()
    lib.analyze()
    victim = lib.photos[0]
    victim.data["faces"] = [{"box": [0.3, 0.2, 0.3, 0.4], "eyes": [[0.38, 0.3], [0.52, 0.3]], "score": 0.95,
                             "focus": 15.0}]
    lib.recompute()
    assert victim.face_soft and victim.face_count == 1
    plan = selection.plan_auto_cull(lib, selection.CullOptions(strategy="threshold", min_quality=0,
                                                               reject_blurry=False, reject_face_soft=True))
    assert plan.flags[victim.key] == FLAG_REJECT and "face" in plan.reasons[victim.key]
    from photo_sorter.core.library import PhotoFilter, filter_and_sort

    assert filter_and_sort(lib.photos, PhotoFilter(only_face_soft=True)) == [victim]
    lib.close()
