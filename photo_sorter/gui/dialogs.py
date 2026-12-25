"""Settings and About windows."""

from __future__ import annotations

import platform
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .. import __version__
from ..core import analysis
from ..core import file_operations as fo
from ..core.image_loader import HAS_HEIF, HAS_RAWPY
from . import theme as T
from .theme import px

APP_DATA = Path.home() / ".photo_sorter"


class _Dialog(tk.Toplevel):
    def __init__(self, app, title: str):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.configure(bg=T.SURF)
        self.transient(app)
        self.resizable(False, False)
        self.bind("<Escape>", lambda e: self.destroy())
        try:
            self.iconphoto(False, app._icon_img)
        except Exception:
            pass

    def center(self) -> None:
        self.update_idletasks()
        x = self.app.winfo_rootx() + (self.app.winfo_width() - self.winfo_width()) // 2
        y = self.app.winfo_rooty() + (self.app.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.focus_set()


class SettingsDialog(_Dialog):
    def __init__(self, app):
        super().__init__(app, "Settings")
        s = app.settings
        body = tk.Frame(self, bg=T.SURF)
        body.pack(fill="both", expand=True, padx=px(22), pady=px(18))

        def section(text):
            tk.Label(body, text=text.upper(), bg=T.SURF, fg=T.FAINT, font=T.font("tiny"), anchor="w").pack(
                fill="x", pady=(px(12), px(4)))

        self.vars = {}

        def check(key, text, default=True):
            v = tk.BooleanVar(value=s.get(key, default))
            ttk.Checkbutton(body, text=text, variable=v, style="Card.TCheckbutton").pack(anchor="w")
            self.vars[key] = v

        section("General")
        check("reopen_last", "Reopen the last folder on start")
        check("auto_analyze", "Analyse new photos automatically when a folder opens")
        check("auto_advance", "Auto-advance after pick / reject / rating")
        check("animations", "Animations")
        check("check_updates", "Check for updates when the app starts")

        section("Performance")
        r = tk.Frame(body, bg=T.SURF)
        r.pack(fill="x")
        tk.Label(r, text="Analysis threads", bg=T.SURF, fg=T.TEXT).pack(side="left")
        self.threads = tk.IntVar(value=int(s.get("threads", 0) or 0))
        ttk.Spinbox(r, from_=0, to=32, width=4, textvariable=self.threads).pack(side="right")
        tk.Label(body, text=f"0 = automatic ({analysis.DEFAULT_WORKERS} on this computer). Lower it to keep the "
                            "computer responsive while analysing.", bg=T.SURF, fg=T.MUTE, font=T.font("small"),
                 justify="left", wraplength=px(380), anchor="w").pack(fill="x")

        section("Your name on exported photos")
        self.text_vars = {}
        for key, label, hint in (("artist", "Photographer", "e.g. Demi Giwa"),
                                 ("copyright", "Copyright", "e.g. © 2026 Demi Giwa. All rights reserved.")):
            r = tk.Frame(body, bg=T.SURF)
            r.pack(fill="x", pady=1)
            tk.Label(r, text=label, bg=T.SURF, fg=T.TEXT, width=12, anchor="w").pack(side="left")
            v = tk.StringVar(value=s.get(key, ""))
            e = ttk.Entry(r, textvariable=v, width=34)
            e.pack(side="left", fill="x", expand=True)
            T.tip(e, hint)
            self.text_vars[key] = v
        tk.Label(body, text="Written into the EXIF of every JPG you save, share-ready export and gallery.",
                 bg=T.SURF, fg=T.MUTE, font=T.font("small"), justify="left", wraplength=px(380),
                 anchor="w").pack(fill="x")

        section("Data")
        r = tk.Frame(body, bg=T.SURF)
        r.pack(fill="x")
        ttk.Button(r, text="Open settings & logs folder", style="Small.TButton",
                   command=lambda: (APP_DATA.mkdir(exist_ok=True), fo.open_in_file_manager(APP_DATA))).pack(side="left")
        if app.lib is not None:
            ttk.Button(r, text="Re-analyse this folder", style="Small.TButton",
                       command=lambda: (self.destroy(), app.start_analysis(force=True))).pack(side="left", padx=px(6))
        tk.Label(body, text="Each photo folder keeps its analysis and your decisions in a hidden "
                            ".photo_sorter_cache folder, so they travel with the photos.", bg=T.SURF, fg=T.MUTE,
                 font=T.font("small"), justify="left", wraplength=px(380), anchor="w").pack(fill="x", pady=(px(6), 0))

        btns = tk.Frame(self, bg=T.SURF)
        btns.pack(fill="x", padx=px(22), pady=(0, px(18)))
        ttk.Button(btns, text="About", style="Small.TButton", command=lambda: AboutDialog(app)).pack(side="left")
        ttk.Button(btns, text="Check for updates", style="Small.TButton",
                   command=lambda: app.check_for_updates(manual=True)).pack(side="left", padx=px(6))
        ttk.Button(btns, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=px(8))
        self.center()

    def save(self) -> None:
        s = self.app.settings
        for k, v in self.vars.items():
            s[k] = bool(v.get())
        for k, v in self.text_vars.items():
            s[k] = v.get().strip()
        try:
            s["threads"] = max(0, int(self.threads.get()))
        except (tk.TclError, ValueError):
            s["threads"] = 0
        self.app.auto_advance.set(s["auto_advance"])
        T.ANIMATIONS_ON = s["animations"]
        T.save_settings(s)
        self.destroy()
        self.app.toast("Settings saved.", "ok")


def _faces_available() -> bool:
    from ..core import faces

    return faces.available()


class AboutDialog(_Dialog):
    def __init__(self, app):
        super().__init__(app, "About Photography Tools")
        body = tk.Frame(self, bg=T.SURF)
        body.pack(fill="both", expand=True, padx=px(26), pady=px(22))
        tk.Label(body, text="Photography Tools", bg=T.SURF, fg=T.TEXT, font=T.font("big")).pack(anchor="w")
        tk.Label(body, text=f"Version {__version__}", bg=T.SURF, fg=T.ACC, font=T.font("bold")).pack(anchor="w")
        tk.Label(body, text="Cull, edit, organise and deliver photo shoots.\nMade by Demi. Free to use and share "
                            "(MIT licence).", bg=T.SURF, fg=T.MUTE, justify="left").pack(anchor="w", pady=(px(8), px(12)))
        info = [
            ("RAW support", "Yes (rawpy)" if HAS_RAWPY else "Off - install rawpy"),
            ("HEIC support", "Yes" if HAS_HEIF else "Off - install pillow-heif"),
            ("Face detection", "Yes (YuNet, MIT licence)" if _faces_available() else "Off - needs OpenCV 4.8+"),
            ("Python", platform.python_version()),
            ("System", f"{platform.system()} {platform.release()}"),
            ("Settings", str(APP_DATA)),
        ]
        for k, v in info:
            r = tk.Frame(body, bg=T.SURF)
            r.pack(fill="x")
            tk.Label(r, text=k, bg=T.SURF, fg=T.MUTE, width=14, anchor="w", font=T.font("small")).pack(side="left")
            tk.Label(r, text=v, bg=T.SURF, fg=T.TEXT, anchor="w", font=T.font("small")).pack(side="left")
        r = tk.Frame(body, bg=T.SURF)
        r.pack(fill="x", pady=(px(16), 0))
        ttk.Button(r, text="Check for updates", style="Small.TButton",
                   command=lambda: app.check_for_updates(manual=True)).pack(side="left")
        ttk.Button(r, text="Close", command=self.destroy).pack(side="right")
        self.center()


class ImportSelectionDialog(_Dialog):
    """Paste (or open) the list a client sent from the proofing gallery and mark those photos."""

    ACTIONS = [("pick", "Mark them as picks"), ("label:Purple", "Give them a purple label"),
               ("rating:5", "Give them 5 stars")]

    def __init__(self, app):
        super().__init__(app, "Import client selection")
        self.resizable(True, True)
        body = tk.Frame(self, bg=T.SURF)
        body.pack(fill="both", expand=True, padx=px(22), pady=(px(18), px(8)))
        tk.Label(body, text="Import client selection", bg=T.SURF, fg=T.TEXT, font=T.font("h2"), anchor="w").pack(
            fill="x")
        tk.Label(body, text="Paste the list your client sent (from the gallery's 'Send my selection', an e-mail, "
                            "a chat...). File names are found anywhere in the text.", bg=T.SURF, fg=T.MUTE,
                 font=T.font("small"), anchor="w", justify="left", wraplength=px(460)).pack(fill="x",
                                                                                          pady=(px(2), px(8)))
        self.text = tk.Text(body, height=12, width=60, bg=T.BG, fg=T.TEXT, insertbackground=T.TEXT, relief="flat",
                            font=T.font("mono"), highlightthickness=1, highlightbackground=T.LINE)
        self.text.pack(fill="both", expand=True)
        self.text.bind("<<Modified>>", self._changed)
        try:
            clip = app.clipboard_get()
            from ..core.proofing import parse_selection

            if parse_selection(clip):
                self.text.insert("1.0", clip)
        except Exception:
            pass
        r = tk.Frame(body, bg=T.SURF)
        r.pack(fill="x", pady=(px(8), 0))
        ttk.Button(r, text="Open a file…", style="Small.TButton", command=self._open).pack(side="left")
        self.found = tk.Label(r, text="", bg=T.SURF, fg=T.ACC, font=T.font("small"))
        self.found.pack(side="left", padx=px(10))
        self.action = tk.StringVar(value=app.settings.get("selection_action", "pick"))
        for value, label in self.ACTIONS:
            ttk.Radiobutton(body, text=label, value=value, variable=self.action, style="Card.TRadiobutton").pack(
                anchor="w")
        btns = tk.Frame(self, bg=T.SURF)
        btns.pack(fill="x", padx=px(22), pady=(px(8), px(18)))
        ttk.Button(btns, text="Apply", style="Accent.TButton", command=self.apply).pack(side="right")
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=px(8))
        self._changed()
        self.center()

    def _open(self) -> None:
        from tkinter import filedialog

        f = filedialog.askopenfilename(parent=self, title="Client's selection",
                                       filetypes=[("Text", "*.txt"), ("All files", "*.*")])
        if f:
            try:
                self.text.delete("1.0", "end")
                self.text.insert("1.0", Path(f).read_text(encoding="utf-8", errors="replace"))
            except OSError as e:
                self.app.toast(f"Couldn't read that file: {e}", "error")

    def _matches(self):
        from ..core.proofing import match_selection, parse_selection

        stems = parse_selection(self.text.get("1.0", "end"))
        matched, missing = match_selection(self.app.lib, stems) if self.app.lib else ([], stems)
        return stems, matched, missing

    def _changed(self, _e=None) -> None:
        self.text.edit_modified(False)
        stems, matched, missing = self._matches()
        if not stems:
            self.found.configure(text="No file names found yet", fg=T.MUTE)
        else:
            self.found.configure(text=f"{len(matched)} photos found" + (f" · {len(missing)} not in this folder"
                                                                        if missing else ""),
                                 fg=T.ACC if matched else T.WARN)

    def apply(self) -> None:
        from ..core.proofing import apply_selection

        stems, matched, missing = self._matches()
        if not matched:
            return self.app.toast("None of those names are photos in this folder.", "warn")
        self.app.settings["selection_action"] = self.action.get()
        self.app.push_undo(matched)
        apply_selection(self.app.lib, matched, self.action.get())
        self.destroy()
        self.app.refresh_all()
        msg = f"Marked {len(matched)} photos from the client's selection."
        if missing:
            msg += f" {len(missing)} names weren't found: " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "")
        self.app.toast(msg, "warn" if missing else "ok", action=("Undo", self.app.undo_decision))
        if self.action.get() == "pick":
            self.app.show_flag_filter("picks")
