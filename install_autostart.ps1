$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$AppPy = Join-Path $ProjectDir "app.py"
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "HeyKanka.lnk"

if (-not (Test-Path $PythonW)) {
    Write-Host "Hata: .venv bulunamadi. Once 'python -m venv .venv' ve 'pip install -r requirements.txt' calistir." -ForegroundColor Red
    exit 1
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $PythonW
$Shortcut.Arguments = "`"$AppPy`""
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "Hey Kanka - Yerel Sesli Bilgisayar Asistani"
$Shortcut.Save()

Write-Host "Otomatik baslatma kuruldu: $ShortcutPath" -ForegroundColor Green
Write-Host "Artik bilgisayar her acildiginda Hey Kanka arka planda otomatik baslayacak." -ForegroundColor Cyan
