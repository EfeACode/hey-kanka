$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "HeyKanka.lnk"

if (Test-Path $ShortcutPath) {
    Remove-Item $ShortcutPath -Force
    Write-Host "Hey Kanka otomatik baslatmadan kaldirildi." -ForegroundColor Yellow
} else {
    Write-Host "Otomatik baslatma kisayolu zaten yok." -ForegroundColor Gray
}
