"""Windows kontrol araçları (fare, klavye, ekran görüntüsü, uygulama açma, ses)."""

from __future__ import annotations

import base64
import io
import os
import re
import subprocess
import time
import urllib.parse
import webbrowser
from typing import Any

import mss
import pyautogui
import pyperclip
from PIL import Image

import config
import recorder

# Acil durdurma: Fareyi ekranın sol-üst köşesine (0, 0) hızlıca çekersen ajan anında durur.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.25

# Sık kullanılan Windows uygulamaları
COMMON_APPS: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "not defteri": "notepad",
    "notepad": "notepad",
    "hesap makinesi": "calc",
    "calculator": "calc",
    "dosya gezgini": "explorer",
    "explorer": "explorer",
    "spotify": "spotify",
    "discord": "discord",
    "vscode": "code",
    "vs code": "code",
    "cmd": "cmd",
    "terminal": "wt",
    "paint": "mspaint",
    "ayarlar": "ms-settings:",
    "whatsapp": "whatsapp:",
    "steam": "steam",
    "firefox": "firefox",
    "opera": "opera",
}

COMMON_PROCESSES: dict[str, list[str]] = {
    "spotify": ["Spotify.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "discord": ["Discord.exe"],
    "not defteri": ["notepad.exe"],
    "notepad": ["notepad.exe"],
    "hesap makinesi": ["CalculatorApp.exe", "Calculator.exe"],
    "calculator": ["CalculatorApp.exe", "Calculator.exe"],
    "vscode": ["Code.exe"],
    "vs code": ["Code.exe"],
    "paint": ["mspaint.exe"],
    "steam": ["steam.exe"],
    "whatsapp": ["WhatsApp.exe"],
    "telegram": ["Telegram.exe"],
    "vlc": ["vlc.exe"],
    "firefox": ["firefox.exe"],
    "opera": ["opera.exe"],
    "cmd": ["cmd.exe"],
    "terminal": ["WindowsTerminal.exe", "cmd.exe"],
}


def capture_screen_base64() -> tuple[str, int, int]:
    """
    Ana ekranın görüntüsünü alır, modele uygun boyuta küçültüp base64 JPEG döndürür.
    Dönüş: (base64_str, gercek_genislik, gercek_yukseklik)
    """
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    real_w, real_h = img.size
    if real_w > config.SCREEN_MAX_WIDTH:
        ratio = config.SCREEN_MAX_WIDTH / real_w
        img = img.resize((config.SCREEN_MAX_WIDTH, int(real_h * ratio)), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return b64, real_w, real_h


def _norm_to_pixel(x: float, y: float, real_w: int, real_h: int) -> tuple[int, int]:
    """0-1000 arası normalize koordinatı gerçek ekran pikseline çevirir."""
    px = max(1, min(real_w - 2, int((x / 1000.0) * real_w)))
    py = max(1, min(real_h - 2, int((y / 1000.0) * real_h)))
    return px, py


def _normalize_app_name(app_name: str) -> str:
    """Türkçe ekleri ('spotify'ı', 'chrome'u', 'discord'u') temizler."""
    name = app_name.strip().lower()
    name = re.sub(r"['’](?:y?[ıiuü]|n[ıiuü]|d[ae]n?|t[ae]n?)$", "", name).strip()
    name = re.sub(r"\s+(?:uygulamasını|programını|penceresini|kapat|aç)$", "", name).strip()
    return name


def open_app(app_name: str) -> str:
    key = _normalize_app_name(app_name)
    target = COMMON_APPS.get(key, key or app_name.strip())
    try:
        os.startfile(target)  # type: ignore[attr-defined]
        time.sleep(1.0)
        return f"'{app_name}' açıldı."
    except Exception:
        # Windows Başlat menüsü üzerinden arama ile açmayı dene
        subprocess.Popen(["cmd", "/c", "start", "", target], shell=False)
        time.sleep(1.0)
        return f"'{app_name}' başlatıldı."


def close_app(app_name: str) -> str:
    """Belirtilen Windows uygulamasını temizce kapatır (tepsiye küçülen Spotify/Discord dahil)."""
    key = _normalize_app_name(app_name)
    if not key:
        return "Kapatılacak uygulama adı belirtilmedi."

    candidates = list(COMMON_PROCESSES.get(key, []))
    if not candidates:
        base = key.replace(" ", "")
        if not base.endswith(".exe"):
            base += ".exe"
        candidates = [base]

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    closed_any = False
    for proc in candidates:
        res = subprocess.run(
            ["taskkill", "/IM", proc, "/F", "/T"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=creation_flags,
        )
        if res.returncode == 0:
            closed_any = True

    if closed_any:
        return f"{app_name} kapatıldı."
    return f"{app_name} zaten açık değil veya süreç bulunamadı ({', '.join(candidates)})."


_IMAGE_INTENT_RE = re.compile(
    r"\b(?:resim(?:ler[iı]?|i|ini)?|resmi(?:ni|de)?|foto(?:ğraf\w*)?|görsel\w*)\b",
    re.IGNORECASE,
)
_NON_IMAGE_RESMI_RE = re.compile(
    r"\bresmi\s+(?:tatil\w*|gazete\w*|site\w*|web|kurum\w*|daire\w*|işlem\w*|belge\w*|evrak\w*)\b",
    re.IGNORECASE,
)


def _wants_images(text: str) -> bool:
    if not text or _NON_IMAGE_RESMI_RE.search(text):
        return False
    return bool(_IMAGE_INTENT_RE.search(text))


def open_url(url: str, user_command: str = "") -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    # Model web_search yerine doğrudan google.com/search URL'si ürettiyse temizleyip doğru sekmeye yönlendir
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.lower()
    if "google." in host and parsed.path.startswith("/search"):
        params = urllib.parse.parse_qs(parsed.query)
        raw_q = params.get("q", [""])[0]
        if raw_q:
            is_img = (
                params.get("udm", [""])[0] == "2"
                or params.get("tbm", [""])[0] == "isch"
                or _wants_images(user_command)
            )
            return web_search(raw_q, "google_images" if is_img else "google", user_command=user_command)

    webbrowser.open(url)
    time.sleep(1.0)
    return f"Tarayıcıda açıldı: {url}"


def _prepare_search(query: str, site: str, user_command: str = "") -> tuple[str, str]:
    """Arama sorgusundaki komut/dolgu kelimelerini temizler ve resim isteğinde Google Görseller'e yönlendirir."""
    site_norm = site.lower().strip()
    q = query.strip()

    leading_patterns = [
        r"^(?:google|gug[ıi]l|kogul|gogle|goğul|youtube|yutub|yutüp)(?:(?:'|\s+)?(?:dan|den|da|de|tan|ten|ta|te))?\s+",
        r"^(?:bana|lütfen|bi|bir|hemen|şimdi)\s+",
    ]
    changed = True
    while changed:
        changed = False
        for pat in leading_patterns:
            new_q = re.sub(pat, "", q, flags=re.IGNORECASE).strip()
            if new_q != q and new_q:
                q = new_q
                changed = True

    trailing_cmd = r"\s+(?:ara|arat|bul|göster|getir|aç|çıkar|bakar\s*mısın|bulur\s*musun|açar\s*mısın|gösterir\s*misin|istiyorum|istedim)$"
    q = re.sub(trailing_cmd, "", q, flags=re.IGNORECASE).strip()

    img_suffix = r"\s+(?:resmi(?:ni|de)?|resimleri(?:ni)?|resim|fotoğrafı(?:nı)?|fotoğrafları|foto|görseli(?:ni)?|görselleri)$"
    if site_norm == "google" and (
        re.search(img_suffix, q, flags=re.IGNORECASE) or _wants_images(user_command)
    ):
        site_norm = "google_images"

    if site_norm in ("google_images", "images", "görseller"):
        site_norm = "google_images"
        cleaned_img = re.sub(img_suffix, "", q, flags=re.IGNORECASE).strip()
        if cleaned_img:
            q = cleaned_img

    return (q or query.strip()), site_norm


def web_search(query: str, site: str = "google", user_command: str = "") -> str:
    clean_q, site_norm = _prepare_search(query, site, user_command=user_command)
    encoded = urllib.parse.quote_plus(clean_q)
    if site_norm == "youtube":
        url = f"https://www.youtube.com/results?search_query={encoded}"
    elif site_norm == "google_images":
        # udm=2 Google'ın güncel Görseller sekmesi parametresidir
        url = f"https://www.google.com/search?q={encoded}&udm=2"
    else:
        url = f"https://www.google.com/search?q={encoded}"
    webbrowser.open(url)
    time.sleep(1.0)
    return f"{site_norm} üzerinde arandı: {clean_q}"


def click_at(x: float, y: float, real_w: int, real_h: int, button: str = "left", clicks: int = 1) -> str:
    px, py = _norm_to_pixel(x, y, real_w, real_h)
    pyautogui.click(px, py, clicks=clicks, button=button)
    return f"({px}, {py}) konumuna {clicks}x {button} tıklandı."


def type_text(text: str, press_enter: bool = False) -> str:
    """Türkçe karakterler sorunsuz yazılsın diye pano (clipboard) üzerinden yapıştırır."""
    pyperclip.copy(text)
    time.sleep(0.05)
    pyautogui.hotkey("ctrl", "v")
    if press_enter:
        time.sleep(0.05)
        pyautogui.press("enter")
    return f"Yazıldı: '{text}'"


def press_key(keys: str) -> str:
    """Tek tuş ('enter', 'esc') veya kısayol ('ctrl+c', 'alt+tab', 'win+d') basar."""
    parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    if len(parts) == 1:
        pyautogui.press(parts[0])
    elif len(parts) > 1:
        pyautogui.hotkey(*parts)
    return f"Tuş basıldı: {keys}"


def scroll(amount: int) -> str:
    pyautogui.scroll(int(amount))
    direction = "yukarı" if amount > 0 else "aşağı"
    return f"Ekran {direction} kaydırıldı ({amount})."


def set_volume(action: str, steps: int = 5) -> str:
    act = action.lower().strip()
    if act == "mute":
        pyautogui.press("volumemute")
        return "Ses kapatıldı/açıldı (mute)."
    key = "volumeup" if act == "up" else "volumedown"
    for _ in range(max(1, min(25, int(steps)))):
        pyautogui.press(key)
    return f"Ses {'artırıldı' if act == 'up' else 'kısıldı'}."


def run_powershell(command: str) -> str:
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        timeout=20,
    )
    out = (result.stdout or result.stderr).strip()
    return f"PowerShell çalıştı (kod {result.returncode}): {out[:300]}"


def start_screen_recording(duration: int = config.RECORDING_DEFAULT_SECONDS) -> str:
    return recorder.start_screen_recording(duration)


def stop_screen_recording() -> str:
    return recorder.stop_screen_recording()


def stop_active_recording_if_any() -> None:
    recorder.stop_active_recording_if_any()


def execute_action(
    action: dict[str, Any], real_w: int, real_h: int, user_command: str = ""
) -> str:
    """Modelin ürettiği JSON aksiyonunu uygular."""
    name = str(action.get("action", "")).lower().strip()

    if name == "open_app":
        return open_app(str(action.get("app_name", "")))
    if name == "close_app":
        return close_app(str(action.get("app_name", "")))
    if name == "open_url":
        return open_url(str(action.get("url", "")), user_command=user_command)
    if name == "web_search":
        return web_search(
            str(action.get("query", "")),
            str(action.get("site", "google")),
            user_command=user_command,
        )
    if name == "click":
        return click_at(
            float(action.get("x", 500)),
            float(action.get("y", 500)),
            real_w,
            real_h,
            button=str(action.get("button", "left")),
            clicks=int(action.get("clicks", 1)),
        )
    if name == "type_text":
        return type_text(str(action.get("text", "")), bool(action.get("press_enter", False)))
    if name == "press_key":
        return press_key(str(action.get("keys", "enter")))
    if name == "scroll":
        return scroll(int(action.get("amount", -400)))
    if name == "volume":
        return set_volume(str(action.get("direction", "down")), int(action.get("steps", 5)))
    if name == "wait":
        sec = min(10.0, max(0.5, float(action.get("seconds", 1.0))))
        time.sleep(sec)
        return f"{sec} saniye beklendi."
    if name == "record_screen":
        raw_dur = action.get("duration", config.RECORDING_DEFAULT_SECONDS)
        try:
            dur = int(float(raw_dur))
        except (TypeError, ValueError):
            dur = config.RECORDING_DEFAULT_SECONDS
        return start_screen_recording(dur)
    if name == "stop_recording":
        return stop_screen_recording()
    if name == "powershell":
        return run_powershell(str(action.get("command", "")))

    return f"Bilinmeyen aksiyon: {name}"
