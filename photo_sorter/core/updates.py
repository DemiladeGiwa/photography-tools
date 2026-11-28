"""Check GitHub for a newer version of Photography Tools.

Reads the version number of the latest code on the project's main branch and,
if it is newer than this copy, whether its Windows installer has been uploaded
yet. Nothing is downloaded or installed automatically; the app just offers a link.
"""

from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass
from typing import Optional, Tuple

from .. import __version__

REPO = "DemiladeGiwa/photography-tools"
VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/main/photo_sorter/__init__.py"
INSTALLER_URL = f"https://github.com/{REPO}/raw/main/download/PhotographyTools-{{v}}-Setup.exe"
RELEASES_PAGE = f"https://github.com/{REPO}/tree/main/download"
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
        req = urllib.request.Request(inst, headers=_UA, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                url = inst
    except Exception:
        pass
    return UpdateInfo(latest, True, url)
