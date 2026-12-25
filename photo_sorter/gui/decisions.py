"""Pick / reject / stars / colour labels for the selection, with an undo stack."""

from __future__ import annotations

from typing import List, Optional

from ..core.library import FLAG_PICK, FLAG_REJECT, Photo


class DecisionsMixin:
    """Mixed into :class:`App`. Every change goes through ``push_undo`` first so Ctrl+Z can restore it."""

    def _targets(self) -> List[Photo]:
        v = self.views.get(self.current_view)
        if v is not None and hasattr(v, "selection"):
            return v.selection()
        return []

    def push_undo(self, photos: List[Photo]) -> None:
        snap = [(p, p.rating, p.flag, p.label, p.touched, list(p.keywords), p.caption) for p in photos]
        self.undo_stack.append(snap)
        del self.undo_stack[:-60]

    def undo_decision(self) -> None:
        if not self.undo_stack or not self.lib:
            self.toast("Nothing to undo.", "info")
            return
        snap = self.undo_stack.pop()
        for p, r, f, lab, t, kw, cap in snap:
            p.rating, p.flag, p.label, p.touched, p.keywords, p.caption = r, f, lab, t, kw, cap
        self.lib.mark_dirty()
        self.refresh_all()
        self.toast(f"Undid change to {len(snap)} photo{'s' if len(snap) != 1 else ''}.", "info")

    def _after_decision(self, targets: List[Photo]) -> None:
        self.refresh_counts()
        view = self.views.get(self.current_view)
        if self.current_view == "cull":
            cull = view
            if self.auto_advance.get() and len(targets) == 1 and cull.mode in ("grid", "loupe"):
                nxt = cull.grid.next_after(targets[0])
                if nxt is not None:
                    cull.grid.select(nxt)
            cull.refresh([p.key for p in targets])
        elif self.current_view == "edit":
            view.refresh()
        elif self.current_view == "groups":
            if self.auto_advance.get() and len(targets) == 1:
                nxt = view.grid.next_after(targets[0])
                if nxt is not None:
                    view.grid.select(nxt)
            view.refresh()

    def _stamp(self, targets: List[Photo], kind: str) -> None:
        """Brief visual confirmation on the photo(s) just decided."""
        view = self.views.get(self.current_view)
        if self.current_view == "cull" and view.mode != "grid":
            pane = view.loupe.pane if view.mode == "loupe" else view.compare.panes[view.compare.active]
            pane.flash(kind)
        elif self.current_view in ("cull", "groups"):
            for p in targets[:30]:
                view.grid.stamp(p, kind)

    def decide_flag(self, flag: Optional[str]) -> None:
        targets = self._targets()
        if not targets or not self.lib:
            return
        self.push_undo(targets)
        self.lib.set_flag(targets, flag)
        self._stamp(targets, {"pick": "pick", "reject": "reject"}.get(flag or "", "clear"))
        self._after_decision(targets)

    def decide_rating(self, n: int) -> None:
        targets = self._targets()
        if not targets or not self.lib:
            return
        self.push_undo(targets)
        self.lib.set_rating(targets, n)
        self._stamp(targets, f"star{n}")
        self._after_decision(targets)

    def decide_label(self, label: Optional[str]) -> None:
        targets = self._targets()
        if not targets or not self.lib:
            return
        self.push_undo(targets)
        self.lib.set_label(targets, label)
        self.refresh_counts()
        self.views[self.current_view].refresh() if hasattr(self.views[self.current_view], "refresh") else None

    def keep_best_of(self, photos: List[Photo]) -> None:
        if len(photos) < 2 or not self.lib:
            return
        analysed = [p for p in photos if p.quality]
        if not analysed:
            return
        from ..core import grouping

        items = [self.lib._group_input(p) for p in analysed]
        best = analysed[grouping.best_in_group(items, list(range(len(items))))]
        self.push_undo(photos)
        self.lib.set_flag([best], FLAG_PICK)
        self.lib.set_flag([p for p in photos if p is not best], FLAG_REJECT)
        self.refresh_all()
        self.toast_undo(f"Picked {best.name}, rejected {len(photos) - 1} others.")

    def make_best(self, p: Photo) -> None:
        if self.lib:
            self.lib.set_group_best(p.key)
            self.refresh_all()

    def remove_from_group(self, p: Photo) -> None:
        if self.lib:
            self.lib.remove_from_group(p.key)
            self.refresh_all()

    def set_keywords(self, photos: List[Photo], add: List[str], remove: List[str],
                     caption: Optional[str] = None) -> None:
        """Add / remove keywords (and optionally set the caption) on ``photos``, undoable with Ctrl+Z."""
        if not self.lib or not photos:
            return
        self.push_undo(photos)
        self.lib.set_keywords(photos, add, remove)
        if caption is not None:
            self.lib.set_caption(photos, caption)
        self.refresh_all()

    def edit_keywords(self) -> None:
        targets = self._targets()
        if not self.lib or not targets:
            self.toast("Select one or more photos first.", "info")
            return
        from .keywords import KeywordsDialog

        KeywordsDialog(self, targets)
