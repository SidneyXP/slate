# tests/test_tray_ownership.py
"""Task 8b: проверка владельца порта перед adopt/kill (трей + stack-up).

Регрессии аудита: трей считал «Slate up» ЛЮБОГО слушателя 8090 и убивал
владельца 8090/8082 без проверки identidad; stack-up.ps1 «подхватывал стек»
по одному факту LISTENING. Чужой процесс трогать нельзя.
Все процессы фейковые: CIM/netstat/taskkill подменяются, реальных убийств нет.
"""
import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_tray():
    spec = importlib.util.spec_from_file_location("llama_tray_ownmod", ROOT / "llama-tray.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _patch(tray, **kw):
    orig = {k: getattr(tray, k) for k in kw}
    for k, v in kw.items():
        setattr(tray, k, v)
    return orig


def _restore(tray, orig):
    for k, v in orig.items():
        setattr(tray, k, v)


def test_start_service_adopts_own_slate():
    tray = load_tray()
    base = str(tray.BASE)
    calls = []
    orig = _patch(
        tray,
        port_open=lambda port, timeout=0.4: True,
        pid_by_port=lambda port: 4242,
        process_info=lambda pid: ("python.exe", '"%s\\runtime\\python\\python.exe" -u "%s\\monitor\\slate.py" --port 8090' % (base, base), ""),
        logging=type("L", (), {"info": staticmethod(lambda *a, **k: calls.append(("info", a))),
                               "error": staticmethod(lambda *a, **k: calls.append(("error", a))),
                               "exception": staticmethod(lambda *a, **k: calls.append(("exc", a)))}),
    )
    try:
        assert tray.start_service("slate") is False  # не запускаем новый
        assert tray._spawned["slate"] is None        # подхватили существующий
        assert not any(k == "error" for k, _ in calls), calls
    finally:
        _restore(tray, orig)


def test_start_service_foreign_owner_not_adopted():
    tray = load_tray()
    calls = []

    def boom(*a, **k):
        raise AssertionError("нельзя запускать Slate поверх чужого порта")

    orig = _patch(
        tray,
        port_open=lambda port, timeout=0.4: True,
        pid_by_port=lambda port: 4242,
        process_info=lambda pid: ("nginx.exe", "C:\\nginx\\nginx.exe", "C:\\nginx\\nginx.exe"),
        logging=type("L", (), {"info": staticmethod(lambda *a, **k: calls.append(("info", a))),
                               "error": staticmethod(lambda *a, **k: calls.append(("error", a))),
                               "exception": staticmethod(lambda *a, **k: calls.append(("exc", a)))}),
    )
    orig_popen = tray.subprocess.Popen
    tray.subprocess.Popen = boom
    try:
        assert tray.start_service("slate") is False
        errs = [a for k, a in calls if k == "error"]
        assert errs and "чужим" in str(errs[0]), calls
    finally:
        tray.subprocess.Popen = orig_popen
        _restore(tray, orig)


def test_stop_service_does_not_kill_foreign_owner():
    tray = load_tray()
    kills = []
    orig = _patch(
        tray,
        pid_by_port=lambda port: 4242,
        process_info=lambda pid: ("nginx.exe", "C:\\nginx\\nginx.exe", "C:\\nginx\\nginx.exe"),
        kill_pid_tree=lambda pid: kills.append(pid),
        wait_port=lambda *a, **k: True,
    )
    tray._spawned["slate"] = None
    try:
        tray.stop_service("slate")
        assert kills == [], kills
    finally:
        _restore(tray, orig)


def test_stop_service_kills_own_owner():
    tray = load_tray()
    base = str(tray.BASE)
    kills = []
    orig = _patch(
        tray,
        pid_by_port=lambda port: 4242,
        process_info=lambda pid: ("python.exe", '"%s\\monitor\\slate.py" --port 8090' % base, ""),
        kill_pid_tree=lambda pid: kills.append(pid),
        wait_port=lambda *a, **k: True,
    )
    tray._spawned["slate"] = None
    try:
        tray.stop_service("slate")
        assert kills == [4242], kills
    finally:
        _restore(tray, orig)


def test_stop_engine_does_not_kill_foreign_owner():
    tray = load_tray()
    kills = []
    orig = _patch(
        tray,
        pid_by_port=lambda port: 777,
        process_info=lambda pid: ("someapp.exe", "C:\\other\\someapp.exe --port 8082", ""),
        kill_pid_tree=lambda pid: kills.append(pid),
        wait_port=lambda *a, **k: True,
    )
    try:
        tray.stop_engine()
        assert kills == [], kills
    finally:
        _restore(tray, orig)


def test_stop_engine_kills_own_llama_server():
    tray = load_tray()
    base = str(tray.BASE)
    kills = []
    orig = _patch(
        tray,
        pid_by_port=lambda port: 777,
        process_info=lambda pid: ("llama-server.exe", "", base + "\\bin\\llama-server.exe"),
        kill_pid_tree=lambda pid: kills.append(pid),
        wait_port=lambda *a, **k: True,
    )
    try:
        tray.stop_engine()
        assert kills == [777], kills
    finally:
        _restore(tray, orig)


def test_is_own_owner_python_path_relative_cmdline():
    """slate-run.bat запускает `python -u slate.py` из monitor: путь относительный,
    интерпретатор сверяется с python.path установщика."""
    tray = load_tray()
    with tempfile.TemporaryDirectory(prefix="slate-own-") as tmp:
        base = Path(tmp)
        (base / "monitor").mkdir()
        (base / "monitor" / "slate.py").write_text("# fake", encoding="utf-8")
        pydir = base / "runtime" / "python"
        pydir.mkdir(parents=True)
        (base / "python.path").write_text(str(pydir / "pythonw.exe") + "\n", encoding="utf-8")
        orig = _patch(
            tray,
            BASE=base,
            process_info=lambda pid: ("python.exe", '"%s" -u slate.py --port 8090' % (pydir / "python.exe"), ""),
        )
        try:
            assert tray.is_own_owner(4242, "slate") is True
            # чужой интерпретатор с тем же относительным slate.py - не наш
            tray.process_info = lambda pid: ("python.exe", '"C:\\other\\python.exe" -u slate.py', "")
            assert tray.is_own_owner(4242, "slate") is False
        finally:
            _restore(tray, orig)


def test_is_own_owner_foreign_slate_py_elsewhere():
    tray = load_tray()
    orig = _patch(
        tray,
        process_info=lambda pid: ("python.exe", '"C:\\other\\python.exe" -u "C:\\other\\monitor\\slate.py"', ""),
    )
    try:
        assert tray.is_own_owner(4242, "slate") is False
    finally:
        _restore(tray, orig)


def test_process_info_parses_cim_json():
    tray = load_tray()
    fake = '{"Name":"python.exe","CommandLine":"python -u slate.py","ExecutablePath":"C:\\\\x\\\\python.exe"}'

    class CP:
        stdout = fake

    orig_run = tray.subprocess.run
    tray.subprocess.run = lambda *a, **k: CP()
    try:
        name, cmd, exe = tray.process_info(123)
        assert name == "python.exe" and "slate.py" in cmd and exe == "C:\\x\\python.exe", (name, cmd, exe)
        assert tray.process_info(None) == ("", "", "")
    finally:
        tray.subprocess.run = orig_run


def test_stack_up_ownership_structural():
    """stack-up.ps1: проверка владельца до «стек уже слушает», предупреждение о чужом."""
    root = (ROOT / "stack-up.ps1").read_text(encoding="utf-8-sig")
    pay = (ROOT / "installer" / "payload" / "stack-up.ps1").read_text(encoding="utf-8-sig")
    assert root == pay, "stack-up.ps1: payload разошёлся с корнем"
    for token in ("Get-PortOwner", "Test-OwnListener", "OwningProcess", "чужим процессом"):
        assert token in root, f"stack-up.ps1: нет {token}"
    # «подхватываю» только после проверки владельца
    claim = [ln for ln in root.splitlines() if "подхватываю" in ln]
    assert claim, "stack-up.ps1: нет сообщения о подхвате"
    assert "Test-OwnListener" in root.split("подхватываю")[0], \
        "stack-up.ps1: «подхватываю» без проверки владельца"


def test_stack_up_parses_as_powershell():
    ps = ("$t=$null;$e=$null;"
          "[void][System.Management.Automation.Language.Parser]::ParseFile("
          "'" + str(ROOT / "stack-up.ps1") + "',[ref]$t,[ref]$e);"
          "if($e.Count){$e|ForEach-Object{$_.Message};exit 1}else{exit 0}")
    cp = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                        capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0, cp.stdout + cp.stderr


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
