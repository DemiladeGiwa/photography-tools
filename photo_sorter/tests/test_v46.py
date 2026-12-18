"""4.6: EXIF rationals, keywords and captions (library + XMP), new-file pickup,
command palette ranking, and GUI smoke tests for the palette, keywords dialog and folder watching."""

from datetime import datetime

import numpy as np
import pytest

from photo_sorter.core.file_operations import clean_keywords, read_xmp, read_xmp_info, write_xmp
from photo_sorter.core.library import Library, PhotoFilter
from photo_sorter.core.metadata import PhotoMetadata, _safe_exposure_str, _safe_float

from .conftest import make_scene, write_jpeg

# ---------------------------------------------------------------- EXIF

def test_rationals_stored_as_pairs_are_read():
    assert _safe_float((1, 250)) == pytest.approx(0.004)
    assert _safe_float([28, 10]) == pytest.approx(2.8)
    assert _safe_float((1, 0)) is None
    assert _safe_exposure_str((1, 250)) == "1/250"
    assert _safe_exposure_str((2, 1)) == "2"
    assert _safe_exposure_str(0) is None
    assert _safe_exposure_str("junk") is None


def test_old_cached_exposure_is_repaired_and_summary_is_clean():
    m = PhotoMetadata.from_json({"model": "X-T5", "exposure_time": "(1, 250)", "f_number": 2.0,
                                 "focal_length": 35.0, "iso": 400, "unknown_field": 1})
    assert m.exposure_time == "1/250"
    assert m.format_exif_summary() == "X-T5  ·  35mm  ·  f/2  ·  1/250s  ·  ISO 400"
    assert PhotoMetadata().format_exif_summary() == "No EXIF data"


# ---------------------------------------------------------------- XMP keywords and captions

def test_clean_keywords_trims_and_dedupes_case_insensitively():
    assert clean_keywords([" beach", "Beach", "", "sunset ", None, "family"]) == ["beach", "sunset", "family"]


def test_xmp_keywords_and_caption_round_trip(tmp_path):
    img = write_jpeg(tmp_path / "a.jpg", make_scene(1))
    write_xmp(img, 4, "Red", ["beach", "golden hour"], 'Sam & Lee at "the pier"')
    info = read_xmp_info(img)
    assert (info.rating, info.label) == (4, "Red")
    assert info.keywords == ["beach", "golden hour"]
    assert info.caption == 'Sam & Lee at "the pier"'
    assert read_xmp(img) == (4, "Red")

    write_xmp(img, 5, None)  # keywords/caption left as they were
    info = read_xmp_info(img)
    assert info.rating == 5 and info.keywords == ["beach", "golden hour"] and info.caption

    write_xmp(img, 5, None, [], "")  # empty clears them
    info = read_xmp_info(img)
    assert info.keywords == [] and info.caption == ""


def test_xmp_merge_keeps_other_apps_data(tmp_path):
    img = write_jpeg(tmp_path / "b.jpg", make_scene(2))
    side = img.with_suffix(".xmp")
    side.write_text(
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" xmp:Rating="2" crs:Exposure2012="+0.50"/>'
        '</rdf:RDF></x:xmpmeta>', encoding="utf-8")
    write_xmp(img, 3, None, ["portrait"], "Studio")
    text = side.read_text(encoding="utf-8")
    assert 'crs:Exposure2012="+0.50"' in text  # Lightroom's develop settings survive
    info = read_xmp_info(img)
    assert info.rating == 3 and info.keywords == ["portrait"] and info.caption == "Studio"


# ---------------------------------------------------------------- library

def test_library_keywords_persist_and_filter(shoot):
    folder, truth = shoot
    lib = Library(folder, use_cache=False)
    lib.scan()
    a, b, c = lib.photos[:3]
    lib.set_keywords([a, b], add=["Beach", "sunset"])
    lib.set_keywords([b], remove=["BEACH"])  # removal ignores case
    lib.set_caption([a], "  Morning swim ")
    assert a.keywords == ["Beach", "sunset"] and b.keywords == ["sunset"] and a.caption == "Morning swim"
    assert lib.all_keywords() == [("sunset", 2), ("Beach", 1)]

    assert PhotoFilter(keyword="beach").matches(a) and not PhotoFilter(keyword="beach").matches(b)
    assert PhotoFilter(text="morning swim").matches(a)
    assert not PhotoFilter(text="morning sunset b").matches(c)
    assert PhotoFilter(text=f"sunset {b.name[:4]}").matches(b)  # every word must match somewhere

    lib.save_state(force=True)
    again = Library(folder, use_cache=False)
    again.scan()
    a2 = again.by_key[a.key]
    assert a2.keywords == ["Beach", "sunset"] and a2.caption == "Morning swim"


def test_keywords_imported_from_existing_xmp(shoot):
    folder, truth = shoot
    first = sorted(folder.glob("*.JPG"))[0]
    write_xmp(first, 3, None, ["from lightroom"], "Imported caption")
    lib = Library(folder, use_cache=False)
    lib.scan()
    p = next(p for p in lib.photos if p.name == first.name)
    assert p.rating == 3 and p.keywords == ["from lightroom"] and p.caption == "Imported caption"


def test_add_new_files_picks_up_only_new_photos(shoot):
    folder, truth = shoot
    lib = Library(folder, use_cache=False)
    lib.scan()
    before = lib.file_signature()
    lib.photos[0].rating = 5
    assert lib.add_new_files() == []
    write_jpeg(folder / "IMG_0100.JPG", make_scene(42), datetime(2026, 9, 20, 12, 0, 0))
    assert lib.file_signature() != before
    new = lib.add_new_files()
    assert [p.name for p in new] == ["IMG_0100.JPG"]
    assert len(lib.photos) == len(truth) + 1 and lib.photos[0].rating == 5  # existing photos untouched
    assert lib.add_new_files() == []


# ---------------------------------------------------------------- palette and keyword parsing

def test_fuzzy_ranking_prefers_word_starts_and_titles():
    from photo_sorter.gui.palette import Command, fuzzy_score, rank

    noop = lambda: None  # noqa: E731
    cmds = [Command("Next photo", noop), Command("Go to Export", noop),
            Command("Auto tone", noop, keywords="exposure levels"), Command("Open folder", noop)]
    assert fuzzy_score("xyz", "Export") is None
    assert fuzzy_score("ex", "Export") > fuzzy_score("ex", "Next photo")
    assert [c.title for c in rank(cmds, "ex", [])][0] == "Go to Export"
    assert "Auto tone" in [c.title for c in rank(cmds, "levels", [])]  # found by keyword
    assert [c.title for c in rank(cmds, "", ["Open folder"])][0] == "Open folder"  # recent first


def test_split_keywords():
    from photo_sorter.gui.keywords import split_keywords

    assert split_keywords("beach, Sunset ;family,, beach") == ["beach", "Sunset", "family"]
    assert split_keywords("  ") == []


# ---------------------------------------------------------------- GUI

@pytest.fixture
def gui_app(shoot, monkeypatch, tmp_path):
    tk = pytest.importorskip("tkinter")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("no display available")
    import photo_sorter.gui.theme as theme
    monkeypatch.setattr(theme, "SETTINGS_PATH", tmp_path / "settings.json")
    from photo_sorter.gui.app import App

    folder, truth = shoot
    app = App(folder)

    def pump(n=60, until=lambda: False):
        for _ in range(n):
            if until():
                return
            app.update()
            app.after(30)

    pump(400, lambda: app.lib is not None and not app.busy and app.lib.analyzed_count() == len(truth))
    assert app.lib.analyzed_count() == len(truth)
    yield app, pump, folder, truth
    app.on_close()


def test_gui_palette_runs_a_command(gui_app):
    app, pump, folder, truth = gui_app
    app.switch_view("cull")
    app.show_palette()
    pal = app._palette
    pump(5)
    assert pal.winfo_ismapped()
    pal.var.set("go to exp")
    pal._filter()
    assert pal.results and pal.results[0].title == "Go to Export"
    pal._run(0)
    pump(10)
    assert app._shown_frame is app.views["export"]
    assert app.settings.get("palette_recent", [])[0] == "Go to Export"
    assert not pal.winfo_ismapped()


def test_gui_keywords_dialog_saves_and_undoes(gui_app):
    from photo_sorter.gui.keywords import KeywordsDialog

    app, pump, folder, truth = gui_app
    app.switch_view("cull")
    cull = app.views["cull"]
    first = cull.visible[0]
    cull.grid.select(first)
    dlg = KeywordsDialog(app, [first])
    dlg.new_var.set("beach, sunset")
    dlg.caption.insert("1.0", "Low tide")
    assert dlg.changes() == (["beach", "sunset"], [], "Low tide")
    dlg.save()
    assert first.keywords == ["beach", "sunset"] and first.caption == "Low tide"

    dlg = KeywordsDialog(app, [first])
    assert dlg.initial == {"beach": "all", "sunset": "all"}
    dlg._toggled("beach", dlg.boxes["beach"])
    assert dlg.changes() == ([], ["beach"], None)
    dlg.save()
    assert first.keywords == ["sunset"]

    app.undo_decision()
    assert first.keywords == ["beach", "sunset"]
    app.undo_decision()
    assert first.keywords == [] and first.caption == ""


def test_gui_tone_curve(gui_app):
    app, pump, folder, truth = gui_app
    cull = app.views["cull"]
    first = cull.visible[0]
    app.open_editor(first)
    ed = app.views["edit"]
    pump(200, lambda: ed.rgb is not None)
    ed.curve.points = [(0.0, 0.0), (0.5, 0.65), (1.0, 1.0)]
    ed.curve._emit(False)
    assert first.edit is None  # dragging doesn't save yet
    ed.curve._emit(True)
    assert first.edit["curve"] == [[0.0, 0.0], [0.5, 0.65], [1.0, 1.0]]
    pump(100, lambda: ed.curve.lum is not None)
    ed.undo()
    assert ed.curve.points == [(0.0, 0.0), (1.0, 1.0)] and not first.edited
    ed.redo()
    ed.reset_keys(["curve"], "Tone curve")
    assert first.edit is None


def test_gui_bring_in_new_files(gui_app):
    app, pump, folder, truth = gui_app
    app.switch_view("cull")
    write_jpeg(folder / "IMG_0200.JPG", make_scene(77), datetime(2026, 9, 20, 13, 0, 0))
    app.bring_in_new_files()
    pump(400, lambda: not app.busy and app.lib.analyzed_count() == len(truth) + 1)
    assert len(app.lib.photos) == len(truth) + 1
    assert app.lib.analyzed_count() == len(truth) + 1

    # the watcher brings in a file once two listings agree it's complete
    import photo_sorter.gui.watch as watch
    watch.POLL_MS = 50
    app.toggle_watch(True)
    assert app.watcher.active
    pump(40)
    write_jpeg(folder / "IMG_0201.JPG", make_scene(78), datetime(2026, 9, 20, 13, 1, 0))
    pump(600, lambda: len(app.lib.photos) == len(truth) + 2 and not app.busy)
    assert len(app.lib.photos) == len(truth) + 2
    app.toggle_watch(False)
    assert not app.watcher.active and app.settings["watch_folder"] is False


# ---------------------------------------------------------------- tone curve

def test_curve_points_are_cleaned():
    from photo_sorter.core import develop as dv

    assert dv.clean_curve(None) is None
    assert dv.clean_curve([(0, 0), (1, 1)]) is None  # straight line = no curve
    assert dv.clean_curve([(0.5, 0.6)]) == ((0.0, 0.0), (0.5, 0.6), (1.0, 1.0))  # ends added
    c = dv.clean_curve([(0.7, 2.0), (0.3, -1), (0.305, 0.5), (0, 0.1), (1, 0.9)])
    assert c == ((0.0, 0.1), (0.3, 0.0), (0.7, 1.0), (1.0, 0.9))  # sorted, clamped, near-duplicate dropped
    many = [(i / 20, i / 20 + 0.01) for i in range(21)]
    assert len(dv.clean_curve(many)) == dv.CURVE_MAX_POINTS
    with pytest.raises(ValueError):
        dv.clean_curve([(float("nan"), 0.5)])
    s = dv.EditSettings.from_json({"curve": [[0.25, 0.35], [0.75, 0.8]], "exposure": 0.2})
    assert s.curve == ((0.0, 0.0), (0.25, 0.35), (0.75, 0.8), (1.0, 1.0))
    assert dv.EditSettings.from_json(s.to_json()).curve == s.curve
    assert dv.EditSettings.from_json({"curve": "nonsense"}).curve is None
    assert "Tone curve" in s.describe()


def test_curve_lut_passes_through_points_without_overshoot():
    from photo_sorter.core import develop as dv

    c = ((0.0, 0.0), (0.25, 0.35), (0.5, 0.5), (0.75, 0.8), (1.0, 1.0))
    lut = dv.curve_lut(c)
    n = len(lut) - 1
    for x, y in c:
        assert lut[int(round(x * n))] == pytest.approx(y, abs=0.003)
    assert np.all(np.diff(lut) >= -1e-6)  # rising points give a rising curve
    fade = dv.curve_lut(((0.0, 0.1), (1.0, 0.9)))
    assert fade[0] == pytest.approx(0.1) and fade[-1] == pytest.approx(0.9)


def test_develop_applies_the_curve_and_looks_reset_it():
    from photo_sorter.core import develop as dv
    from photo_sorter.core import looks

    grey = np.full((40, 60, 3), 128, np.uint8)
    src = dv.Source(grey, False, 60)
    lift = dv.EditSettings.from_json({"curve": [[0.5, 0.7]]})
    out = dv.develop(src, lift)
    assert out.mean() > 160  # mid-grey lifted
    inverse = dv.EditSettings.from_json({"curve": [[0, 1], [1, 0]]})
    assert dv.develop(src, inverse).mean() < 135
    assert "curve" not in looks.apply_look(lift.to_json(), looks.BUILTIN_LOOKS["Vivid"])
