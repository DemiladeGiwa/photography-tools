"""'Save as JPG' window: where, how big, what quality, with or without edits. Choices are remembered."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import List

from ..core.library import Photo
from ..core.web_export import SIZE_PRESETS
from . import theme as T
from .dialogs import _Dialog
from .theme import px

DEFAULTS = {"quality": 95, "size": "Full size", "edits": True, "exif": True, "subfolder": True, "open": True,
            "rename": ""}


class SaveJpgDialog(_Dialog):
    def __init__(self, app, photos: List[Photo]):
        super().__init__(app, "Save as JPG")
        self.photos = photos
        lib = app.lib
        o = dict(DEFAULTS)
        o.update(app.settings.get("jpg_opts", {}))
        n = len(photos)
        n_edit = sum(1 for p in photos if p.edited)
        n_raw = sum(1 for p in photos if p.has_raw)

        body = tk.Frame(self, bg=T.SURF)
        body.pack(fill="both", expand=True, padx=px(22), pady=(px(18), px(8)))
        tk.Label(body, text=f"Save {n} photo{'s' if n != 1 else ''} as JPG", bg=T.SURF, fg=T.TEXT,
                 font=T.font("h2"), anchor="w").pack(fill="x")
        bits = []
        if n_raw:
            bits.append(f"{n_raw} RAW")
        if n_edit:
            bits.append(f"{n_edit} edited")
        tk.Label(body, text=("  ·  ".join(bits) + ".  " if bits else "") + "Originals are never changed.",
                 bg=T.SURF, fg=T.MUTE, font=T.font("small"), anchor="w").pack(fill="x", pady=(px(2), px(12)))

        def row(label):
            r = tk.Frame(body, bg=T.SURF)
            r.pack(fill="x", pady=px(3))
            tk.Label(r, text=label, bg=T.SURF, fg=T.MUTE, width=11, anchor="w").pack(side="left")
            return r

        r = row("Folder")
        self.dest = tk.StringVar(value=app.settings.get("jpg_dest") or (str(lib.root.parent) if lib else ""))
        ttk.Entry(r, textvariable=self.dest, width=38).pack(side="left", fill="x", expand=True)
        ttk.Button(r, text="…", width=3, command=self._browse).pack(side="left", padx=(px(4), 0))
        self.subfolder = tk.BooleanVar(value=o["subfolder"])
        r = row("")
        ttk.Checkbutton(r, text=f"In a new folder \"{lib.root.name if lib else ''} - JPG\"", variable=self.subfolder,
                        style="Card.TCheckbutton").pack(side="left")

        r = row("Size")
        self.size = ttk.Combobox(r, state="readonly", values=list(SIZE_PRESETS.keys()), width=24)
        self.size.set(o["size"] if o["size"] in SIZE_PRESETS else "Full size")
        self.size.pack(side="left")

        r = row("Quality")
        self.quality = tk.IntVar(value=int(o["quality"]))
        self.q_label = tk.Label(r, text="", bg=T.SURF, fg=T.TEXT, width=12, anchor="w", font=T.font("small"))
        ttk.Scale(r, from_=60, to=100, variable=self.quality, command=lambda v: self._q_text()).pack(
            side="left", fill="x", expand=True)
        self.q_label.pack(side="left", padx=(px(8), 0))
        self._q_text()

        r = row("Rename")
        self.rename = tk.StringVar(value=o["rename"])
        e = ttk.Entry(r, textvariable=self.rename)
        e.pack(side="left", fill="x", expand=True)
        T.tip(e, "Optional, e.g. {date}_{seq:3} or Wedding_{seq:4}. Leave empty to keep the file names.")

        opts = tk.Frame(body, bg=T.SURF)
        opts.pack(fill="x", pady=(px(10), 0))
        self.edits = tk.BooleanVar(value=o["edits"])
        cb = ttk.Checkbutton(opts, text=f"Apply edits from the Edit screen ({n_edit} of these photos)" if n_edit else
                             "Apply edits from the Edit screen", variable=self.edits, style="Card.TCheckbutton")
        cb.pack(anchor="w")
        if not n_edit:
            cb.configure(state="disabled")
        self.exif = tk.BooleanVar(value=o["exif"])
        ttk.Checkbutton(opts, text="Keep camera info (EXIF)", variable=self.exif, style="Card.TCheckbutton").pack(
            anchor="w")
        self.open = tk.BooleanVar(value=o["open"])
        ttk.Checkbutton(opts, text="Show the folder when done", variable=self.open, style="Card.TCheckbutton").pack(
            anchor="w")

        btns = tk.Frame(self, bg=T.SURF)
        btns.pack(fill="x", padx=px(22), pady=(px(8), px(18)))
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=px(8))
        self.bind("<Return>", lambda e: self.save())
        self.center()
        self.grab_set()

    def _q_text(self) -> None:
        q = int(round(float(self.quality.get())))
        self.quality.set(q)
        word = "maximum" if q >= 98 else "very high" if q >= 92 else "high" if q >= 85 else "good" if q >= 75 \
            else "small files"
        self.q_label.configure(text=f"{q}  ({word})")

    def _browse(self) -> None:
        d = filedialog.askdirectory(title="Save JPGs to…", initialdir=self.dest.get() or None, parent=self)
        if d:
            self.dest.set(d)

    def save(self) -> None:
        dest = self.dest.get().strip()
        if not dest:
            return self._browse()
        size = self.size.get()
        opts = {"quality": int(self.quality.get()), "size": size, "edits": bool(self.edits.get()),
                "exif": bool(self.exif.get()), "subfolder": bool(self.subfolder.get()), "open": bool(self.open.get()),
                "rename": self.rename.get().strip()}
        s = self.app.settings
        s["jpg_opts"] = opts
        s["jpg_dest"] = dest
        T.save_settings(s)
        run = dict(opts, dest=str(Path(dest)), long_edge=SIZE_PRESETS.get(size, 0))
        photos = self.photos
        self.destroy()
        self.app.run_save_jpg(photos, run)
