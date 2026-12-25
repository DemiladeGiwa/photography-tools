"""Command palette (Ctrl+K): type a few letters of any action and press Enter.

Every action the app has is listed here with its shortcut, so nothing needs the mouse and the
shortcuts can be learnt by using them. Recently used commands float to the top of an empty search.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, List, Optional, Tuple

from ..core.library import FLAG_PICK, FLAG_REJECT
from . import icons
from . import theme as T
from .theme import px

if TYPE_CHECKING:  # pragma: no cover
    from .app import App

MAX_ROWS = 9
RECENT_KEY = "palette_recent"


@dataclass
class Command:
    title: str
    run: Callable[[], None]
    shortcut: str = ""
    section: str = ""
    needs_library: bool = False
    needs_selection: bool = False
    keywords: str = ""


def fuzzy_score(query: str, text: str) -> Optional[float]:
    """Score how well ``query`` matches ``text`` as an in-order subsequence (higher is better).

    Returns None when some letter of the query is missing. Matches at the start of words and
    runs of consecutive letters score more, so "ex" ranks "Export" above "Next photo".
    """
    q = query.lower().replace(" ", "")
    if not q:
        return 0.0
    t = text.lower()
    score, pos, run = 0.0, -1, 0
    for ch in q:
        nxt = t.find(ch, pos + 1)
        if nxt < 0:
            return None
        at_word = nxt == 0 or not t[nxt - 1].isalnum()
        run = run + 1 if nxt == pos + 1 else 0
        score += 1.0 + (2.0 if at_word else 0.0) + 1.5 * run - 0.02 * (nxt - pos - 1)
        pos = nxt
    if t.startswith(query.lower()):
        score += 3.0
    return score - 0.01 * len(t)


def rank(commands: List[Command], query: str, recent: List[str]) -> List[Command]:
    if not query.strip():
        order = {title: i for i, title in enumerate(recent)}
        return sorted(commands, key=lambda c: (order.get(c.title, len(order)), commands.index(c)))
    scored: List[Tuple[float, int, Command]] = []
    for i, c in enumerate(commands):
        s = fuzzy_score(query, c.title)
        if s is None and c.keywords:
            ks = fuzzy_score(query, c.keywords)
            s = None if ks is None else ks * 0.5 - 2.0  # a title match always ranks first
        if s is not None:
            scored.append((s, -i, c))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c for _, _, c in scored]


def build_commands(app: "App") -> List[Command]:
    """Everything the palette offers. Lambdas look things up at run time, so the list can be built once."""
    from .app import NAV

    def view(key: str) -> Callable[[], None]:
        return lambda: app.switch_view(key)

    def cull(fn: Callable[[], None]) -> Callable[[], None]:
        """Decisions act on the selection in Cull / Groups; from other screens, go to Cull first."""
        def run() -> None:
            if app.current_view not in ("cull", "groups"):
                app.switch_view("cull")
            fn()
        return run

    cmds: List[Command] = [
        Command("Open folder…", app.open_folder, "Ctrl+O", "File", keywords="load shoot browse"),
        Command("Import from card…", view("import"), "Ctrl+I", "File", keywords="sd camera copy"),
        Command("Analyse photos", app.start_analysis, "F5", "File", True, keywords="scan score blur"),
        Command("Re-analyse everything", lambda: app.start_analysis(force=True), "", "File", True),
        Command("Watch folder for new photos", app.toggle_watch, "", "File", True,
                keywords="tether live auto refresh new files"),
    ]
    for key, _icon, label in NAV:
        cmds.append(Command(f"Go to {label}", view(key), "", "Go", key != "import"))
    cmds += [
        Command("Pick", cull(lambda: app.decide_flag(FLAG_PICK)), "P", "Decide", True, True, "flag keep"),
        Command("Reject", cull(lambda: app.decide_flag(FLAG_REJECT)), "X", "Decide", True, True, "flag discard"),
        Command("Clear pick or reject", cull(lambda: app.decide_flag(None)), "U", "Decide", True, True, "unflag"),
    ]
    for n in range(1, 6):
        cmds.append(Command(f"Rate {n} star{'s' if n > 1 else ''}", cull(lambda n=n: app.decide_rating(n)), str(n),
                            "Decide", True, True, "stars rating"))
    cmds.append(Command("Remove stars", cull(lambda: app.decide_rating(0)), "0", "Decide", True, True, "rating"))
    for i, name in enumerate(("Red", "Yellow", "Green", "Blue")):
        cmds.append(Command(f"{name} label", cull(lambda n=name: app.decide_label(n)), str(6 + i), "Decide",
                            True, True, "colour color"))
    cmds += [
        Command("Add keywords…", app.edit_keywords, "Ctrl+T", "Decide", True, True, "tags caption describe"),
        Command("Undo last decision", app.undo_decision, "Ctrl+Z", "Decide", True),
        Command("Keep best, reject the rest", lambda: app.keep_best_of(app._targets()), "", "Decide", True, True),
        Command("Select all", cull(lambda: app.views["cull"].grid.select_all()), "Ctrl+A", "Decide", True),
        Command("Search photos", lambda: (app.switch_view("cull"), app.views["cull"].focus_search()), "Ctrl+F",
                "Decide", True, keywords="find filter"),
        Command("Compare selected", lambda: app.open_compare(app._targets()[:4]), "C", "View", True, True),
        Command("Open in loupe", lambda: app._targets() and app.open_viewer(app._targets()[0]), "Space", "View",
                True, True, "zoom large"),
        Command("Full screen", app.toggle_fullscreen, "F11", "View"),
        Command("Edit photo", lambda: app.open_editor(), "E", "Edit", True, True, "develop adjust"),
        Command("Auto tone", lambda: app.auto_tone_photos(), "A", "Edit", True, True, "exposure fix"),
        Command("Auto tone and white balance", lambda: app.auto_tone_photos(white_balance=True), "", "Edit",
                True, True),
        Command("Copy edits", lambda: app._targets() and app.copy_edits(app._targets()[0]), "Ctrl+Shift+C",
                "Edit", True, True),
        Command("Paste edits", lambda: app.paste_edits(), "Ctrl+Shift+V", "Edit", True, True),
        Command("Reset edits", lambda: app.reset_edits(), "", "Edit", True, True, "clear revert"),
        Command("Save as JPG…", lambda: app.save_selected_as_jpg(), "Ctrl+J", "Export", True, True,
                "jpeg convert"),
        Command("Write XMP sidecars", lambda: (app.switch_view("export"), app.views["export"].write_xmp()), "",
                "Export", True, keywords="lightroom capture one bridge ratings"),
        Command("Settings", app.show_settings, "Ctrl+,", "App", keywords="preferences options"),
        Command("Keyboard shortcuts", app.show_shortcuts, "?", "App", keywords="help keys"),
        Command("Check for updates", lambda: app.check_for_updates(manual=True), "", "App"),
        Command("About Photography Tools", app.show_about, "", "App", keywords="version"),
    ]
    return cmds


class Palette(tk.Frame):
    """The palette itself: a search box over a list, shown near the top of the window."""

    WIDTH = 560

    def __init__(self, app: "App"):
        super().__init__(app, bg=T.LINE)
        self.app = app
        self.commands = build_commands(app)
        self.results: List[Command] = []
        self.index = 0
        inner = tk.Frame(self, bg=T.SURF2)
        inner.pack(padx=1, pady=1, fill="both", expand=True)
        top = tk.Frame(inner, bg=T.SURF2)
        top.pack(fill="x", padx=px(14), pady=(px(12), px(8)))
        tk.Label(top, image=icons.get(app, "search", px(18), T.MUTE), bg=T.SURF2).pack(side="left")
        self.var = tk.StringVar()
        self.entry = tk.Entry(top, textvariable=self.var, bg=T.SURF2, fg=T.TEXT, insertbackground=T.TEXT,
                              relief="flat", font=T.font("h3"), highlightthickness=0, bd=0)
        self.entry.pack(side="left", fill="x", expand=True, padx=(px(10), 0))
        tk.Frame(inner, bg=T.LINE, height=1).pack(fill="x")
        self.list = tk.Frame(inner, bg=T.SURF2)
        self.list.pack(fill="both", expand=True, pady=px(6))
        self.rows = []
        for i in range(MAX_ROWS):
            row = tk.Frame(self.list, bg=T.SURF2, cursor="hand2")
            sec = tk.Label(row, text="", bg=T.SURF2, fg=T.FAINT, font=T.font("small"), width=8, anchor="w")
            sec.pack(side="left", padx=(px(14), 0))
            title = tk.Label(row, text="", bg=T.SURF2, fg=T.TEXT, font=T.font("body"), anchor="w")
            title.pack(side="left", fill="x", expand=True, pady=px(6))
            key = tk.Label(row, text="", bg=T.SURF2, fg=T.MUTE, font=T.font("small"), anchor="e")
            key.pack(side="right", padx=(0, px(14)))
            for w in (row, sec, title, key):
                w.bind("<Button-1>", lambda e, i=i: self._run(i))
                w.bind("<Motion>", lambda e, i=i: self._hover(i))
            self.rows.append((row, sec, title, key))
        self.empty = tk.Label(self.list, text="No matching command", bg=T.SURF2, fg=T.MUTE, font=T.font("small"))
        hint = tk.Label(inner, text="↑ ↓ to move   ·   Enter to run   ·   Esc to close", bg=T.SURF2, fg=T.FAINT,
                        font=T.font("tiny"), anchor="w")
        hint.pack(fill="x", padx=px(14), pady=(0, px(10)))
        self.var.trace_add("write", lambda *_: self._filter())
        for seq, fn in (("<Escape>", lambda e: self.close()), ("<Return>", lambda e: self._run(self.index)),
                        ("<Down>", lambda e: self._move(1)), ("<Up>", lambda e: self._move(-1)),
                        ("<Tab>", lambda e: self._move(1)), ("<FocusOut>", lambda e: self.after(80, self._focus_check))):
            self.entry.bind(seq, lambda e, fn=fn: (fn(e), "break")[1])

    # ------------------------------------------------------------ showing
    def open(self) -> None:
        self.var.set("")
        self._filter()
        self.place(relx=0.5, y=px(70), anchor="n", width=px(self.WIDTH))
        self.lift()
        self.entry.focus_set()

    def close(self) -> None:
        self.place_forget()
        try:
            self.app.focus_set()
        except tk.TclError:
            pass

    def _focus_check(self) -> None:
        try:
            if self.winfo_ismapped() and self.focus_get() is not self.entry:
                self.close()
        except (tk.TclError, KeyError):
            self.close()

    # ------------------------------------------------------------ list
    def _available(self) -> List[Command]:
        has_lib = self.app.lib is not None
        has_sel = has_lib and bool(self.app._targets())
        return [c for c in self.commands
                if (has_lib or not c.needs_library) and (has_sel or not c.needs_selection)]

    def _filter(self) -> None:
        recent = list(self.app.settings.get(RECENT_KEY, []))
        self.results = rank(self._available(), self.var.get(), recent)[:MAX_ROWS]
        self.index = 0
        for i, (row, sec, title, key) in enumerate(self.rows):
            if i < len(self.results):
                c = self.results[i]
                sec.configure(text=c.section)
                title.configure(text=c.title)
                key.configure(text=c.shortcut)
                row.pack(fill="x")
            else:
                row.pack_forget()
        if self.results:
            self.empty.pack_forget()
        else:
            self.empty.pack(pady=px(14))
        self._paint()

    def _paint(self) -> None:
        for i, (row, sec, title, key) in enumerate(self.rows):
            bg = T.SURF if i == self.index else T.SURF2
            for w in (row, sec, title, key):
                if str(w.cget("bg")) != bg:
                    w.configure(bg=bg)
            title.configure(fg=T.TEXT if i == self.index else T.TEXT)

    def _move(self, d: int) -> None:
        if self.results:
            self.index = (self.index + d) % len(self.results)
            self._paint()

    def _hover(self, i: int) -> None:
        if i != self.index:
            self.index = i
            self._paint()

    def _run(self, i: int) -> None:
        if not (0 <= i < len(self.results)):
            return
        c = self.results[i]
        recent = [t for t in self.app.settings.get(RECENT_KEY, []) if t != c.title]
        self.app.settings[RECENT_KEY] = ([c.title] + recent)[:8]
        self.close()
        self.app.after_idle(c.run)
