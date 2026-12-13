# tests/test_installer_wizard.py
"""Wizard-инсталлятор: структурные регрессии (Task 7, 7a-7f).

Регрессии аудита чистой машины:
- .iss не клал monitor/ во {tmp}\\llamapayload -> install-core бросал
  «в payload нет папки: monitor», трей/ярлыки не ставились (7a);
- Set-FilePorts определён, но не вызывался -> выбранные порты не применялись (7b);
- pins extract python/ vs резолвер runtime\\python\\ -> «Python не найден» (7c);
- start-engine.bat.tpl и payload/uninstall.ps1 обрезаны с маркером [slim: ...] (7d);
- не было pip-шага -> трей умирал без pystray/Pillow (7e);
- slate-run.bat хардкодил C:\\llama и PATH-python (7f).
Проверяется только текст installer-файлов: без установки и без сети.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INST = ROOT / "installer"
PAY = INST / "payload"
ISS = INST / "llama-stack.iss"
CORE = INST / "install-core.ps1"


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace")


def test_iss_monitor_payload():
    """7a: monitor обязан ехать во временный payload, а не напрямую в {app}."""
    iss = _text(ISS)
    assert '"payload\\monitor\\*"; DestDir: "{tmp}\\llamapayload\\monitor"' in iss, \
        ".iss: нет Source payload\\monitor -> {tmp}\\llamapayload\\monitor"
    assert 'DestDir: "{app}\\monitor"' not in iss, \
        ".iss: прямая копия monitor в {app} минует install-core (бэкапы/порты)"
    # monitor теперь кладёт ядро, а не Inno: деинсталлятор должен покрыть каталог
    assert 'Type: filesandordirs; Name: "{app}\\monitor"' in iss, \
        ".iss: [UninstallDelete] не покрывает {app}\\monitor"


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
            print(f"{_name} ok")
    print("INSTALLER WIZARD TESTS OK")
