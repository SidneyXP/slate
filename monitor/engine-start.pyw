"""engine-start.pyw - скрытый запуск боевого .bat движка (без окна консоли).

Вызывается из slate.restart_engine через WMI: pythonw не имеет консоли, а
subprocess с CREATE_NO_WINDOW прячет и дочерний cmd.exe - так же, как это
делает llama-tray. Аргумент: путь к .bat.
"""
import subprocess
import sys

bat = sys.argv[1] if len(sys.argv) > 1 else r"C:\llama\start-engine.bat"
subprocess.run(["cmd.exe", "/c", bat], creationflags=0x08000000)  # CREATE_NO_WINDOW
