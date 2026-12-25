"""Edits applied from outside the Edit screen: paste, looks, auto tone, reset, and saving JPGs."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from ..core import file_operations as fo
from ..core.library import Photo


class EditsMixin:
    """Mixed into :class:`App`."""

    def save_selected_as_jpg(self, photos: Optional[List[Photo]] = None) -> None:
        """Ask for size / quality / folder, then write JPEGs of the selected photos with their edits."""
        if not self.lib:
            return
        photos = list(photos if photos is not None else self._targets())
        if not photos:
            return self.toast("Select some photos first.", "warn")
        from .jpg_dialog import SaveJpgDialog

        SaveJpgDialog(self, photos)

    def run_save_jpg(self, photos: List[Photo], opts: dict) -> None:
        """Write JPEGs with the options chosen in the Save as JPG dialog (see ``jpg_dialog``)."""
        lib = self.lib
        if lib is None:
            return
        from ..core import web_export as we

        dest = Path(opts["dest"])
        if opts.get("subfolder", True):
            dest = dest / f"{lib.root.name} - JPG"

        def work(progress, stop):
            return we.save_as_jpg(lib, photos, dest, int(opts.get("quality", 95)), progress, stop,
                                  long_edge=int(opts.get("long_edge", 0)), apply_edits=bool(opts.get("edits", True)),
                                  keep_exif=bool(opts.get("exif", True)), rename_template=opts.get("rename", ""),
                                  artist=self.settings.get("artist", ""), copyright=self.settings.get("copyright", ""))

        def done(res):
            n, _journal, errors = res
            self.toast(f"Saved {n} JPG{'s' if n != 1 else ''} to {dest.name}."
                       + (f" {len(errors)} failed." if errors else ""), "warn" if errors else "ok")
            if n and opts.get("open", True):
                fo.open_in_file_manager(dest)

        self.run_task("Saving JPGs", work, done)

    def open_editor(self, photo: Optional[Photo] = None) -> None:
        if not self.lib:
            return
        src = self.views.get(self.current_view)
        if photo is None and src is not None and hasattr(src, "grid"):
            photo = src.grid.current
        cull = self.views["cull"]
        if photo is not None:
            if cull.mode != "grid":
                cull.close_viewer()
            if photo.key not in cull.grid.index:
                cull.reset_filters()
            cull.grid.select(photo)
        self.switch_view("edit")

    def apply_edits_to(self, photos: List[Photo], edit: Optional[dict], keys: Optional[List[str]] = None,
                       message: str = "") -> None:
        """Set (``keys`` None) or paste (only ``keys``) develop settings on several photos."""
        if not self.lib or not photos:
            return
        from ..core import develop as dv

        before = [(p, p.edit) for p in photos]
        for p in photos:
            new = dv.merge(p.edit or {}, edit or {}, keys) if keys is not None else (edit or {})
            self.lib.set_edit([p], None if dv.EditSettings.from_json(new).is_default else new)
            self.images.invalidate(p.key)
        self._edit_undo = before
        self.refresh_counts()
        self._refresh_after_edits(photos)
        if message:
            self.toast(message, "ok", action=("Undo", self.undo_edits))

    def undo_edits(self) -> None:
        before = getattr(self, "_edit_undo", None)
        if not before or not self.lib:
            return
        for p, e in before:
            self.lib.set_edit([p], e)
            self.images.invalidate(p.key)
        self._edit_undo = None
        self.refresh_counts()
        self._refresh_after_edits([p for p, _e in before])

    def _refresh_after_edits(self, photos: List[Photo]) -> None:
        v = self.views.get(self.current_view)
        if self.current_view == "cull":
            v.refresh([p.key for p in photos])
        elif self.current_view == "edit":
            ed = v
            if ed.photo in photos:
                ed.open(ed.photo)
            ed.strip.redraw()
        elif self.current_view == "groups":
            v.refresh()

    def copy_edits(self, p: Photo) -> None:
        self.edit_clipboard = dict(p.edit or {})
        self.toast(f"Copied the edits of {p.name}." if p.edited else f"{p.name} has no edits - pasting this "
                   "will clear edits.", "ok" if p.edited else "info")

    def paste_edits(self, photos: Optional[List[Photo]] = None) -> None:
        photos = list(photos if photos is not None else self._targets())
        if self.edit_clipboard is None:
            return self.toast("Copy a photo's edits first (right-click › Copy edits, or Ctrl+Shift+C).", "info")
        from .edit_view import PASTE_KEYS

        self.apply_edits_to(photos, self.edit_clipboard, PASTE_KEYS,
                            f"Pasted edits to {len(photos)} photo{'s' if len(photos) != 1 else ''}.")

    def apply_look_to(self, photos: List[Photo], name: str) -> None:
        """Apply a look (edit preset) to several photos, keeping each one's crop and own corrections."""
        from ..core import looks as lk

        look = lk.all_looks().get(name)
        if look is None or not photos or not self.lib:
            return
        before = [(p, p.edit) for p in photos]
        for p in photos:
            self.lib.set_edit([p], lk.apply_look(p.edit, look) or None)
            self.images.invalidate(p.key)
        self._edit_undo = before
        self.refresh_counts()
        self._refresh_after_edits(photos)
        self.toast(f"Applied \"{name}\" to {len(photos)} photo{'s' if len(photos) != 1 else ''}.", "ok",
                   action=("Undo", self.undo_edits))

    def reset_edits(self, photos: Optional[List[Photo]] = None) -> None:
        photos = [p for p in (photos if photos is not None else self._targets()) if p.edited]
        if photos:
            self.apply_edits_to(photos, None, None, f"Removed edits from {len(photos)} "
                                                    f"photo{'s' if len(photos) != 1 else ''}.")

    def auto_tone_photos(self, photos: Optional[List[Photo]] = None, white_balance: bool = False) -> None:
        """Lightroom-style Auto on many photos at once (keeps any crop and other edits)."""
        photos = list(photos if photos is not None else self._targets())
        if not photos or not self.lib:
            return self.toast("Select some photos first.", "warn")
        lib = self.lib
        from ..core import develop as dv

        def work(progress, stop):
            results = {}
            for i, p in enumerate(photos, start=1):
                if stop():
                    break
                src, _err = dv.load_photo_source(p, 640)
                if src is not None:
                    s = dv.EditSettings.from_json(p.edit)
                    vals = dv.auto_tone(src, s)
                    if white_balance:
                        vals["temp"], vals["tint"] = dv.auto_white_balance(src, s)
                    for k, v in vals.items():
                        setattr(s, k, v)
                    results[p.key] = s.to_json()
                progress(i, len(photos), p.name)
            return results

        def done(results):
            before = [(p, p.edit) for p in photos if p.key in results]
            for p, _e in before:
                lib.set_edit([p], results[p.key])
                self.images.invalidate(p.key)
            self._edit_undo = before
            self.refresh_counts()
            self._refresh_after_edits(photos)
            self.toast(f"Auto applied to {len(results)} photo{'s' if len(results) != 1 else ''}. "
                       "Fine-tune any of them in Edit.", "ok", action=("Undo", self.undo_edits))

        self.run_task("Auto tone", work, done)
