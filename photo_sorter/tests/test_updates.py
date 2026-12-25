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


def test_download_installer_checks_the_file(tmp_path, monkeypatch):
    import http.server
    import threading

    import pytest

    serve = tmp_path / "srv"
    serve.mkdir()
    (serve / "PhotographyTools-9.9.9-Setup.exe").write_bytes(b"MZ" + b"\0" * 1_200_000)
    (serve / "PhotographyTools-9.9.8-Setup.exe").write_bytes(b"<html>not an exe</html>" * 60000)

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(serve), **k)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        seen = []
        ok = updates.download_installer(updates.UpdateInfo("9.9.9", True, f"{base}/PhotographyTools-9.9.9-Setup.exe"),
                                        progress_cb=lambda d, t, n: seen.append((d, t)), dest_dir=tmp_path / "dl")
        assert ok.exists() and ok.read_bytes()[:2] == b"MZ" and seen
        with pytest.raises(updates.UpdateError):
            updates.download_installer(updates.UpdateInfo("9.9.8", True, f"{base}/PhotographyTools-9.9.8-Setup.exe"),
                                       dest_dir=tmp_path / "dl")
        assert not (tmp_path / "dl" / "PhotographyTools-9.9.8-Setup.exe").exists()
        with pytest.raises(updates.UpdateError):
            updates.download_installer(updates.UpdateInfo("9.9.7", True, updates.RELEASES_PAGE))
    finally:
        httpd.shutdown()


def test_installer_is_looked_for_on_the_versions_release():
    url = updates.INSTALLER_URL.format(v="4.6.0")
    assert url == ("https://github.com/DemiladeGiwa/photography-tools/releases/download/"
                   "v4.6.0/PhotographyTools-4.6.0-Setup.exe")
    assert updates.UpdateInfo("4.6.0", True, url).has_installer
    assert not updates.UpdateInfo("4.6.0", True, updates.RELEASES_PAGE).has_installer


def test_check_finds_an_installer_on_a_host_that_refuses_head(tmp_path, monkeypatch):
    """GitHub's release downloads end on storage links that answer HEAD with 401."""
    import http.server
    import threading

    serve = tmp_path / "srv"
    serve.mkdir()
    (serve / "__init__.py").write_text('__version__ = "99.0.0"\n')
    (serve / "PhotographyTools-99.0.0-Setup.exe").write_bytes(b"MZ" + b"\0" * 100)

    class NoHead(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(serve), **k)

        def do_HEAD(self):
            self.send_error(401)

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), NoHead)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setattr(updates, "VERSION_URL", f"{base}/__init__.py")
    monkeypatch.setattr(updates, "INSTALLER_URL", base + "/PhotographyTools-{v}-Setup.exe")
    try:
        info = updates.check(timeout=5)
        assert info is not None and info.newer and info.has_installer
        assert info.url.endswith("PhotographyTools-99.0.0-Setup.exe")
        # A newer version whose installer isn't published yet (no file to delete: Windows may still hold it open).
        (serve / "__init__.py").write_text('__version__ = "99.1.0"\n')
        info = updates.check(timeout=5)
        assert info is not None and info.newer and not info.has_installer
    finally:
        httpd.shutdown()
