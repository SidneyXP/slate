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
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INST = ROOT / "installer"
PAY = INST / "payload"
ISS = INST / "llama-stack.iss"
CORE = INST / "install-core.ps1"
GIT = shutil.which("git")


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace")


def _tracked_installer_files():
    """Только tracked-файлы installer/: stage/dist/backup-мусор не сканируем."""
    if not GIT:
        print("SKIP installer scan: git not found")
        return None
    cp = subprocess.run([GIT, "-C", str(ROOT), "ls-files", "-z", "--", "installer"],
                        capture_output=True)
    if cp.returncode != 0:
        print("SKIP installer scan: not a git repository")
        return None
    return [raw.decode("utf-8", "surrogateescape")
            for raw in cp.stdout.split(b"\0") if raw]


def test_iss_monitor_payload():
    """7a: monitor обязан ехать во временный payload, а не напрямую в {app}."""
    iss = _text(ISS)
    assert '"payload\\monitor\\*"; DestDir: "{tmp}\\llamapayload\\monitor"' in iss, \
        ".iss: нет Source payload\\monitor -> {tmp}\\llamapayload\\monitor"
    assert 'DestDir: "{app}\\monitor"' not in iss, \
        ".iss: прямая копия monitor в {app} минует install-core (бэкапы/порты)"
    # monitor теперь кладёт ядро, а не Inno: деинсталлятор должен покрыть код
    # (точечно, без оптового удаления каталога - см. test_uninstall_preserves_runtime_state)
    assert 'Type: files; Name: "{app}\\monitor\\*.py"' in iss, \
        ".iss: [UninstallDelete] не покрывает код {app}\\monitor"


def test_uninstall_preserves_runtime_state():
    """Fix round: деинсталляция monitor удаляет поставленный код, но НЕ runtime-state.

    Регрессия: filesandordirs {app}\\monitor стирал пользовательские
    slate.settings.json/model-settings.json/slate.state.json/provider.json/
    models-preset.ini/router-engine.bat/api.key и логи. Зеркалим excludeNames/
    excludeExt install-core: что ядро сохраняет при копировании, то переживает
    и деинсталляцию.
    """
    iss = _text(ISS)
    assert 'Type: filesandordirs; Name: "{app}\\monitor"' not in iss, \
        ".iss: оптовое удаление {app}\\monitor стирает пользовательский runtime-state"
    # поставленный код удаляется точечно, каталог остаётся если в нём есть state
    for line in ('Type: files; Name: "{app}\\monitor\\*.py"',
                 'Type: files; Name: "{app}\\monitor\\*.pyw"',
                 'Type: files; Name: "{app}\\monitor\\*.ps1"',
                 'Type: files; Name: "{app}\\monitor\\slate-run.bat"',
                 'Type: filesandordirs; Name: "{app}\\monitor\\web"',
                 'Type: dirifempty; Name: "{app}\\monitor"'):
        assert line in iss, f".iss: нет точечного удаления: {line}"
    # runtime-state из excludeNames install-core не должен попадать под удаление
    core = _text(CORE)
    m = re.search(r"\$excludeNames\s*=\s*@\(([^)]*)\)", core)
    assert m, "install-core: не найден $excludeNames"
    names = re.findall(r"'([^']+)'", m.group(1))
    assert names, "install-core: пустой $excludeNames"
    for name in names:
        assert f'Name: "{{app}}\\monitor\\{name}"' not in iss, \
            f".iss: деинсталляция удаляет runtime-state {name}"
    # никаких оптовых масок под monitor, которые зацепили бы state/логи/бэкапы
    for mask in ("*", "*.json", "*.ini", "*.bat", "*.log", "*.out", "*.err", "*.pid", "*.jsonl"):
        assert f'Type: files; Name: "{{app}}\\monitor\\{mask}"' not in iss, \
            f".iss: маска {mask} под monitor задела бы runtime-state"
    assert 'Name: "{app}\\monitor\\logs"' not in iss, ".iss: удаляются пользовательские логи monitor"


def test_set_fileports_called():
    """7b: Set-FilePorts вызывается после выбора портов, а не только определён."""
    core = _text(CORE)
    calls = [ln for ln in core.splitlines()
             if "Set-FilePorts" in ln and not ln.strip().startswith("function")]
    assert calls, "install-core: Set-FilePorts определён, но ни разу не вызван (мёртвый код)"
    m = re.search(r"\$portFiles\s*=\s*@\(([^)]*)\)", core)
    assert m, "install-core: нет списка файлов для прописывания портов ($portFiles)"
    for rel in ("llama-tray.py", "stack-up.ps1", "slate-restart.ps1", "monitor\\slate-restart.ps1"):
        assert rel in m.group(1), f"$portFiles: не покрыт {rel}"


def test_pins_python_extract():
    """7c: extract из pins.json совпадает с путём, который ищет Resolve-Python."""
    core = _text(CORE)
    m = re.search(r"Join-Path\s+\$InstallDir\s+'([^']*python\.exe)'", core)
    assert m, "install-core: не найден lookup python.exe в Resolve-Python"
    expected = str(Path(m.group(1)).parent).replace("\\", "/")  # runtime/python
    pins = json.loads(_text(INST / "pins.json"))
    for art in pins["python"]["artifacts"]:
        assert art["extract"].strip("/") == expected, \
            f"pins.json: python extract={art['extract']!r}, резолвер ищет {expected}/python.exe"
    # новый путь должен покрыть деинсталлятор мастера
    assert 'Type: filesandordirs; Name: "{app}\\runtime"' in _text(ISS), \
        ".iss: [UninstallDelete] не покрывает {app}\\runtime (embedded python)"


def test_start_bat_tpl_placeholders():
    """7d: шаблон полный, плейсхолдеры ровно те, что подставляет Write-StartBat."""
    tpl = _text(PAY / "start-engine.bat.tpl")
    core = _text(CORE)
    m = re.search(r"\$vars\s*=\s*@\{(.*?)\}", core, re.S)
    assert m, "install-core: не найден блок $vars для Write-StartBat"
    var_keys = set(re.findall(r"^\s*([A-Z_]+)\s*=", m.group(1), re.M))
    tpl_keys = set(re.findall(r"\{\{([A-Z_]+)\}\}", tpl))
    assert tpl_keys == var_keys, \
        f"tpl плейсхолдеры {sorted(tpl_keys)} != набор подстановки {sorted(var_keys)}"
    # реальная команда запуска, а не обрезанный комментарий
    assert re.search(r'(?m)^"?\{\{ENGINE_EXE\}\}"?\s*\^', tpl), "tpl: нет строки запуска движка"
    assert "--model" in tpl and "{{MODEL}}" in tpl and "--port {{PORT}}" in tpl


def test_no_elision_markers():
    """7d: ни один tracked-файл installer/ не содержит маркер AI-обрезки [slim: ...]."""
    names = _tracked_installer_files()
    if names is None:
        return
    assert str(CORE.relative_to(ROOT)).replace("\\", "/") in names, \
        "tracked-скан installer потерял install-core.ps1"
    bad = []
    for rel in names:
        f = ROOT / rel
        if f.is_file() and b"[slim:" in f.read_bytes():
            bad.append(rel)
    assert not bad, "обрезанные файлы с маркером [slim: " + ", ".join(bad)


def test_payload_uninstall_intact():
    """7d: payload/uninstall.ps1 восстановлен (рабочий откат, не обрубок)."""
    p = PAY / "uninstall.ps1"
    t = _text(p)
    assert p.stat().st_size > 2000, f"payload/uninstall.ps1 подозрительно мал: {p.stat().st_size} B"
    for token in ("Remove-IfExists", "StopStack", "RemoveFiles", "llama-tray.py"):
        assert token in t, f"payload/uninstall.ps1: нет {token}"


def test_pip_step():
    """7e: install-core ставит зависимости трея/монитора выбранным python."""
    core = _text(CORE)
    assert re.search(r"'-m'\s*,\s*'pip'\s*,\s*'install'", core), \
        "install-core: нет pip-шага (-m pip install)"
    for pkg in ("pystray", "Pillow", "psutil", "nvidia-ml-py"):
        assert pkg in core, f"install-core: pip-шаг не ставит {pkg}"
    assert "--find-links" in core, "install-core: нет офлайн-колёс (--find-links из OfflineDir)"
    assert not (PAY / "install-packages.ps1").exists(), \
        "орфанный payload/install-packages.ps1 (голый pip из PATH) должен быть удалён или подключён"


def test_slate_run_portable():
    """7f: slate-run.bat без C:\\llama (%~dp0 + python.path) и генерация из шаблона."""
    bat = _text(PAY / "monitor" / "slate-run.bat")
    assert "C:\\llama" not in bat, "slate-run.bat: хардкод C:\\llama"
    assert "%~dp0" in bat, "slate-run.bat: нет %~dp0-относительных путей"
    assert "python.path" in bat, "slate-run.bat: не использует python.path установщика"
    tpl = PAY / "slate-run.bat.tpl"
    assert tpl.is_file(), "нет шаблона payload/slate-run.bat.tpl"
    t = _text(tpl)
    keys = set(re.findall(r"\{\{([A-Z_]+)\}\}", t))
    assert keys == {"PYTHON", "SLATE_PORT", "ENGINE_PORT"}, f"slate-run.bat.tpl: плейсхолдеры {keys}"
    assert "--port {{SLATE_PORT}}" in t and "--upstream 127.0.0.1:{{ENGINE_PORT}}" in t, \
        "slate-run.bat.tpl: порты должны передаваться в slate.py через CLI"
    core = _text(CORE)
    assert "'slate-run.bat.tpl'" in core, "install-core: slate-run.bat.tpl не в списке обязательных"
    assert "slate-run.bat" in core and "$slateRunVars" in core, \
        "install-core: нет генерации monitor\\slate-run.bat из шаблона"
    assert '"payload\\slate-run.bat.tpl"; DestDir: "{tmp}\\llamapayload"' in _text(ISS), \
        ".iss: шаблон slate-run.bat не едет в payload мастера"


def test_strata_wizard_component():
    """8a: мастер умеет ставить Strata (опциональная задача) и передаёт -Components."""
    iss = _text(ISS)
    assert re.search(r'Name:\s*"strata";', iss), ".iss: нет задачи strata"
    assert "WizardIsTaskSelected('strata')" in iss, ".iss: задача strata не влияет на установку"
    assert "-Components" in iss, ".iss: -Components не передаётся в install-core"
    core = _text(CORE)
    assert "'-Components',$Components" in core.replace(" ", "") or "-Components" in core, \
        "install-core: Components не пробрасывается в fetch-runtime"
    # pins.json доезжает до {app}\installer: runtime-установка Strata читает его
    assert re.search(r"installer\\pins\.json", core), \
        "install-core: pins.json не копируется в {app}\\installer (runtime-пин недоступен)"


def test_launch_scripts_portable():
    """7f: stack-up/slate-restart работают при любом InstallDir (без C:\\llama)."""
    for rel in ("stack-up.ps1", "slate-restart.ps1", "monitor\\slate-restart.ps1"):
        t = _text(PAY / rel)
        assert "C:\\llama" not in t, f"payload/{rel}: хардкод C:\\llama"
    # payload-копии синхронны с worktree-аналогами (drift guard + корневой stack-up)
    assert _text(PAY / "stack-up.ps1") == _text(ROOT / "stack-up.ps1"), \
        "stack-up.ps1: payload разошёлся с корнем worktree"
    assert _text(PAY / "monitor\\slate-restart.ps1") == _text(ROOT / "monitor" / "slate-restart.ps1"), \
        "slate-restart.ps1: payload/monitor разошёлся с monitor worktree"
    assert _text(PAY / "slate-restart.ps1") == _text(PAY / "monitor\\slate-restart.ps1"), \
        "slate-restart.ps1: корневая и monitor-копии должны быть идентичны (build-installer копирует monitor -> корень)"


def test_stop_own_stack_before_runtime():
    """Регрессия: мастер поверх работающего стека падал с кодом 1 -
    Copy-Item ggml-base.dll «файл используется другим процессом»:
    fetch-runtime перезаписывал bin, пока llama-server держал dll.
    install-core обязан гасить СВОЙ стек до fetch-runtime и поднимать
    его после успешной установки; чужие процессы не трогать."""
    core = _text(CORE)
    assert "function Stop-OwnStack" in core, "install-core: нет Stop-OwnStack"
    assert "function Get-OwnStackProcesses" in core, "install-core: нет детекта своих процессов стека"
    stop_call = core.find("$stoppedStack = Stop-OwnStack")
    fetch_call = core.find("$fetchArgs = @(")
    assert stop_call != -1, "install-core: Stop-OwnStack определён, но не вызван"
    assert fetch_call != -1 and stop_call < fetch_call, \
        "install-core: стек должен быть остановлен ДО fetch-runtime (перезапись bin/runtime)"
    assert "if ($stoppedStack) { Start-OwnStack $InstallDir $result.pythonw }" in core, \
        "install-core: нет подъёма стека после успешной установки (апгрейд оставил бы стек лежать)"
    # детект привязан к InstallDir: чужой llama-server/python убивать нельзя
    assert "StartsWith($dirNorm + '\\bin\\'" in core, \
        "Get-OwnStackProcesses: детект движка не привязан к InstallDir\\bin"
    assert "'*llama-tray.py*'" in core and "'*slate.py*'" in core, \
        "Get-OwnStackProcesses: трей/панель не распознаются по cmdline"
    assert "$portOwner.Pid -eq $p.ProcessId" in core, \
        "Get-OwnStackProcesses: относительный slate.py должен подтверждаться владельцем Slate-порта"


def test_launcher_prefers_runtime_python():
    """Регрессия: трей стартовал системным pythonw без pystray.

    python.path пишется с переводом строки, а VBScript Trim() не удаляет
    CR/LF: FileExists("...pythonw.exe\\r\\n") = False, и vbs уходил на
    %LOCALAPPDATA%\\...\\Python313 или pythonw из PATH. Лаунчеры обязаны
    снимать CR/LF и предпочитать runtime\\python\\pythonw.exe.
    """
    strip = 'Replace(Replace(pyw, vbCr, ""), vbLf, "")'
    vbs = _text(PAY / "llama-tray.vbs")
    assert strip in vbs, "payload/llama-tray.vbs: python.path не очищается от CR/LF"
    assert "runtime\\python\\pythonw.exe" in vbs, \
        "payload/llama-tray.vbs: нет fallback на runtime\\python\\pythonw.exe"
    for rel in ("install-core.ps1", "install.ps1"):
        ps = _text(INST / rel)
        assert "Replace(Replace(pyw, vbCr," in ps and "vbLf" in ps, \
            f"{rel}: autostart vbs не очищает python.path от CR/LF"
        assert "runtime\\python\\pythonw.exe" in ps, \
            f"{rel}: autostart vbs не предпочитает runtime\\python\\pythonw.exe"
    for rel in ("install-core.ps1", "install.ps1", "payload\\llama-tray.vbs"):
        text = _text(INST / rel)
        assert "Python313\\pythonw.exe" not in text, \
            f"{rel}: хардкод системного Python313\\pythonw.exe в лаунчере"


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
            print(f"{_name} ok")
    print("INSTALLER WIZARD TESTS OK")
