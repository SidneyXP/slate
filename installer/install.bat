@echo off
rem install.bat - двойной клик: установщик Llama Tray (подробности в README.md)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
