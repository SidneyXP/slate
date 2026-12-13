# install-packages.ps1 - Установить python-пакеты
Write-Output "Installing pystray and Pillow via pip..."
pip install pystray pillow 2>&1 | Write-Output
if ($LASTEXITCODE -eq 0) {
  Write-Output "Successfully installed pystray + Pillow"
} else {
  Write-Output "WARNING: pip install failed - may need admin rights or offline install"
}