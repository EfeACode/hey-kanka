"""Hey Kanka - Yapılandırma ayarları."""

import ctypes
from pathlib import Path


def _get_desktop_dir() -> Path:
    """Windows'un gerçek Masaüstü yolunu (OneDrive dahil) döndürür."""
    try:
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path.home() / "Desktop"

# Uyandırma kelimesi varyasyonları (Türkçe ses tanıma küçük farklılıklar üretebilir)
WAKE_WORDS = [
    "hey kanka",
    "ey kanka",
    "he kanka",
    "hey kanko",
    "hey kanga",
    "hey ganka",
    "hay kanka",
]

# Bir görev tamamlandıktan sonra 60 saniye boyunca sadece "hey" demek yeterli olur
FOLLOWUP_WAKE_WINDOW_SEC = 60.0
SHORT_WAKE_WORDS = [
    "hey",
    "ey",
]

# Ollama ayarları (RTX 5060 8GB VRAM için ideal)
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
VISION_MODEL = "qwen2.5vl:7b"

# Boşta kalınca modeli VRAM/RAM'den otomatik boşaltma süresi
# Kullanmadığında ekran kartını serbest bırakır
OLLAMA_KEEP_ALIVE = "2m"

# Whisper (ses -> metin) ayarları
# "small" Türkçe için hem hızlı hem çok isabetlidir.
# GPU yerine CPU int8 kullanmak VRAM'in tamamını Ollama'ya bırakır ve 1-2 saniyede çevirir.
WHISPER_MODEL = "small"
WHISPER_DEVICE = "cpu"
WHISPER_COMPUTE_TYPE = "int8"

# Mikrofon / Ses algılama (VAD) ayarları
SAMPLE_RATE = 16000
BLOCK_DURATION_MS = 100
SILENCE_THRESHOLD = 0.015      # Ortam gürültüsüne göre artırıp azaltabilirsin (0.01 - 0.05)
SILENCE_DURATION_SEC = 1.2     # Konuşma bittikten sonra kaç saniye sessizlik beklensin
MAX_RECORD_SEC = 15.0          # Tek seferde maksimum kayıt süresi
MIN_SPEECH_SEC = 0.4           # Çok kısa gürültüleri yoksay

# Ekran görüntüsü ve ajan döngüsü ayarları
SCREEN_MAX_WIDTH = 1280        # Modele gönderilen ekran görüntüsü genişliği (hız için)
MAX_AGENT_STEPS = 8            # Tek bir komut için maksimum adım sayısı

# Güvenlik ayarları
CONFIRM_DANGEROUS_ACTIONS = True

# Ekran kaydı ayarları (görüntü + sistem sesi + mikrofon)
RECORDING_DEFAULT_SECONDS = 60
RECORDING_MAX_SECONDS = 600
RECORDING_FPS = 15
RECORDING_AUDIO_RATE = 48000
RECORDING_SYSTEM_AUDIO = True
RECORDING_MIC_AUDIO = True
RECORDING_SYSTEM_VOLUME = 0.9
RECORDING_MIC_VOLUME = 1.0
RECORDINGS_DIR = _get_desktop_dir() / "HeyKanka Kayıtlar"
