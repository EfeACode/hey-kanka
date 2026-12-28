$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$AppPy = Join-Path $ProjectDir "app.py"

if (-not (Test-Path $PythonW)) {
    Write-Host "Hata: .venv bulunamadi. Once sanal ortami ve paketleri kur:" -ForegroundColor Red
    Write-Host "  python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt"
    exit 1
}

Start-Process -FilePath $PythonW -ArgumentList "`"$AppPy`"" -WorkingDirectory $ProjectDir
Write-Host "Hey Kanka arka planda baslatildi! Sag alttaki sistem tepsisinde gorebilirsin." -ForegroundColor Green
