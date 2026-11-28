from photo_sorter.core import updates


def test_version_compare():
    assert updates.is_newer("4.4.1", "4.4.0")
    assert updates.is_newer("4.10.0", "4.9.9")
    assert not updates.is_newer("4.4.0", "4.4.0")
    assert not updates.is_newer("4.3.0", "4.4.0")


def test_cli_jpg_with_auto(shoot, tmp_path):
    from photo_sorter.__main__ import main

    folder, truth = shoot
    out = tmp_path / "jpgs"
    main(["jpg", str(folder), "--auto", "--size", "300", "--out", str(out)])
    files = sorted(out.glob("*.jpg"))
    assert len(files) == len(truth)
    from photo_sorter.core.library import Library

    lib = Library(folder)
    lib.scan()
    assert all(p.edited for p in lib.photos)
    lib.close()
