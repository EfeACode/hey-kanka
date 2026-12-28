"""Mikrofon dinleme, sessizlik algılama (VAD) ve Faster-Whisper ile Türkçe ses tanıma."""

from __future__ import annotations

import queue
import re
import threading
import time
import unicodedata
import winsound
from typing import Callable, Optional

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel

import config


def normalize_tr(text: str) -> str:
    """Türkçe metni küçük harfe çevirip noktalama işaretlerini temizler."""
    text = text.replace("İ", "i").replace("I", "ı").lower()
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[^\w\sçğıöşü]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_wake_command(text: str, allow_short_wake: bool = False) -> tuple[bool, str]:
    """
    Metinde uyandırma kelimesi var mı kontrol eder.
    - Önce tam uyandırma kelimeleri ('hey kanka' vb.) aranır.
    - allow_short_wake=True ise (son görevden sonraki 1 dk içinde) tam kelime olarak
      'hey' / 'ey' de kabul edilir ('şey', 'heyecan' gibi kelimelerin içi eşleşmez).
    Dönüş: (uyandi_mi, uyandirma_kelimesinden_sonraki_komut)
    """
    norm = normalize_tr(text)
    for wake in config.WAKE_WORDS:
        idx = norm.find(wake)
        if idx != -1:
            after = norm[idx + len(wake):].strip()
            return True, after

    if allow_short_wake and config.SHORT_WAKE_WORDS:
        escaped = "|".join(re.escape(w) for w in config.SHORT_WAKE_WORDS)
        match = re.search(rf"(?:^|\s)(?:{escaped})(?:\s+|$)", norm)
        if match:
            after = norm[match.end():].strip()
            return True, after

    return False, ""


def play_beep(kind: str = "wake") -> None:
    """Kısa sistem sesi çalar (internetsiz, sıfır gecikme)."""
    try:
        if kind == "wake":
            winsound.Beep(880, 120)
            winsound.Beep(1175, 140)
        elif kind == "done":
            winsound.Beep(1046, 120)
        elif kind == "error":
            winsound.Beep(330, 250)
    except Exception:
        pass


def fix_stt_typos(text: str) -> str:
    """Whisper'ın Türkçe-İngilizce karışık kelimelerde sık yaptığı fonetik hataları düzeltir."""
    replacements = [
        (r"\b(?:kogul|gug[ıi]l|gogle|goğul)(?:'?(dan|da|a|ı|u))?\b", lambda m: f"Google'{m.group(1)}" if m.group(1) else "Google"),
        (r"\b(?:yutub|yutüp|yutup)(?:'?(dan|da|tan|ta|a|u))?\b", lambda m: f"YouTube'{m.group(1)}" if m.group(1) else "YouTube"),
        (r"\b(?:krom|kırom)(?:'?(u|a|da|dan))?\b", lambda m: f"Chrome'{m.group(1)}" if m.group(1) else "Chrome"),
    ]
    for pat, repl in replacements:
        text = re.sub(pat, repl, text, flags=re.IGNORECASE)
    return text


class VoiceListener:
    """Boştayken düşük CPU ile mikrofonu dinler, konuşma duyunca Whisper ile çevirir."""

    def __init__(self) -> None:
        print(f"[Ses] Faster-Whisper ({config.WHISPER_MODEL}) yükleniyor...")
        self.model = WhisperModel(
            config.WHISPER_MODEL,
            device=config.WHISPER_DEVICE,
            compute_type=config.WHISPER_COMPUTE_TYPE,
        )
        self._followup_until: float = 0.0
        print("[Ses] Hazır! 'Hey kanka' diyerek seslenebilirsin.")

    def mark_task_completed(self) -> None:
        """Görev bitince FOLLOWUP_WAKE_WINDOW_SEC boyunca sadece 'hey' ile uyanmayı açar."""
        self._followup_until = time.monotonic() + config.FOLLOWUP_WAKE_WINDOW_SEC

    def is_followup_active(self) -> bool:
        return time.monotonic() <= self._followup_until

    def record_utterance(
        self,
        timeout_sec: Optional[float] = None,
        stop_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
    ) -> Optional[np.ndarray]:
        """
        Konuşma başlayana kadar bekler, konuşma bitince ses dizisini döndürür.
        Boştayken sadece basit RMS enerji kontrolü yaptığı için CPU neredeyse kullanmaz.
        """
        audio_q: queue.Queue[np.ndarray] = queue.Queue()
        block_size = int(config.SAMPLE_RATE * config.BLOCK_DURATION_MS / 1000)

        def callback(indata, frames, time_info, status):
            audio_q.put(indata[:, 0].copy())

        frames_buf: list[np.ndarray] = []
        speaking = False
        silence_start: Optional[float] = None
        speech_start: Optional[float] = None
        wait_start = time.monotonic()

        with sd.InputStream(
            samplerate=config.SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=block_size,
            callback=callback,
        ):
            while True:
                if stop_event is not None and stop_event.is_set():
                    return None
                if pause_event is not None and pause_event.is_set():
                    if speaking:
                        frames_buf.clear()
                        speaking = False
                        silence_start = None
                    time.sleep(0.15)
                    while not audio_q.empty():
                        try:
                            audio_q.get_nowait()
                        except queue.Empty:
                            break
                    continue

                if timeout_sec is not None and not speaking:
                    if time.monotonic() - wait_start > timeout_sec:
                        return None

                try:
                    chunk = audio_q.get(timeout=0.2)
                except queue.Empty:
                    continue

                rms = float(np.sqrt(np.mean(chunk ** 2)))
                now = time.monotonic()

                if rms >= config.SILENCE_THRESHOLD:
                    if not speaking:
                        speaking = True
                        speech_start = now
                    silence_start = None
                    frames_buf.append(chunk)
                elif speaking:
                    frames_buf.append(chunk)
                    if silence_start is None:
                        silence_start = now
                    elif now - silence_start >= config.SILENCE_DURATION_SEC:
                        break

                if speaking and speech_start and (now - speech_start) >= config.MAX_RECORD_SEC:
                    break

        if not frames_buf:
            return None

        audio = np.concatenate(frames_buf)
        duration = len(audio) / config.SAMPLE_RATE
        if duration < config.MIN_SPEECH_SEC:
            return None
        return audio

    def transcribe(self, audio: np.ndarray) -> str:
        """Ses kaydını Türkçe metne çevirir ve sık görülen STT hatalarını düzeltir."""
        segments, _ = self.model.transcribe(
            audio,
            language="tr",
            beam_size=3,
            vad_filter=True,
            initial_prompt=(
                "Hey kanka, Google'dan, Google'da, YouTube'dan, YouTube'da, Chrome, "
                "Spotify, Discord, WhatsApp, Instagram, ekranı kaydet, kaydı durdur."
            ),
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        return fix_stt_typos(text)

    def wait_for_command(
        self,
        stop_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        on_wake: Optional[Callable[[], None]] = None,
        on_timeout: Optional[Callable[[], None]] = None,
    ) -> Optional[str]:
        """
        'Hey kanka' uyandırma kelimesini bekler.
        - Tek cümlede komut geldiyse ('Hey kanka Chrome aç') direkt döndürür.
        - Sadece 'Hey kanka' dendiyse bip çalar, on_wake() tetikler ve ardından gelen komutu dinler.
        """
        audio = self.record_utterance(stop_event=stop_event, pause_event=pause_event)
        if audio is None:
            return None

        text = self.transcribe(audio)
        if not text:
            return None

        allow_short = self.is_followup_active()
        woke, command = extract_wake_command(text, allow_short_wake=allow_short)
        if not woke:
            return None

        play_beep("wake")
        if on_wake is not None:
            try:
                on_wake()
            except Exception:
                pass

        if command:
            print(f"\n[Algılandı] {command}")
            return command

        print("\n[Hey Kanka] Dinliyorum, komutunu söyle...")
        follow_audio = self.record_utterance(
            timeout_sec=7.0, stop_event=stop_event, pause_event=pause_event
        )
        if follow_audio is None:
            print("[Hey Kanka] Komut duyulmadı, bekleme moduna dönülüyor.")
            if on_timeout is not None:
                try:
                    on_timeout()
                except Exception:
                    pass
            return None

        follow_text = self.transcribe(follow_audio)
        if not follow_text:
            if on_timeout is not None:
                try:
                    on_timeout()
                except Exception:
                    pass
            return None

        print(f"[Algılandı] {follow_text}")
        return follow_text
