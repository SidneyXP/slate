@echo off
rem uninstall.bat - двойной клик: удаление пакета Slate (сами llama-server/Slate не трогает, см. README.md)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" %*
echo.
pause
