"""Hey Kanka - Arka planda çalışan sistem tepsisi + otomatik açılan yüzen pencere uygulaması.

`pythonw.exe app.py` ile konsol penceresi olmadan arka planda çalışır:
- Mikrofonu düşük CPU ile sürekli takip eder.
- 'Hey kanka' dediğinde yüzen arayüz otomatik açılır, işlemi gösterir ve bitince tekrar gizlenir.
- Sistem tepsisinden (sağ alt) aç/kapat, duraklat ve Windows başlangıcında otomatik başlat ayarlanabilir.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional

from PIL import Image, ImageDraw
import pystray

import agent
import config
import recorder
import tools
from listener import VoiceListener, play_beep
from recording_overlay import RecordingBadge

APP_DIR = Path(__file__).resolve().parent
LOG_PATH = APP_DIR / "heykanka.log"
STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
STARTUP_LNK = STARTUP_DIR / "HeyKanka.lnk"

# pythonw.exe ile çalışırken stdout/stderr None olur; print() çağrılarının çökmemesi için log dosyasına yönlendir
if sys.stdout is None or sys.stderr is None:
    _log_file = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file


def _acquire_single_instance() -> bool:
    """Aynı anda yalnızca tek bir Hey Kanka kopyasının çalışmasını garanti eder."""
    try:
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\HeyKankaAssistantMutex")
        if mutex and ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        # Referansı süreç boyunca canlı tut
        globals()["_SINGLE_INSTANCE_MUTEX"] = mutex
    except Exception:
        pass
    return True


def _make_tray_image(color: str) -> Image.Image:
    """Sistem tepsisi için dinamik renkli ikon üretir."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill="#0f172a", outline=color, width=5)
    draw.ellipse((20, 20, size - 20, size - 20), fill=color)
    return img


def _is_autostart_enabled() -> bool:
    return STARTUP_LNK.exists()


def _set_autostart(enable: bool) -> bool:
    """Windows Başlangıç klasörüne kısayol ekler veya kaldırır."""
    if not enable:
        try:
            if STARTUP_LNK.exists():
                STARTUP_LNK.unlink()
            return True
        except Exception as exc:
            print(f"[Autostart] Kaldırılamadı: {exc}")
            return False

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        pythonw = Path(sys.executable)

    ps_script = (
        "$WshShell = New-Object -ComObject WScript.Shell; "
        f"$Shortcut = $WshShell.CreateShortcut('{STARTUP_LNK}'); "
        f"$Shortcut.TargetPath = '{pythonw}'; "
        f"$Shortcut.Arguments = '\"{APP_DIR / 'app.py'}\"'; "
        f"$Shortcut.WorkingDirectory = '{APP_DIR}'; "
        "$Shortcut.Description = 'Hey Kanka - Yerel Sesli Asistan'; "
        "$Shortcut.Save()"
    )
    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            check=True,
            creationflags=creation_flags,
        )
        return True
    except Exception as exc:
        print(f"[Autostart] Oluşturulamadı: {exc}")
        return False


class _UITeeStream:
    """stdout/stderr çıktısını hem log dosyasına/terminale hem canlı uygulama ekranına yazar."""

    def __init__(self, target, on_line: Callable[[str], None]) -> None:
        self._target = target
        self._on_line = on_line
        self._buf = ""
        self._lock = threading.Lock()

    def write(self, data: str) -> int:
        if not data:
            return 0
        try:
            if self._target is not None:
                self._target.write(data)
        except Exception:
            pass

        with self._lock:
            self._buf += data
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                clean = line.rstrip("\r")
                if clean.strip():
                    try:
                        self._on_line(clean)
                    except Exception:
                        pass
        return len(data)

    def flush(self) -> None:
        try:
            if self._target is not None:
                self._target.flush()
        except Exception:
            pass

    def isatty(self) -> bool:
        return False


class HeyKankaApp:
    """Sistem tepsisi + 'Hey kanka' deyince otomatik açılan yüzen pencere."""

    STATE_COLORS = {
        "loading": "#94a3b8",
        "ready": "#22d3ee",
        "listening": "#22c55e",
        "thinking": "#f59e0b",
        "acting": "#38bdf8",
        "confirm": "#f97316",
        "done": "#22c55e",
        "error": "#ef4444",
        "paused": "#64748b",
    }

    def __init__(self) -> None:
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.task_cancel_event = threading.Event()
        self.task_busy_lock = threading.Lock()

        self._hide_timer_id: Optional[str] = None
        self._drag_x = 0
        self._drag_y = 0
        self._visible = False
        self._tray: Optional[pystray.Icon] = None
        self._rec_badge: Optional[RecordingBadge] = None
        self._listener: Optional[VoiceListener] = None
        self._cleared_for_wake = False
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr

        # Masaüstündeki kayıt klasörünü hazır tut
        try:
            config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            print(f"[Klasör Uyarı] Kayıt klasörü oluşturulamadı: {exc}")

        self.root = tk.Tk()
        self.root.title("Hey Kanka")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.96)
        self.root.configure(bg="#38bdf8")  # İnce dış çerçeve

        self._build_ui()
        self._position_bottom_center()
        self.root.withdraw()

        # Tüm print()/terminal çıktılarını canlı olarak uygulama penceresine yönlendir
        sys.stdout = _UITeeStream(self._orig_stdout, self._queue_log_line)  # type: ignore[assignment]
        sys.stderr = _UITeeStream(self._orig_stderr, self._queue_log_line)  # type: ignore[assignment]

        recorder.set_recording_callbacks(
            on_start=self._on_recording_start,
            on_stop=self._on_recording_stop,
        )
        self._setup_tray()
        self._start_voice_thread()

        # İlk açılışta kısa bilgilendirme gösterip tepsiye gizle
        self.root.after(200, lambda: self._show_brief("loading", "Başlatılıyor", "Ses modeli yükleniyor..."))

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg="#0f172a", padx=16, pady=12)
        outer.pack(fill="both", expand=True, padx=2, pady=2)

        # Üst başlık çubuğu (sürüklenebilir)
        header = tk.Frame(outer, bg="#0f172a")
        header.pack(fill="x")
        header.bind("<Button-1>", self._start_drag)
        header.bind("<B1-Motion>", self._on_drag)

        self.dot_canvas = tk.Canvas(header, width=14, height=14, bg="#0f172a", highlightthickness=0)
        self.dot_canvas.pack(side="left", padx=(0, 8))
        self.dot_id = self.dot_canvas.create_oval(2, 2, 12, 12, fill="#22d3ee", outline="")

        title_lbl = tk.Label(
            header,
            text="Hey Kanka",
            fg="#f8fafc",
            bg="#0f172a",
            font=("Segoe UI", 11, "bold"),
        )
        title_lbl.pack(side="left")
        title_lbl.bind("<Button-1>", self._start_drag)
        title_lbl.bind("<B1-Motion>", self._on_drag)

        self.badge_lbl = tk.Label(
            header,
            text="Hazır",
            fg="#38bdf8",
            bg="#1e293b",
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=2,
        )
        self.badge_lbl.pack(side="left", padx=(10, 0))

        hide_btn = tk.Button(
            header,
            text="—",
            command=self.hide_window,
            fg="#94a3b8",
            bg="#1e293b",
            activebackground="#334155",
            activeforeground="#f8fafc",
            bd=0,
            padx=8,
            pady=1,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        hide_btn.pack(side="right", padx=(6, 0))

        self.stop_btn = tk.Button(
            header,
            text="Durdur",
            command=self._cancel_current_task,
            fg="#fca5a5",
            bg="#450a0a",
            activebackground="#7f1d1d",
            activeforeground="#ffffff",
            bd=0,
            padx=10,
            pady=1,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
            state="disabled",
        )
        self.stop_btn.pack(side="right")

        # Komut ve canlı durum alanı
        self.cmd_lbl = tk.Label(
            outer,
            text="“Hey kanka” diyerek seslenebilirsin.",
            fg="#e2e8f0",
            bg="#0f172a",
            font=("Segoe UI", 11, "bold"),
            anchor="w",
            justify="left",
            wraplength=520,
        )
        self.cmd_lbl.pack(fill="x", pady=(10, 2))

        self.status_lbl = tk.Label(
            outer,
            text="Arka planda mikrofon dinleniyor...",
            fg="#94a3b8",
            bg="#0f172a",
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=520,
        )
        self.status_lbl.pack(fill="x", pady=(0, 8))

        # Canlı terminal çıktısı alanı (her yeni komutta sıfırlanır)
        log_frame = tk.Frame(outer, bg="#020617", padx=8, pady=6)
        log_frame.pack(fill="both", expand=True, pady=(0, 8))

        log_scroll = tk.Scrollbar(log_frame, orient="vertical")
        log_scroll.pack(side="right", fill="y")

        self.log_box = tk.Text(
            log_frame,
            height=7,
            bg="#020617",
            fg="#cbd5e1",
            insertbackground="#38bdf8",
            selectbackground="#1e3a5f",
            bd=0,
            highlightthickness=0,
            wrap="word",
            font=("Consolas", 9),
            state="disabled",
            yscrollcommand=log_scroll.set,
        )
        self.log_box.pack(side="left", fill="both", expand=True)
        log_scroll.configure(command=self.log_box.yview)
        self.log_box.bind("<Button-1>", lambda _e: self._cancel_auto_hide())

        self.log_box.tag_configure("cyan", foreground="#38bdf8")
        self.log_box.tag_configure("amber", foreground="#fbbf24")
        self.log_box.tag_configure("blue", foreground="#60a5fa")
        self.log_box.tag_configure("green", foreground="#4ade80")
        self.log_box.tag_configure("orange", foreground="#fb923c")
        self.log_box.tag_configure("red", foreground="#f87171")
        self.log_box.tag_configure("default", foreground="#cbd5e1")

        # Hızlı metin giriş kutusu (isteğe bağlı yazarak komut verme)
        input_row = tk.Frame(outer, bg="#1e293b", padx=8, pady=5)
        input_row.pack(fill="x")

        self.entry = tk.Entry(
            input_row,
            bg="#1e293b",
            fg="#f8fafc",
            insertbackground="#38bdf8",
            bd=0,
            font=("Segoe UI", 10),
        )
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self._on_text_submit)
        self.entry.bind("<FocusIn>", lambda _e: self._cancel_auto_hide())
        self.entry.bind("<Escape>", lambda _e: self.hide_window())

        send_btn = tk.Button(
            input_row,
            text="Gönder",
            command=self._on_text_submit,
            fg="#0f172a",
            bg="#38bdf8",
            activebackground="#7dd3fc",
            bd=0,
            padx=10,
            pady=2,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        send_btn.pack(side="right", padx=(8, 0))

    def _position_bottom_center(self) -> None:
        w, h = 560, 325
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(20, (sw - w) // 2)
        y = max(20, sh - h - 72)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _clear_log(self) -> None:
        try:
            self.log_box.configure(state="normal")
            self.log_box.delete("1.0", "end")
            self.log_box.configure(state="disabled")
        except Exception:
            pass

    def _queue_log_line(self, line: str) -> None:
        if self.stop_event.is_set():
            return
        try:
            self.root.after(0, self._append_log_line, line)
        except Exception:
            pass

    def _append_log_line(self, line: str) -> None:
        try:
            stripped = line.lstrip()
            tag = "default"
            if stripped.startswith(("[Algılandı]", "[Komut]", "[Hey Kanka]")):
                tag = "cyan"
            elif stripped.startswith("[Adım"):
                tag = "amber"
            elif stripped.startswith("[Aksiyon]"):
                tag = "blue"
            elif stripped.startswith(("[Sonuç]", "[Tamam]", "[Ekran Kaydı Tamamlandı]", "[Ses]")):
                tag = "green"
            elif stripped.startswith(("[Uyarı]", "[Ses Uyarı]", "[Klasör Uyarı]")):
                tag = "orange"
            elif stripped.startswith(("[Hata]", "[İptal]", "[Ekran Kaydı Hatası]", "[Dinleyici Hatası]")):
                tag = "red"

            self.log_box.configure(state="normal")
            self.log_box.insert("end", line + "\n", tag)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        except Exception:
            pass

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_drag(self, event: tk.Event) -> None:
        x = self.root.winfo_x() + (event.x - self._drag_x)
        y = self.root.winfo_y() + (event.y - self._drag_y)
        self.root.geometry(f"+{x}+{y}")

    def _cancel_auto_hide(self) -> None:
        if self._hide_timer_id is not None:
            try:
                self.root.after_cancel(self._hide_timer_id)
            except Exception:
                pass
            self._hide_timer_id = None

    def _schedule_auto_hide(self, delay_ms: int = 4000) -> None:
        self._cancel_auto_hide()

        def _try_hide() -> None:
            self._hide_timer_id = None
            # Kullanıcı yazı yazıyorsa veya görev çalışıyorsa gizleme
            if self.task_busy_lock.locked():
                return
            if self.root.focus_get() == self.entry and self.entry.get().strip():
                return
            self.hide_window()

        self._hide_timer_id = self.root.after(delay_ms, _try_hide)

    def show_window(self, focus_input: bool = False) -> None:
        self._cancel_auto_hide()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self._visible = True
        if focus_input:
            self.entry.focus_set()

    def hide_window(self) -> None:
        self._cancel_auto_hide()
        self.root.withdraw()
        self._visible = False

    def _show_brief(self, state: str, badge: str, status: str, delay_ms: int = 2800) -> None:
        self._update_ui_state(state, badge, None, status)
        self.show_window(focus_input=False)
        self._schedule_auto_hide(delay_ms)

    def _update_ui_state(
        self,
        state: str,
        badge: str,
        cmd_text: Optional[str],
        status_text: str,
    ) -> None:
        color = self.STATE_COLORS.get(state, "#38bdf8")
        self.root.configure(bg=color)
        self.dot_canvas.itemconfig(self.dot_id, fill=color)
        self.badge_lbl.configure(text=badge, fg=color)
        if cmd_text is not None:
            self.cmd_lbl.configure(text=cmd_text)
        self.status_lbl.configure(text=status_text)

        is_running = state in ("thinking", "acting", "confirm")
        self.stop_btn.configure(state="normal" if is_running else "disabled")
        self._update_tray_icon(state)

    def _update_tray_icon(self, state: str) -> None:
        if self._tray is None:
            return
        color = self.STATE_COLORS.get(state, "#22d3ee")
        try:
            self._tray.icon = _make_tray_image(color)
        except Exception:
            pass

    def _on_recording_start(self, duration: int) -> None:
        def _open_badge() -> None:
            if self._rec_badge is not None:
                self._rec_badge.close()
            self._rec_badge = RecordingBadge(
                duration_seconds=duration,
                on_stop_click=recorder.stop_screen_recording,
                parent=self.root,
            )
            self._rec_badge.show()
            self._update_tray_icon("error")  # Kayıttayken tepsi ikonu kırmızı

        self.root.after(0, _open_badge)

    def _on_recording_stop(self, out_path: Optional[Path]) -> None:
        def _close_badge() -> None:
            if self._rec_badge is not None:
                self._rec_badge.close()
                self._rec_badge = None
            idle_state = "paused" if self.pause_event.is_set() else "ready"
            self._update_tray_icon(idle_state)
            if out_path is not None:
                self._show_brief(
                    "done",
                    "Kayıt Bitti",
                    f"Video kaydedildi: {out_path.name} (Masaüstü → HeyKanka Kayıtlar)",
                    4000,
                )

        self.root.after(0, _close_badge)

    def _setup_tray(self) -> None:
        def toggle_window(icon, item):
            self.root.after(0, lambda: self.hide_window() if self._visible else self.show_window(focus_input=True))

        def open_recordings_folder(icon, item):
            try:
                config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
                os.startfile(str(config.RECORDINGS_DIR))  # type: ignore[attr-defined]
            except Exception as exc:
                print(f"[Klasör Hatası] {exc}")

        def toggle_pause(icon, item):
            if self.pause_event.is_set():
                self.pause_event.clear()
                self.root.after(0, lambda: self._show_brief("ready", "Dinliyor", "Mikrofon dinleme devam ediyor."))
            else:
                self.pause_event.set()
                self.root.after(0, lambda: self._show_brief("paused", "Duraklatıldı", "Mikrofon dinleme duraklatıldı."))

        def toggle_autostart(icon, item):
            new_state = not _is_autostart_enabled()
            ok = _set_autostart(new_state)
            msg = (
                "Windows açılışında otomatik başlatma açıldı."
                if (ok and new_state)
                else "Windows açılışında otomatik başlatma kapatıldı."
                if ok
                else "Otomatik başlatma ayarı değiştirilemedi."
            )
            self.root.after(0, lambda: self._show_brief("ready" if ok else "error", "Ayar", msg))

        def quit_app(icon, item):
            self.root.after(0, self.shutdown)

        menu = pystray.Menu(
            pystray.MenuItem("Pencereyi Göster / Gizle", toggle_window, default=True),
            pystray.MenuItem("Kayıt Klasörünü Aç", open_recordings_folder),
            pystray.MenuItem(
                "Dinlemeyi Duraklat",
                toggle_pause,
                checked=lambda _item: self.pause_event.is_set(),
            ),
            pystray.MenuItem(
                "Windows Açılışında Başlat",
                toggle_autostart,
                checked=lambda _item: _is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Çıkış", quit_app),
        )

        self._tray = pystray.Icon(
            "HeyKanka",
            _make_tray_image("#94a3b8"),
            "Hey Kanka (Arka Planda Dinliyor)",
            menu,
        )
        self._tray.run_detached()

    def _gui_confirm(self, desc: str) -> bool:
        """Riskli işlemler için Tkinter ana thread'inde onay kutusu gösterir."""
        result_holder = {"approved": False}
        done = threading.Event()

        def _ask() -> None:
            self.show_window(focus_input=False)
            result_holder["approved"] = messagebox.askyesno(
                "Hey Kanka - Onay Gerekli",
                f"Şu riskli işlemi yapmak üzereyim:\n\n{desc}\n\nOnaylıyor musun?",
                parent=self.root,
            )
            done.set()

        self.root.after(0, _ask)
        done.wait()
        return result_holder["approved"]

    def _cancel_current_task(self) -> None:
        self.task_cancel_event.set()
        self._update_ui_state("done", "Durduruluyor", None, "İşlem iptal ediliyor...")

    def _on_text_submit(self, _event: Optional[tk.Event] = None) -> None:
        cmd = self.entry.get().strip()
        if not cmd:
            return
        self.entry.delete(0, "end")
        threading.Thread(target=self._run_command, args=(cmd,), daemon=True).start()

    def _run_command(self, cmd: str) -> None:
        if not self.task_busy_lock.acquire(blocking=False):
            self.root.after(
                0,
                lambda: self._update_ui_state("thinking", "Meşgul", None, "Önceki komut hâlâ sürüyor..."),
            )
            return

        try:
            self.task_cancel_event.clear()
            if self._cleared_for_wake:
                self._cleared_for_wake = False
            else:
                self.root.after(0, self._clear_log)
                print(f"[Komut] {cmd}")

            self.root.after(0, lambda: self.show_window(focus_input=False))
            self.root.after(
                0,
                lambda: self._update_ui_state("thinking", "Çalışıyor", f"“{cmd}”", "Ollama kontrol ediliyor..."),
            )

            ok, status_msg = agent.check_ollama()
            if not ok:
                print(f"[Hata] {status_msg}")
                play_beep("error")
                self.root.after(
                    0,
                    lambda: self._update_ui_state("error", "Ollama Hazır Değil", f"“{cmd}”", status_msg),
                )
                self.root.after(0, lambda: self._schedule_auto_hide(6000))
                return

            def on_status(state: str, msg: str) -> None:
                badge_map = {
                    "thinking": "Düşünüyor",
                    "acting": "Uyguluyor",
                    "confirm": "Onay Bekliyor",
                    "done": "Tamamlandı",
                    "error": "Hata",
                }
                badge = badge_map.get(state, "Çalışıyor")
                self.root.after(0, lambda: self._update_ui_state(state, badge, None, msg))

            reply = agent.run_task(
                cmd,
                confirm_fn=self._gui_confirm,
                on_status=on_status,
                cancel_event=self.task_cancel_event,
            )
            play_beep("done")
            if self._listener is not None:
                self._listener.mark_task_completed()
            self.root.after(0, lambda: self._update_ui_state("done", "Tamamlandı", None, reply))
            self.root.after(0, lambda: self._schedule_auto_hide(5500))
        except Exception as exc:
            print(f"[Hata] {exc}")
            play_beep("error")
            self.root.after(
                0,
                lambda: self._update_ui_state("error", "Hata", None, str(exc)),
            )
            self.root.after(0, lambda: self._schedule_auto_hide(5000))
        finally:
            self.task_busy_lock.release()
            idle_state = "paused" if self.pause_event.is_set() else "ready"
            self.root.after(0, lambda: self._update_tray_icon(idle_state))

    def _start_voice_thread(self) -> None:
        def _worker() -> None:
            try:
                listener = VoiceListener()
                self._listener = listener
            except Exception as exc:
                print(f"[Ses Başlatma Hatası] {exc}")
                self.root.after(
                    0,
                    lambda: self._show_brief("error", "Ses Hatası", f"Mikrofon/Whisper başlatılamadı: {exc}", 6000),
                )
                return

            self.root.after(
                0,
                lambda: self._show_brief(
                    "ready",
                    "Hazır",
                    "Arka planda aktif! 'Hey kanka' dediğinde otomatik açılacağım.",
                    3000,
                ),
            )

            def on_wake() -> None:
                self._cleared_for_wake = True
                self.root.after(0, self._clear_log)
                self.root.after(0, lambda: self.show_window(focus_input=False))
                self.root.after(
                    0,
                    lambda: self._update_ui_state(
                        "listening",
                        "Dinliyorum",
                        "Evet kanka, dinliyorum...",
                        "Komutunu söyle...",
                    ),
                )

            def on_timeout() -> None:
                self._cleared_for_wake = False
                self.root.after(
                    0,
                    lambda: self._update_ui_state(
                        "ready",
                        "Hazır",
                        "Komut duyulmadı.",
                        "Tekrar arka plana geçiyorum...",
                    ),
                )
                self.root.after(0, lambda: self._schedule_auto_hide(1800))

            while not self.stop_event.is_set():
                try:
                    cmd = listener.wait_for_command(
                        stop_event=self.stop_event,
                        pause_event=self.pause_event,
                        on_wake=on_wake,
                        on_timeout=on_timeout,
                    )
                    if not cmd or self.stop_event.is_set():
                        continue
                    self._run_command(cmd)
                except Exception as exc:
                    print(f"[Dinleyici Hatası] {exc}")
                    time.sleep(1.0)

        threading.Thread(target=_worker, daemon=True, name="HeyKankaVoiceWorker").start()

    def shutdown(self) -> None:
        self.stop_event.set()
        self.task_cancel_event.set()
        sys.stdout = self._orig_stdout
        sys.stderr = self._orig_stderr
        if self._rec_badge is not None:
            self._rec_badge.close()
            self._rec_badge = None
        tools.stop_active_recording_if_any()
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            self.shutdown()


def main() -> int:
    if not _acquire_single_instance():
        print("[Hey Kanka] Zaten arka planda çalışıyor.")
        return 0
    app = HeyKankaApp()
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
