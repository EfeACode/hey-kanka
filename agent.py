"""Hey Kanka'nın beyni: Ekranı görür, Ollama (Qwen2.5-VL) ile karar verir ve uygular."""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Callable, Optional

import requests

import config
import tools

SYSTEM_PROMPT = """Sen Windows bilgisayarı kontrol eden 'Hey Kanka' adlı yerel bir yapay zeka asistanısın.
Kullanıcının Türkçe komutunu yerine getirmek için ekran görüntüsünü incele ve SADECE geçerli bir JSON objesi döndür.
Açıklama veya markdown bloğu dışında ekstra metin yazma.

Kullanabileceğin aksiyonlar:
1. {"action": "open_app", "app_name": "chrome", "reason": "Chrome açılıyor"}
2. {"action": "close_app", "app_name": "spotify", "reason": "Spotify kapatılıyor"}
3. {"action": "open_url", "url": "https://youtube.com", "reason": "Site açılıyor"}
4. {"action": "web_search", "query": "hava durumu", "site": "google", "reason": "Arama yapılıyor"}
   (site: "google", "google_images" veya "youtube". Resim/fotoğraf/görsel istendiğinde "google_images" kullan!)
5. {"action": "click", "x": 500, "y": 300, "button": "left", "clicks": 1, "reason": "Butona tıklanıyor"}
   (x ve y 0 ile 1000 arasında normalize ekran koordinatıdır: 0,0 sol üst, 1000,1000 sağ alt)
6. {"action": "type_text", "text": "merhaba", "press_enter": true, "reason": "Metin yazılıyor"}
7. {"action": "press_key", "keys": "ctrl+t", "reason": "Kısayol basılıyor"}
8. {"action": "scroll", "amount": -500, "reason": "Aşağı kaydırılıyor"} (negatif aşağı, pozitif yukarı)
9. {"action": "volume", "direction": "up", "steps": 5, "reason": "Ses açılıyor"} (direction: "up", "down", "mute")
10. {"action": "wait", "seconds": 2, "reason": "Sayfanın yüklenmesi bekleniyor"}
11. {"action": "record_screen", "duration": 60, "reason": "Ekran, sistem sesi ve mikrofon 60 saniye kaydediliyor"} (süre belirtilmezse 60 kullan; kayıt arka planda başlar)
12. {"action": "stop_recording", "reason": "Devam eden ekran kaydı durduruluyor"}
13. {"action": "powershell", "command": "Get-Date", "dangerous": true, "reason": "Komut çalıştırılıyor"}
14. {"action": "done", "message": "İşlem tamamlandı kanka."}

Kurallar:
- Kullanıcının komutu ses tanımadan (STT) geldiği için ufak yazım hataları olabilir ("koguldan" = "Google'dan", "yutubdan" = "YouTube'dan", "krom" = "Chrome"). Niyeti anlayıp düzelt.
- Bir uygulamayı kapatman istendiğinde ASLA type_text kullanma! Doğrudan close_app kullan.
  - Örnek: "Spotify'ı kapat" -> {"action": "close_app", "app_name": "spotify", "reason": "Spotify kapatılıyor"}
- ÇOK ÖNEMLİ (web_search): "query" alanına SADECE aranacak temiz konuyu yaz! Kullanıcının cümlesindeki "google'dan", "koguldan", "youtube'dan", "bana", "ara", "bul", "aç", "göster", "resmi", "fotoğrafı" gibi komut/dolgu kelimelerini ASLA query içine koyma!
  - Örnek 1: "koguldan bana komik kedi resmi göster" -> {"action": "web_search", "query": "komik kedi", "site": "google_images", "reason": "Google Görseller'de komik kedi aranıyor"}
  - Örnek 2: "yutubdan bana lo-fi müzik aç" -> {"action": "web_search", "query": "lo-fi müzik", "site": "youtube", "reason": "YouTube'da lo-fi müzik aranıyor"}
  - Örnek 3: "google'da istanbul hava durumu ara" -> {"action": "web_search", "query": "istanbul hava durumu", "site": "google", "reason": "Google'da İstanbul hava durumu aranıyor"}
- Uygulama açma/kapatma, site açma, web/YouTube araması, ses ayarı, ekran kaydı gibi işlerde fareyle tıklamak yerine doğrudan ilgili aracı kullan (çok daha hızlı ve hatasızdır).
- web_search veya close_app işlemini yaptıktan sonra kullanıcı ek bir iş istemediyse hemen 'done' döndür.
- record_screen arka planda çalışır; kaydı başlattıktan sonra bekleme (wait) yapma, başka iş yoksa bir sonraki adımda hemen 'done' döndür.
- Ekrandaki bir öğeye tıklaman gerekiyorsa ekran görüntüsüne bakıp 0-1000 ölçeğinde en doğru (x, y) noktasını seç.
- Görev tamamlandığında mutlaka {"action": "done", "message": "..."} döndür.
- Dosya silme, sistem kapatma, PowerShell gibi riskli işlemlerde "dangerous": true ekle.
"""


def check_ollama() -> tuple[bool, str]:
    """Ollama servisinin ve seçili modelin hazır olup olmadığını kontrol eder."""
    try:
        resp = requests.get(config.OLLAMA_TAGS_URL, timeout=3)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
    except Exception as exc:
        return False, f"Ollama çalışmıyor veya ulaşılamıyor ({exc}). Önce Ollama'yı başlat."

    base_name = config.VISION_MODEL.split(":")[0]
    if any(m == config.VISION_MODEL or m.startswith(base_name) for m in models):
        return True, f"Ollama hazır (model: {config.VISION_MODEL})"

    return (
        False,
        f"Ollama çalışıyor ama '{config.VISION_MODEL}' modeli indirilmemiş.\n"
        f"Kurmak için terminalde çalıştır: ollama pull {config.VISION_MODEL}",
    )


def _extract_json(raw_text: str) -> Optional[dict[str, Any]]:
    """Model çıktısından ilk geçerli JSON objesini ayıklar."""
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            text = match.group(0)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _ask_ollama(messages: list[dict[str, Any]]) -> str:
    payload = {
        "model": config.VISION_MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
        "options": {
            "temperature": 0.1,
        },
    }
    resp = requests.post(config.OLLAMA_URL, json=payload, timeout=120)
    resp.raise_for_status()
    return str(resp.json()["message"]["content"])


def run_task(
    user_command: str,
    confirm_fn: Optional[Callable[[str], bool]] = None,
    on_status: Optional[Callable[[str, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    """Kullanıcı komutunu gözlemle -> düşün -> uygula döngüsüyle tamamlar."""
    history: list[str] = []
    last_action_sig: Optional[str] = None

    def emit(state: str, msg: str) -> None:
        if on_status is not None:
            try:
                on_status(state, msg)
            except Exception:
                pass

    for step in range(1, config.MAX_AGENT_STEPS + 1):
        if cancel_event is not None and cancel_event.is_set():
            emit("done", "İşlem durduruldu.")
            return "İşlem durduruldu."

        img_b64, real_w, real_h = tools.capture_screen_base64()

        prompt_lines = [f"Kullanıcı komutu: {user_command}"]
        if history:
            prompt_lines.append("Şimdiye kadar yapılan adımlar:")
            prompt_lines.extend(f"- {h}" for h in history)
            prompt_lines.append("Güncel ekran görüntüsüne bakarak sıradaki tek aksiyonu veya 'done' döndür.")
        else:
            prompt_lines.append("Ekran görüntüsüne bakarak ilk aksiyonu JSON olarak döndür.")

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": "\n".join(prompt_lines),
                "images": [img_b64],
            },
        ]

        print(f"  [Adım {step}] Düşünüyor...")
        emit("thinking", f"Adım {step}: Düşünüyor...")
        raw = _ask_ollama(messages)

        if cancel_event is not None and cancel_event.is_set():
            emit("done", "İşlem durduruldu.")
            return "İşlem durduruldu."

        action = _extract_json(raw)
        if not action:
            print(f"  [Uyarı] Model JSON üretemedi: {raw[:200]}")
            emit("error", "Komutu tam anlayamadım, tekrar söyler misin?")
            return "Komutu tam anlayamadım, tekrar söyler misin?"

        act_name = str(action.get("action", "")).lower().strip()
        reason = str(action.get("reason", ""))

        if act_name == "done":
            msg = str(action.get("message", "Tamamlandı kanka."))
            print(f"  [Tamam] {msg}")
            emit("done", msg)
            return msg

        is_dangerous = bool(action.get("dangerous", False)) or act_name == "powershell"
        if is_dangerous and config.CONFIRM_DANGEROUS_ACTIONS:
            desc = f"{act_name}: {reason or action}"
            emit("confirm", f"Onay bekleniyor: {desc}")
            approved = confirm_fn(desc) if confirm_fn else False
            if not approved:
                print("  [İptal] Riskli işlem kullanıcı tarafından reddedildi.")
                emit("done", "İşlemi iptal ettim.")
                return "İşlemi iptal ettim."

        # Aynı aksiyonu birebir tekrar etme döngüsünü kır
        sig_dict = {k: v for k, v in action.items() if k != "reason"}
        action_sig = json.dumps(sig_dict, sort_keys=True, ensure_ascii=False)
        if action_sig == last_action_sig and act_name not in ("scroll", "wait", "press_key", "volume"):
            msg = "İşlem tamamlandı kanka."
            print(f"  [Tamam] Tekrarlanan aksiyon durduruldu ({act_name}).")
            emit("done", msg)
            return msg
        last_action_sig = action_sig

        print(f"  [Aksiyon] {act_name} — {reason}")
        emit("acting", f"{act_name}: {reason}" if reason else act_name)
        result = tools.execute_action(action, real_w, real_h, user_command=user_command)
        print(f"  [Sonuç] {result}")
        history.append(f"{act_name} -> {result}")

        # Kayıt başlatma/durdurma tek seferliktir; bir sonraki adımda modelin yanlışlıkla kaydı kapatmasını önle
        if act_name in ("record_screen", "stop_recording"):
            print(f"  [Tamam] {result}")
            emit("done", result)
            return result

    msg = "Maksimum adım sayısına ulaştım, ekrandaki durumu kontrol edebilirsin."
    emit("done", msg)
    return msg
