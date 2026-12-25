"""Check GitHub for a newer version of Photography Tools.

Reads the version number of the latest code on the project's main branch and,
if it is newer than this copy, whether its Windows installer has been published
as a GitHub release yet. Nothing happens unless you agree: "Update now" downloads the installer
(checked to be a complete Windows program), runs it in its quiet mode and closes
the app; the installer upgrades in place and starts the new version. Settings,
decisions, edits and caches live outside the program and are kept.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple

from .. import __version__

REPO = "DemiladeGiwa/photography-tools"
VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/main/photo_sorter/__init__.py"
# From 4.6.0 installers are published as GitHub releases (tag v<version>), not committed to the repo.
INSTALLER_URL = f"https://github.com/{REPO}/releases/download/v{{v}}/PhotographyTools-{{v}}-Setup.exe"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
_UA = {"User-Agent": f"PhotographyTools/{__version__}"}


def parse_version(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4]) or (0,)


def is_newer(remote: str, local: str = __version__) -> bool:
    return parse_version(remote) > parse_version(local)


@dataclass
class UpdateInfo:
    latest: str
    newer: bool
    url: str  # installer if it's been uploaded, else the download page

    @property
    def has_installer(self) -> bool:
        return self.url.lower().endswith(".exe")


def check(timeout: float = 6.0) -> Optional[UpdateInfo]:
    """Return what's available, or None if GitHub couldn't be reached."""
    try:
        req = urllib.request.Request(VERSION_URL, headers=_UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read(4096).decode("utf-8", "replace")
    except Exception:
        return None
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', text)
    if not m:
        return None
    latest = m.group(1)
    if not is_newer(latest):
        return UpdateInfo(latest, False, RELEASES_PAGE)
    url = RELEASES_PAGE
    try:
        inst = INSTALLER_URL.format(v=latest)
        # GitHub sends release downloads on to signed storage links that refuse HEAD requests (401),
        # so ask for the first two bytes instead: a Windows program starts with "MZ".
        req = urllib.request.Request(inst, headers={**_UA, "Range": "bytes=0-1"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status in (200, 206) and r.read(2) == b"MZ":
                url = inst
    except Exception:
        pass
    return UpdateInfo(latest, True, url)


# Inno Setup switches: progress window only, no questions, close a running copy, start the new one after
# (the installer's [Run] section starts the app when it runs silently).
SILENT_ARGS = ["/SILENT", "/SP-", "/NOCANCEL", "/NORESTART", "/CLOSEAPPLICATIONS"]


class UpdateError(Exception):
    pass


def download_installer(info: UpdateInfo, progress_cb: Optional[Callable[[int, int, str], None]] = None,
                       should_stop: Callable[[], bool] = lambda: False, dest_dir: Optional[Path] = None,
                       timeout: float = 30.0) -> Path:
    """Download the new version's Setup.exe to a temp folder and check it. Raises UpdateError."""
    if not info.has_installer:
        raise UpdateError("the installer for this version isn't available yet")
    dest_dir = Path(dest_dir or (Path(tempfile.gettempdir()) / "PhotographyTools-update"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / info.url.rsplit("/", 1)[-1]
    tmp = out.with_suffix(".part")
    try:
        req = urllib.request.Request(info.url, headers=_UA)
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if should_stop():
                    raise UpdateError("cancelled")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done // 1_000_000, max(total, done) // 1_000_000 or 1, f"{done / 1e6:.1f} MB")
        if total and done != total:
            raise UpdateError(f"the download was incomplete ({done} of {total} bytes)")
        with open(tmp, "rb") as f:
            head = f.read(2)
        if head != b"MZ" or done < 1_000_000:
            raise UpdateError("the downloaded file isn't a Windows installer")
        os.replace(tmp, out)
        return out
    except UpdateError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        raise UpdateError(f"download failed: {e}") from e


def run_installer(path: Path) -> None:
    """Start the installer detached from this process (the app should quit straight after)."""
    if sys.platform != "win32":
        raise UpdateError("automatic installing is only available on Windows")
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(path)] + SILENT_ARGS, creationflags=flags, close_fds=True)
