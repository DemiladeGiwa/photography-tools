"""Background work for the main window: one task at a time on a worker thread, with a progress bar,
an ETA and a Stop button in the top bar. Results come back to the Tk thread through a queue that
``_poll_task`` drains every 60 ms (Tk isn't thread-safe, so workers never touch widgets)."""

from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from typing import Callable, Optional

from . import theme as T
from .theme import px


class TaskRunnerMixin:
    """Mixed into :class:`App`; uses its top-bar widgets (``progress``, ``stop_btn``, ``task_label``)."""

    def _when_idle(self, fn) -> None:
        if self.busy:
            self.after(300, lambda: self._when_idle(fn))
        else:
            fn()

    @property
    def busy(self) -> bool:
        return self._task_thread is not None and self._task_thread.is_alive()

    def run_task(self, label: str, work: Callable, on_done: Callable, on_error: Optional[Callable] = None,
                 indeterminate: bool = False) -> None:
        if self.busy:
            self.toast("Please wait for the current task to finish (or press Stop).", "warn")
            return
        self._task_stop = False
        self.analyse_btn.pack_forget()
        self.progress.pack(side="left")
        self.stop_btn.pack(side="left", padx=(px(8), 0))
        self.task_label.pack_forget()
        self.task_label.pack(side="left", padx=px(10))
        self.task_label.configure(text=label, fg=T.TEXT)
        if indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        else:
            self.progress.configure(mode="determinate", value=0, maximum=100)
        t0 = time.monotonic()

        def progress(done, total, name=""):
            self._task_q.put(("progress", done, total, name, t0))

        def target():
            try:
                res = work(progress, lambda: self._task_stop)
                self._task_q.put(("done", on_done, res))
            except Exception as e:  # noqa: BLE001
                tb = traceback.format_exc()
                self._task_q.put(("error", on_error, e, tb))

        self._task_label_base = label
        self._task_thread = threading.Thread(target=target, daemon=True)
        self._task_thread.start()

    def stop_task(self) -> None:
        self._task_stop = True
        self.task_label.configure(text="Stopping…")

    def _end_task_ui(self) -> None:
        self.images.defer_uncached = False
        self.progress.stop()
        self.progress.pack_forget()
        self.stop_btn.pack_forget()
        self.task_label.pack_forget()
        self.analyse_btn.pack(side="left")
        self.task_label.pack(side="left", padx=px(10))
        self.task_label.configure(text="", fg=T.MUTE)
        self._update_analyse_hint()

    def _poll_task(self) -> None:
        try:
            while True:
                msg = self._task_q.get_nowait()
                if msg[0] == "progress":
                    _, done, total, name, t0 = msg
                    if total:
                        if str(self.progress.cget("mode")) != "determinate" or float(self.progress.cget("maximum")) != total:
                            self.progress.stop()
                            self.progress.configure(mode="determinate", maximum=total, value=0)
                        self._progress_target = done
                        self._smooth_progress()
                        el = time.monotonic() - t0
                        eta = ""
                        if done > 3 and done < total:
                            rem = el / done * (total - done)
                            eta = f" · about {int(rem // 60)}m {int(rem % 60)}s left" if rem >= 60 else f" · {int(rem)}s left"
                        self.task_label.configure(text=f"{self._task_label_base} {done}/{total}{eta}")
                elif msg[0] == "done":
                    _, cb, res = msg
                    self._end_task_ui()
                    try:
                        cb(res)
                    except Exception:
                        self._report_exception(*sys.exc_info())
                elif msg[0] == "error":
                    _, cb, e, tb = msg
                    self._end_task_ui()
                    if cb:
                        cb(e)
                    else:
                        self._show_error(e, tb)
        except queue.Empty:
            pass
        if self._analysis_updates and time.monotonic() - self._last_live_refresh > 0.6:
            keys = self._analysis_updates
            self._analysis_updates = set()
            self._last_live_refresh = time.monotonic()
            for k in keys:
                self.images.invalidate(k)
            if self.current_view == "cull":
                self.views["cull"].grid.redraw()
            self.refresh_counts()
        self.after(60, self._poll_task)

    def _smooth_progress(self) -> None:
        """Glide the bar towards the latest value instead of jumping."""
        if getattr(self, "_progress_job", None):
            return

        def tick():
            self._progress_job = None
            try:
                cur = float(self.progress.cget("value"))
            except tk.TclError:
                return
            target = getattr(self, "_progress_target", cur)
            nxt = cur + (target - cur) * 0.35
            if abs(target - nxt) < 0.05:
                nxt = target
            self.progress.configure(value=nxt)
            if nxt != target:
                self._progress_job = self.after(16, tick)

        self._progress_job = self.after(16, tick)
