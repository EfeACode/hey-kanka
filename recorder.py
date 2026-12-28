"""Senkronize ekran + sistem sesi (WASAPI loopback) + mikrofon kaydedici.

Harici ffmpeg kurulumu gerektirmez (imageio-ffmpeg paketindeki yerleşik ffmpeg kullanılır).
Windows'ta Stereo Mix veya sanal kablo olmadan PyAudioWPatch ile sistem sesini doğrudan alır.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import tempfile
import threading
import time
import wave
import winsound
from pathlib import Path
from typing import Any, Callable, Optional

import mss
import numpy as np

import config
from recording_overlay import RecordingBadge


def _resample_to_stereo_float32(
    raw_bytes: bytes,
    src_channels: int,
    src_rate: int,
    dst_rate: int,
) -> np.ndarray:
    """Ham int16 PCM verisini hedef örnekleme hızında stereo float32 (-1..1) diziye çevirir."""
    samples = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if src_channels <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    usable = (len(samples) // src_channels) * src_channels
    if usable == 0:
        return np.zeros((0, 2), dtype=np.float32)

    arr = samples[:usable].reshape(-1, src_channels)
    if src_channels == 1:
        stereo = np.repeat(arr, 2, axis=1)
    else:
        stereo = arr[:, :2]

    if src_rate == dst_rate or len(stereo) == 0:
        return stereo

    dst_len = max(1, int(round(len(stereo) * (dst_rate / src_rate))))
    src_x = np.linspace(0.0, 1.0, num=len(stereo), endpoint=False)
    dst_x = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    left = np.interp(dst_x, src_x, stereo[:, 0]).astype(np.float32)
    right = np.interp(dst_x, src_x, stereo[:, 1]).astype(np.float32)
    return np.column_stack((left, right))


class _WallClockAudioTrack:
    """
    Ortak bir t0 zaman damgasına kilitli ses kanalı kaydedicisi.

    Windows WASAPI loopback sessiz anlarda veri göndermeyi duraklatır; bu sınıf
    duvar saati (monotonic) ile yazılan örnek sayısını karşılaştırıp 60 ms üzeri
    sessizlik boşluklarını tam sıfır (sessizlik) ile doldurarak görüntüyle %100
    senkron kalır.
    """

    GAP_TOLERANCE_SEC = 0.06

    def __init__(self, dst_rate: int) -> None:
        self.dst_rate = dst_rate
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._written_frames = 0
        self._t0: Optional[float] = None
        self._stream: Any = None
        self.src_channels = 2
        self.src_rate = dst_rate
        self.active = False

    def start(self, pa: Any, pyaudio_mod: Any, device_info: dict[str, Any], t0: float) -> bool:
        self._t0 = t0
        self.src_channels = max(1, int(device_info.get("maxInputChannels", 2)))
        self.src_rate = int(round(float(device_info.get("defaultSampleRate", self.dst_rate))))
        dev_idx = int(device_info["index"])

        def callback(in_data, frame_count, time_info, status):
            if in_data and self._t0 is not None:
                now_elapsed = time.monotonic() - self._t0
                stereo = _resample_to_stereo_float32(
                    in_data, self.src_channels, self.src_rate, self.dst_rate
                )
                self._append_aligned(stereo, now_elapsed)
            return (None, pyaudio_mod.paContinue)

        try:
            self._stream = pa.open(
                format=pyaudio_mod.paInt16,
                channels=self.src_channels,
                rate=self.src_rate,
                input=True,
                input_device_index=dev_idx,
                frames_per_buffer=1024,
                stream_callback=callback,
            )
            self._stream.start_stream()
            self.active = True
            return True
        except Exception as exc:
            print(f"  [Ses Uyarı] '{device_info.get('name', dev_idx)}' açılamadı: {exc}")
            self.active = False
            return False

    def _append_aligned(self, stereo: np.ndarray, now_elapsed: float) -> None:
        n = len(stereo)
        if n == 0:
            return
        with self._lock:
            expected_end = int(round(now_elapsed * self.dst_rate))
            expected_start = max(0, expected_end - n)
            gap = expected_start - self._written_frames
            tolerance_frames = int(self.GAP_TOLERANCE_SEC * self.dst_rate)

            if gap > tolerance_frames:
                self._chunks.append(np.zeros((gap, 2), dtype=np.float32))
                self._written_frames += gap

            self._chunks.append(stereo)
            self._written_frames += n

    def stop_and_collect(self, total_duration: float) -> np.ndarray:
        if self._stream is not None:
            try:
                if self._stream.is_active():
                    self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.active = False

        target_frames = max(1, int(round(total_duration * self.dst_rate)))
        with self._lock:
            if not self._chunks:
                return np.zeros((target_frames, 2), dtype=np.float32)
            full = np.concatenate(self._chunks, axis=0)

        if len(full) >= target_frames:
            return full[:target_frames]

        pad = np.zeros((target_frames - len(full), 2), dtype=np.float32)
        return np.concatenate((full, pad), axis=0)


def _find_wasapi_devices(
    pa: Any, pyaudio_mod: Any
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Varsayılan WASAPI loopback (sistem sesi) ve mikrofon cihazlarını bulur."""
    loopback_dev: Optional[dict[str, Any]] = None
    mic_dev: Optional[dict[str, Any]] = None

    try:
        wasapi_info = pa.get_host_api_info_by_type(pyaudio_mod.paWASAPI)
    except Exception:
        wasapi_info = None

    # Sistem sesi (WASAPI loopback)
    if config.RECORDING_SYSTEM_AUDIO and wasapi_info is not None:
        try:
            default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
            if not default_speakers.get("isLoopbackDevice", False):
                for lb in pa.get_loopback_device_info_generator():
                    if default_speakers["name"] in lb["name"]:
                        loopback_dev = lb
                        break
            else:
                loopback_dev = default_speakers
        except Exception as exc:
            print(f"  [Ses Uyarı] Sistem sesi (loopback) bulunamadı: {exc}")

    # Mikrofon
    if config.RECORDING_MIC_AUDIO:
        try:
            if wasapi_info is not None and wasapi_info.get("defaultInputDevice", -1) >= 0:
                mic_dev = pa.get_device_info_by_index(wasapi_info["defaultInputDevice"])
            else:
                mic_dev = pa.get_default_input_device_info()
        except Exception as exc:
            print(f"  [Ses Uyarı] Mikrofon bulunamadı: {exc}")

    return loopback_dev, mic_dev


def _write_wav(path: Path, stereo_float32: np.ndarray, sample_rate: int) -> None:
    clipped = np.clip(stereo_float32, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())


class SynchronizedScreenRecorder:
    """Ekran görüntüsü + sistem sesi + mikrofonu duvar saatine kilitli olarak MP4 kaydeder."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._current_path: Optional[Path] = None
        self._on_start: Optional[Callable[[int], None]] = None
        self._on_stop: Optional[Callable[[Optional[Path]], None]] = None
        self._standalone_badge: Optional[RecordingBadge] = None

    def set_callbacks(
        self,
        on_start: Optional[Callable[[int], None]] = None,
        on_stop: Optional[Callable[[Optional[Path]], None]] = None,
    ) -> None:
        self._on_start = on_start
        self._on_stop = on_stop

    @property
    def is_recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, duration_seconds: int = config.RECORDING_DEFAULT_SECONDS) -> str:
        try:
            import imageio_ffmpeg  # type: ignore[import-not-found]
            ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            return (
                "Ekran kaydı için 'imageio-ffmpeg' paketi gerekli. "
                "Kurmak için: pip install -r requirements.txt"
            )

        with self._lock:
            if self.is_recording:
                return f"Zaten devam eden bir ekran kaydı var ({self._current_path})."

            duration = max(5, min(config.RECORDING_MAX_SECONDS, int(duration_seconds)))
            config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = config.RECORDINGS_DIR / f"kayit_{stamp}.mp4"

            self._stop_event.clear()
            self._current_path = out_path
            self._thread = threading.Thread(
                target=self._record_worker,
                args=(ffmpeg_exe, out_path, duration),
                daemon=True,
                name="HeyKankaAVRecorder",
            )
            self._thread.start()

            if self._on_start is not None:
                try:
                    self._on_start(duration)
                except Exception:
                    pass
            else:
                # Terminal modunda (main.py) kendi bağımsız REC göstergesini aç
                try:
                    self._standalone_badge = RecordingBadge(
                        duration_seconds=duration,
                        on_stop_click=self.stop,
                    )
                    self._standalone_badge.show()
                except Exception:
                    self._standalone_badge = None

            return (
                f"Ekran, sistem sesi ve mikrofon kaydı başladı ({duration} saniye). "
                f"Kayıt yeri: {out_path}"
            )

    def _record_worker(self, ffmpeg_exe: str, out_path: Path, duration: int) -> None:
        fps = config.RECORDING_FPS
        audio_rate = config.RECORDING_AUDIO_RATE

        tmp_dir = Path(tempfile.mkdtemp(prefix="heykanka_rec_"))
        tmp_video = tmp_dir / "video.mp4"
        tmp_audio = tmp_dir / "audio.wav"

        pa = None
        pyaudio_mod = None
        sys_track: Optional[_WallClockAudioTrack] = None
        mic_track: Optional[_WallClockAudioTrack] = None
        ffmpeg_proc: Optional[subprocess.Popen] = None

        try:
            # PyAudioWPatch kurulu değilse sadece görüntü kaydeder ve uyarır
            try:
                import pyaudiowpatch as pyaudio_mod  # type: ignore[import-not-found]
                pa = pyaudio_mod.PyAudio()
            except ImportError:
                print(
                    "\n[Ses Uyarı] 'PyAudioWPatch' kurulu değil, sadece görüntü kaydediliyor. "
                    "Ses için: pip install PyAudioWPatch"
                )
                pa = None

            loopback_dev, mic_dev = (
                _find_wasapi_devices(pa, pyaudio_mod)
                if pa is not None and pyaudio_mod is not None
                else (None, None)
            )

            with mss.mss() as sct:
                monitor = sct.monitors[1]
                width = monitor["width"]
                height = monitor["height"]

                # Ham BGRA kareleri doğrudan H.264 MP4'e kodla (sıfır renk dönüşümü, evrensel uyumluluk)
                video_cmd = [
                    ffmpeg_exe,
                    "-y",
                    "-loglevel", "error",
                    "-f", "rawvideo",
                    "-vcodec", "rawvideo",
                    "-pix_fmt", "bgra",
                    "-s", f"{width}x{height}",
                    "-r", str(fps),
                    "-i", "pipe:0",
                    "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                    "-c:v", "libx264",
                    "-preset", "ultrafast",
                    "-crf", "23",
                    "-pix_fmt", "yuv420p",
                    str(tmp_video),
                ]
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                ffmpeg_proc = subprocess.Popen(
                    video_cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    creationflags=creation_flags,
                )

                # Ortak t0 zaman damgasıyla ses ve görüntüyü aynı anda başlat
                t0 = time.monotonic()

                if pa is not None and pyaudio_mod is not None and loopback_dev is not None:
                    sys_track = _WallClockAudioTrack(audio_rate)
                    sys_track.start(pa, pyaudio_mod, loopback_dev, t0)

                if pa is not None and pyaudio_mod is not None and mic_dev is not None:
                    mic_track = _WallClockAudioTrack(audio_rate)
                    mic_track.start(pa, pyaudio_mod, mic_dev, t0)

                frames_written = 0
                end_time = t0 + duration
                assert ffmpeg_proc.stdin is not None

                while not self._stop_event.is_set():
                    now = time.monotonic()
                    if now >= end_time:
                        break

                    raw_bytes = sct.grab(monitor).bgra
                    elapsed = time.monotonic() - t0
                    target_frames = max(frames_written + 1, int(elapsed * fps) + 1)

                    # CPU gecikmesi olursa aynı kareyi tekrar yazarak video hızını duvar saatine kilitle
                    while frames_written < target_frames:
                        ffmpeg_proc.stdin.write(raw_bytes)
                        frames_written += 1

                    next_frame_time = t0 + (frames_written / fps)
                    sleep_for = next_frame_time - time.monotonic()
                    if sleep_for > 0:
                        self._stop_event.wait(timeout=sleep_for)

                actual_duration = (frames_written / fps) if frames_written > 0 else (time.monotonic() - t0)

                # Video akışını kapat ve tamamlanmasını bekle
                try:
                    ffmpeg_proc.stdin.close()
                except Exception:
                    pass
                ffmpeg_proc.wait(timeout=30)

                # Ses kanallarını durdurup aynı uzunlukta topla ve miksle
                has_audio = False
                mixed: Optional[np.ndarray] = None

                if sys_track is not None and sys_track.active:
                    sys_data = sys_track.stop_and_collect(actual_duration) * config.RECORDING_SYSTEM_VOLUME
                    mixed = sys_data
                    has_audio = True

                if mic_track is not None and mic_track.active:
                    mic_data = mic_track.stop_and_collect(actual_duration) * config.RECORDING_MIC_VOLUME
                    mixed = mic_data if mixed is None else (mixed + mic_data)
                    has_audio = True

                if has_audio and mixed is not None:
                    _write_wav(tmp_audio, mixed, audio_rate)
                    mux_cmd = [
                        ffmpeg_exe,
                        "-y",
                        "-loglevel", "error",
                        "-i", str(tmp_video),
                        "-i", str(tmp_audio),
                        "-c:v", "copy",
                        "-c:a", "aac",
                        "-b:a", "192k",
                        "-shortest",
                        "-movflags", "+faststart",
                        str(out_path),
                    ]
                    subprocess.run(mux_cmd, check=True, creationflags=creation_flags)
                else:
                    os.replace(tmp_video, out_path)

            print(f"\n[Ekran Kaydı Tamamlandı] Kaydedildi: {out_path}")
            try:
                winsound.Beep(784, 100)
                winsound.Beep(1046, 120)
            except Exception:
                pass
        except Exception as exc:
            print(f"\n[Ekran Kaydı Hatası] {exc}")
        finally:
            if ffmpeg_proc is not None and ffmpeg_proc.poll() is None:
                try:
                    ffmpeg_proc.terminate()
                except Exception:
                    pass
            if sys_track is not None and sys_track.active:
                sys_track.stop_and_collect(0.1)
            if mic_track is not None and mic_track.active:
                mic_track.stop_and_collect(0.1)
            if pa is not None:
                try:
                    pa.terminate()
                except Exception:
                    pass
            for p in (tmp_video, tmp_audio):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
            try:
                tmp_dir.rmdir()
            except Exception:
                pass
            if self._standalone_badge is not None:
                try:
                    self._standalone_badge.close()
                except Exception:
                    pass
                self._standalone_badge = None
            if self._on_stop is not None:
                try:
                    self._on_stop(out_path if out_path.exists() else None)
                except Exception:
                    pass

    def stop(self) -> str:
        with self._lock:
            if not self.is_recording:
                return "Şu an devam eden bir ekran kaydı yok."
            thread = self._thread
            path = self._current_path
            self._stop_event.set()

        if thread is not None:
            thread.join(timeout=15.0)
        return f"Ekran kaydı durduruldu ve kaydedildi: {path}"


_recorder = SynchronizedScreenRecorder()


def start_screen_recording(duration: int = config.RECORDING_DEFAULT_SECONDS) -> str:
    return _recorder.start(duration)


def stop_screen_recording() -> str:
    return _recorder.stop()


def stop_active_recording_if_any() -> None:
    if _recorder.is_recording:
        _recorder.stop()


def set_recording_callbacks(
    on_start: Optional[Callable[[int], None]] = None,
    on_stop: Optional[Callable[[Optional[Path]], None]] = None,
) -> None:
    _recorder.set_callbacks(on_start=on_start, on_stop=on_stop)
