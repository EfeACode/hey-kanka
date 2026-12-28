"""Kayıt sırasında ekranın sağ üst köşesinde görünen yanıp sönen REC simgesi.

Windows 10/11'de WDA_EXCLUDEFROMCAPTURE ile kullanıcı ekranda net görür ama
kaydedilen MP4 videonun içine girmez.
"""

from __future__ import annotations

import ctypes
import threading
import time
import tkinter as tk
from typing import Callable, Optional


def _exclude_from_capture(win: tk.Misc) -> None:
    """Pencereyi ekran yakalamadan (videodan) gizler; ekranda görünmeye devam eder."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        # WDA_EXCLUDEFROMCAPTURE = 0x00000011 (Windows 10 2004+ / Windows 11)
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x00000011)
    except Exception:
        pass


def _fmt_mmss(seconds: float) -> str:
    sec = max(0, int(seconds))
    return f"{sec // 60:02d}:{sec % 60:02d}"


class RecordingBadge:
    """Ekranda sağ üstte yanıp sönen '● REC 00:12 / 01:00' göstergesi."""

    def __init__(
        self,
        duration_seconds: int,
        on_stop_click: Optional[Callable[[], None]] = None,
        parent: Optional[tk.Misc] = None,
    ) -> None:
        self.duration_seconds = duration_seconds
        self.on_stop_click = on_stop_click
        self.parent = parent
        self._start_time = time.monotonic()
        self._blink_on = True
        self._closed = False
        self._win: Optional[tk.Misc] = None
        self._dot_canvas: Optional[tk.Canvas] = None
        self._dot_id: Optional[int] = None
        self._time_lbl: Optional[tk.Label] = None
        self._thread: Optional[threading.Thread] = None

    def show(self) -> None:
        if self.parent is not None:
            self._build_window(tk.Toplevel(self.parent))
        else:
            # Terminal modunda (main.py) kendi hafif Tkinter thread'inde çalışır
            self._thread = threading.Thread(
                target=self._run_standalone,
                daemon=True,
                name="HeyKankaRecBadge",
            )
            self._thread.start()

    def _run_standalone(self) -> None:
        try:
            root = tk.Tk()
            self._build_window(root)
            root.mainloop()
        except Exception:
            pass

    def _build_window(self, win: tk.Misc) -> None:
        self._win = win
        win.overrideredirect(True)  # type: ignore[attr-defined]
        win.attributes("-topmost", True)  # type: ignore[attr-defined]
        win.attributes("-alpha", 0.92)  # type: ignore[attr-defined]
        win.configure(bg="#ef4444")  # type: ignore[attr-defined]

        body = tk.Frame(win, bg="#18181b", padx=10, pady=6)
        body.pack(fill="both", expand=True, padx=2, pady=2)

        self._dot_canvas = tk.Canvas(body, width=12, height=12, bg="#18181b", highlightthickness=0)
        self._dot_canvas.pack(side="left", padx=(0, 7))
        self._dot_id = self._dot_canvas.create_oval(1, 1, 11, 11, fill="#ef4444", outline="")

        tk.Label(
            body,
            text="REC",
            fg="#ef4444",
            bg="#18181b",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        self._time_lbl = tk.Label(
            body,
            text=f"00:00 / {_fmt_mmss(self.duration_seconds)}",
            fg="#f4f4f5",
            bg="#18181b",
            font=("Consolas", 9, "bold"),
        )
        self._time_lbl.pack(side="left")

        if self.on_stop_click is not None:
            stop_btn = tk.Button(
                body,
                text="■",
                command=self._handle_stop_click,
                fg="#fecaca",
                bg="#7f1d1d",
                activebackground="#991b1b",
                activeforeground="#ffffff",
                bd=0,
                padx=6,
                pady=0,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            )
            stop_btn.pack(side="left", padx=(8, 0))

        win.update_idletasks()
        w = win.winfo_reqwidth()
        h = win.winfo_reqheight()
        sw = win.winfo_screenwidth()
        x = max(12, sw - w - 20)
        y = 18
        win.geometry(f"{w}x{h}+{x}+{y}")  # type: ignore[attr-defined]

        _exclude_from_capture(win)
        self._tick()

    def _handle_stop_click(self) -> None:
        if self.on_stop_click is not None:
            threading.Thread(target=self.on_stop_click, daemon=True).start()

    def _tick(self) -> None:
        if self._closed or self._win is None:
            return
        try:
            elapsed = min(self.duration_seconds, time.monotonic() - self._start_time)
            self._blink_on = not self._blink_on
            if self._dot_canvas is not None and self._dot_id is not None:
                self._dot_canvas.itemconfig(
                    self._dot_id,
                    fill="#ef4444" if self._blink_on else "#450a0a",
                )
            if self._time_lbl is not None:
                self._time_lbl.configure(
                    text=f"{_fmt_mmss(elapsed)} / {_fmt_mmss(self.duration_seconds)}"
                )
            self._win.after(500, self._tick)
        except Exception:
            pass

    def close(self) -> None:
        self._closed = True
        win = self._win
        self._win = None
        if win is None:
            return

        def _destroy() -> None:
            try:
                if isinstance(win, tk.Tk):
                    win.quit()
                win.destroy()
            except Exception:
                pass

        try:
            win.after(0, _destroy)
        except Exception:
            _destroy()
