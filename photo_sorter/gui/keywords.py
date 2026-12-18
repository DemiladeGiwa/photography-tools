"""Keywords and caption for the selected photos (Ctrl+T).

Keywords already used in the shoot are listed as check boxes: ticked when every selected photo has
the keyword, half-ticked when only some do. New keywords can be typed, separated by commas.
Nothing changes until Save, and Save can be undone with Ctrl+Z like any other decision.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Dict, List

from ..core.file_operations import clean_keywords
from ..core.library import Photo
from . import theme as T
from .dialogs import _Dialog
from .theme import px

MAX_LISTED = 40


def split_keywords(text: str) -> List[str]:
    """'beach, Sunset ;family' -> ['beach', 'Sunset', 'family']."""
    return clean_keywords(text.replace(";", ",").split(","))


class KeywordsDialog(_Dialog):
    def __init__(self, app, photos: List[Photo]):
        super().__init__(app, "Keywords and caption")
        self.photos = photos
        n = len(photos)
        body = tk.Frame(self, bg=T.SURF)
        body.pack(fill="both", expand=True, padx=px(22), pady=px(18))
        title = photos[0].name if n == 1 else f"{n} photos"
        tk.Label(body, text=title, bg=T.SURF, fg=T.TEXT, font=T.font("h2"), anchor="w").pack(fill="x")
        tk.Label(body, text="Saved with your picks and ratings, and written to XMP sidecars so Lightroom, "
                            "Capture One and Bridge see them.", bg=T.SURF, fg=T.MUTE, font=T.font("small"),
                 justify="left", wraplength=px(420), anchor="w").pack(fill="x", pady=(px(2), px(12)))

        tk.Label(body, text="Add keywords", bg=T.SURF, fg=T.TEXT, font=T.font("bold"), anchor="w").pack(fill="x")
        self.new_var = tk.StringVar()
        self.entry = ttk.Entry(body, textvariable=self.new_var, width=48)
        self.entry.pack(fill="x", pady=(px(4), 0))
        self.hint = tk.Label(body, text="Separate keywords with commas. Enter saves.", bg=T.SURF, fg=T.FAINT,
                             font=T.font("tiny"), anchor="w")
        self.hint.pack(fill="x", pady=(px(2), 0))

        # keywords already in use: all photos have it -> ticked; some -> half-ticked
        counts: Dict[str, int] = {}
        for p in photos:
            for k in p.keywords:
                counts[k.lower()] = counts.get(k.lower(), 0) + 1
        used = [k for k, _n in (app.lib.all_keywords() if app.lib else [])]
        listed = sorted(used[:MAX_LISTED], key=lambda k: (counts.get(k.lower(), 0) == 0, k.lower()))
        self.boxes: Dict[str, ttk.Checkbutton] = {}
        self._vars: List[tk.IntVar] = []
        self.initial: Dict[str, str] = {}
        if listed:
            tk.Label(body, text="In this shoot", bg=T.SURF, fg=T.TEXT, font=T.font("bold"), anchor="w").pack(
                fill="x", pady=(px(14), px(4)))
            grid = tk.Frame(body, bg=T.SURF)
            grid.pack(fill="x")
            for i, k in enumerate(listed):
                var = tk.IntVar(self, 0)
                self._vars.append(var)  # Tk forgets a variable once Python drops it
                cb = ttk.Checkbutton(grid, text=k, style="Card.TCheckbutton", variable=var)
                have = counts.get(k.lower(), 0)
                state = "all" if have == n else ("some" if have else "none")
                self._show(cb, state)
                cb.configure(command=lambda k=k, cb=cb: self._toggled(k, cb))
                cb.grid(row=i // 3, column=i % 3, sticky="w", padx=(0, px(16)))
                self.boxes[k] = cb
                self.initial[k] = state
            self.wanted = dict(self.initial)
        else:
            self.wanted = {}

        tk.Label(body, text="Caption", bg=T.SURF, fg=T.TEXT, font=T.font("bold"), anchor="w").pack(
            fill="x", pady=(px(14), px(4)))
        captions = {p.caption for p in photos}
        self.caption_mixed = len(captions) > 1
        self.caption = tk.Text(body, height=3, width=48, bg=T.SURF2, fg=T.TEXT, insertbackground=T.TEXT,
                               relief="flat", font=T.font("body"), wrap="word", highlightthickness=1,
                               highlightbackground=T.LINE, highlightcolor=T.ACC_DIM, padx=px(6), pady=px(4))
        self.caption.pack(fill="x")
        if not self.caption_mixed:
            self.caption.insert("1.0", captions.pop() if captions else "")
        else:
            tk.Label(body, text="These photos have different captions. Type one to replace them all.", bg=T.SURF,
                     fg=T.FAINT, font=T.font("tiny"), anchor="w").pack(fill="x", pady=(px(2), 0))
        self._caption_start = self.caption.get("1.0", "end-1c")

        btns = tk.Frame(body, bg=T.SURF)
        btns.pack(fill="x", pady=(px(18), 0))
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=px(8))
        self.entry.bind("<Return>", lambda e: self.save())
        self.center()
        self.entry.focus_set()

    def _show(self, cb: ttk.Checkbutton, state: str) -> None:
        self.setvar(str(cb.cget("variable")), 1 if state == "all" else 0)
        cb.state(["alternate" if state == "some" else "!alternate"])

    def _toggled(self, k: str, cb: ttk.Checkbutton) -> None:
        # clicking cycles: none/some -> all -> none (a half-ticked box can't be set back to "some")
        self.wanted[k] = "none" if self.wanted[k] == "all" else "all"
        self._show(cb, self.wanted[k])

    def changes(self):
        """(keywords to add, keywords to remove, caption or None) from what's on screen."""
        add = split_keywords(self.new_var.get())
        add += [k for k, st in self.wanted.items() if st == "all" and self.initial[k] != "all"]
        remove = [k for k, st in self.wanted.items() if st == "none" and self.initial[k] != "none"]
        text = self.caption.get("1.0", "end-1c").strip()
        caption = None if text == self._caption_start.strip() else text
        return clean_keywords(add), remove, caption

    def save(self) -> None:
        add, remove, caption = self.changes()
        if add or remove or caption is not None:
            self.app.set_keywords(self.photos, add, remove, caption)
            what = [f"{len(add)} added"] if add else []
            what += [f"{len(remove)} removed"] if remove else []
            what += ["caption updated"] if caption is not None else []
            self.app.toast(f"Keywords: {', '.join(what)}.", "ok")
        self.destroy()
