@echo off
rem Slate - панель статистики llama.cpp (интерфейс-форк Basalt)
rem Старт:  python slate.py  ->  http://127.0.0.1:8090/
rem Вывод:  C:\llama\monitor\slate.out (сама ротация: > 512 КБ уезжает в slate.out.old)
cd /d C:\llama\monitor
for %%A in (slate.out) do if %%~zA GTR 524288 move /y slate.out slate.out.old >nul
echo ==== %date% %time% ==== >> slate.out
python -u slate.py %* >> slate.out 2>&1
