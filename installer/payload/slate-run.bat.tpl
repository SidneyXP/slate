@echo off
rem Slate - панель статистики llama.cpp (интерфейс-форк Basalt)
rem Файл создан установщиком: python и порты подставлены под эту машину.
rem Старт:  slate.py --port {{SLATE_PORT}} --upstream 127.0.0.1:{{ENGINE_PORT}}
rem Вывод:  slate.out рядом с этим bat (ротация: > 512 КБ уезжает в slate.out.old)
cd /d "%~dp0"
for %%A in (slate.out) do if %%~zA GTR 524288 move /y slate.out slate.out.old >nul
echo ==== %date% %time% ==== >> slate.out
"{{PYTHON}}" -u slate.py --port {{SLATE_PORT}} --upstream 127.0.0.1:{{ENGINE_PORT}} %* >> slate.out 2>&1
