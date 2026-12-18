"""Watch the open folder and bring in photos that appear while it's open.

Useful when shooting tethered, or when a card is being copied in another window. The folder is
listed on a worker thread every few seconds (listing a big folder can take a moment on a slow
drive). A change is only acted on once two listings in a row agree, so files that are still being
written are picked up after they're complete.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

POLL_MS = 3000


class FolderWatcher:
    def __init__(self, app: "App"):
        self.app = app
        self.active = False
        self._job: Optional[str] = None
        self._listing = False
        self._last: Optional[frozenset] = None  # listing the library already reflects
        self._pending: Optional[frozenset] = None  # changed listing waiting to be confirmed

    def start(self) -> None:
        if self.active or self.app.lib is None:
            return
        self.active = True
        self._listing = False
        self._last = None
        self._pending = None
        self._schedule(0)

    def stop(self) -> None:
        self.active = False
        if self._job is not None:
            try:
                self.app.after_cancel(self._job)
            except Exception:  # noqa: BLE001 - window closing
                pass
            self._job = None

    def _schedule(self, ms: Optional[int] = None) -> None:
        if self.active:
            self._job = self.app.after(POLL_MS if ms is None else ms, self._poll)

    def _poll(self) -> None:
        self._job = None
        lib = self.app.lib
        if not self.active or lib is None or self._listing:
            self._schedule()
            return
        self._listing = True
        box: list = []

        def work() -> None:
            try:
                box.append(lib.file_signature())
            except Exception:  # noqa: BLE001 - a vanished drive shouldn't kill the watcher
                box.append(None)

        threading.Thread(target=work, daemon=True).start()
        self._collect(lib, box)

    def _collect(self, lib, box: list) -> None:
        """Wait (on the Tk thread) for the listing thread; Tk can't be called from the thread itself."""
        if not box:
            self._job = self.app.after(50, lambda: self._collect(lib, box))
            return
        self._job = None
        self._listed(lib, box[0])

    def _listed(self, lib, sig: Optional[frozenset]) -> None:
        self._listing = False
        if not self.active or lib is not self.app.lib or sig is None:
            self._schedule()
            return
        if self._last is None:
            self._last = sig
        elif sig != self._last:
            if sig == self._pending:  # stable across two listings: files are complete
                self._last, self._pending = sig, None
                self.app.bring_in_new_files()
            else:
                self._pending = sig
        self._schedule()
