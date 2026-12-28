$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
$AppPy = Join-Path $ProjectDir "app.py"
$IconPath = Join-Path $ProjectDir "heykanka.ico"
$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopDir "Hey Kanka.lnk"

if (-not (Test-Path $PythonW)) {
    Write-Host "Hata: .venv bulunamadi. Once sanal ortami ve paketleri kur." -ForegroundColor Red
    exit 1
}

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $PythonW
$Shortcut.Arguments = "`"$AppPy`""
$Shortcut.WorkingDirectory = $ProjectDir
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = $IconPath
}
$Shortcut.Description = "Hey Kanka - Yerel Sesli Bilgisayar Asistani"
$Shortcut.Save()

Write-Host "Masaustu kisayolu olusturuldu: $ShortcutPath" -ForegroundColor Green
