@echo off
rem Slate - панель статистики llama.cpp (интерфейс-форк Basalt)
rem Портативный fallback: каталог - рядом с этим bat (%~dp0), python - из
rem ..\python.path (его пишет установщик) или из PATH. Мастер обычно
rem перегенерирует этот bat из slate-run.bat.tpl с явными --port/--upstream.
rem Вывод: slate.out рядом с этим bat (ротация: > 512 КБ уезжает в slate.out.old)
cd /d "%~dp0"
for %%A in (slate.out) do if %%~zA GTR 524288 move /y slate.out slate.out.old >nul
echo ==== %date% %time% ==== >> slate.out
set "PYEXE=python"
if exist "..\python.path" set /p PYW=<"..\python.path"
if defined PYW if exist "%PYW%" set "PYEXE=%PYW%"
rem python.path хранит pythonw (для трея); slate.py пишет в файл/консоль - берём python
set "PYEXE=%PYEXE:pythonw.exe=python.exe%"
if not exist "%PYEXE%" set "PYEXE=python"
"%PYEXE%" -u slate.py %* >> slate.out 2>&1
