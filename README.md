# Hey Kanka — Yerel Sesli Windows Bilgisayar Asistanı

Tamamen bilgisayarında yerel olarak çalışan, boştayken bilgisayarı yormayan, **"Hey kanka"** dediğinde uyanıp ekranı görerek işlem yapabilen açık kaynaklı Türkçe sesli yapay zeka asistanı.

## Özellikler
- **Uyandırma Kelimesi:** `"Hey kanka"` dediğinde uyanır ve yüzen arayüzü otomatik açılır. Bir görev bittikten sonraki **1 dakika boyunca** sadece **"Hey"** demen yeterlidir (örn. *"Hey sesi kıs"*).
- **%100 Yerel & Gizli:**
  - **Ses → Metin:** `faster-whisper` (`small`, CPU `int8`) — ekran kartı belleğini (VRAM) işgal etmez.
  - **Ekranı Görme & Karar:** **Ollama** + `qwen2.5vl:7b` (8 GB+ NVIDIA GPU ile akıcı çalışır).
  - **Otomatik VRAM Boşaltma:** 2 dakika boşta kalınca model ekran kartından otomatik indirilir.
- **Arka Plan & Yüzen Arayüz:** Konsol penceresi olmadan sistem tepsisinde çalışır; canlı renkli işlem çıktısı gösterir ve her yeni komutta eski çıktıyı otomatik temizler.
- **Senkronize Ekran Kaydı:** *"Hey kanka ekranı kaydet"* dediğinde arka planda **ekran + sistem sesi (WASAPI loopback) + mikrofonu** senkronize 1 dakikalık H.264/AAC MP4 olarak `Masaüstü\HeyKanka Kayıtlar` klasörüne kaydeder. Kayıt sırasında sağ üstte yanıp sönen `● REC` göstergesi çıkar (videoya girmez).
- **Bilgisayar Kontrolü:** Uygulama açma, site açma, temiz sorgulu Google / Google Görseller / YouTube arama, ekranda görsel tıklama, Türkçe yazı yazma, klavye kısayolları, ses ayarı ve onaylı PowerShell komutları.
- **Güvenlik:** Fareyi ekranın sol-üst köşesine çekersen anında durur (`FAILSAFE`), riskli işlemlerde onay penceresi açar.

## Gereksinimler
- Windows 10 / 11
- Python 3.11+
- [Ollama](https://ollama.com/download)
- Önerilen donanım: 8 GB+ VRAM ekran kartı ve 16 GB RAM

## Kurulum

### 1. Ollama ve Görsel Modeli Kur
1. https://ollama.com/download adresinden Ollama'yı kur.
2. PowerShell'de modeli indir (~5-6 GB):
   ```powershell
   ollama pull qwen2.5vl:7b
   ```

### 2. Projeyi İndir ve Paketleri Kur
```powershell
git clone https://github.com/<kullanici-adin>/hey-kanka.git
cd hey-kanka
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Çalıştırma

### Arka Plan + Otomatik Açılan Pencere (Önerilen)
```powershell
.\start_heykanka.ps1
```
- Masaüstüne tek tıkla başlatma kısayolu eklemek için: `.\create_desktop_shortcut.ps1`
- Windows her açıldığında otomatik başlaması için: `.\install_autostart.ps1` *(kaldırmak için: `.\uninstall_autostart.ps1`)*

### Terminal Modu (Geliştirme / Test)
```powershell
python main.py          # Sesli mod
python main.py --text   # Yazarak test modu
```

## İpuçları
- Mikrofon ortam gürültüsünden fazla tetikleniyorsa `config.py` içindeki `SILENCE_THRESHOLD` değerini `0.02` - `0.03` yapabilirsin.
- Komutların algılanmıyorsa `SILENCE_THRESHOLD` değerini `0.01` seviyesine düşür.

## Lisans
MIT License — detaylar için [LICENSE](LICENSE) dosyasına bakabilirsin.
