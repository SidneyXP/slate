# tests/test_tray_macos.py
"""Task 14d: macOS-ветки трея (darwin) без реального macOS/launchctl.

Платформа подменяется переменной llama-tray.PLATFORM: ни launchctl, ни
kill(), ни psutil-скан не выходят за пределы стабов. Windows-регрессия в
test_tray_*.py остаётся нетронутой; здесь же структурные проверки
install.command --with-tray / README / build-dmg и дрейф-гард payload.
"""
import importlib.util
import os
import plistlib
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("SLATE_HOME", tempfile.mkdtemp(prefix="slate-tray-mac-"))
SPEC = importlib.util.spec_from_file_location("llama_tray_macmod", ROOT / "llama-tray.py")
tray = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tray)


class CP:
    """Заглушка CompletedProcess для launchctl."""

    def __init__(self, returncode=0, stdout=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


@contextmanager
def patched(**kw):
    orig = {k: getattr(tray, k) for k in kw}
    for k, v in kw.items():
        setattr(tray, k, v)
    try:
        yield
    finally:
        for k, v in orig.items():
            setattr(tray, k, v)


class Boom:
    def __init__(self, label):
        self.label = label

    def __call__(self, *args, **kwargs):
        raise AssertionError("не должен вызываться: " + self.label)


def subprocess_stub(popen=None, run=None):
    """Модуль-заглушка subprocess: не связывает функции как методы класса."""
    stub = SimpleNamespace(DEVNULL=subprocess.DEVNULL)
    if popen is not None:
        stub.Popen = popen
    if run is not None:
        stub.run = run
    return stub


def _fake_popen(calls, pid=4321):
    class FakeProc:
        def __init__(self):
            self.pid = pid

    def fake_popen(*args, **kwargs):
        calls.append((args, kwargs))
        return FakeProc()

    return fake_popen


def _make_panel_plist(home):
    path = Path(home) / "Library" / "LaunchAgents" / ("org.slate.panel.plist")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<plist/>", encoding="utf-8")
    return path


def _base_home(tmp, name="Slate"):
    return Path(tmp) / "Users" / "tester" / "Applications" / name


# ---------------------------------------------------------------- launchctl

def test_darwin_launchd_start_bootstrap_then_load_fallback():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        plist = _make_panel_plist(home)
        calls = []

        def fake_launchctl(*args, **kwargs):
            calls.append(args)
            return CP(1 if args[0] == "bootstrap" else 0)

        with patched(PLATFORM="darwin", home_dir=lambda: Path(home), user_uid=lambda: 501,
                     _launchctl=fake_launchctl):
            assert tray.launchd_start_panel() is True
            assert calls == [("bootstrap", "gui/501", str(plist)),
                             ("load", "-w", str(plist))], calls


def test_darwin_launchd_stop_bootout_then_unload_fallback():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        plist = _make_panel_plist(home)
        calls = []

        def fake_launchctl(*args, **kwargs):
            calls.append(args)
            return CP(1 if args[0] == "bootout" else 0)

        with patched(PLATFORM="darwin", home_dir=lambda: Path(home), user_uid=lambda: 444,
                     _launchctl=fake_launchctl):
            assert tray.launchd_stop_panel() is True
            assert calls == [("bootout", "gui/444/org.slate.panel"),
                             ("unload", str(plist))], calls


def test_darwin_start_service_via_launchagent_no_spawn():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        plist = _make_panel_plist(home)
        calls = []

        def fake_launchctl(*args, **kwargs):
            calls.append(args)
            return CP(0)

        with patched(PLATFORM="darwin", home_dir=lambda: Path(home),
                     user_uid=lambda: 501,
                     _launchctl=fake_launchctl, port_open=lambda p, timeout=0.4: False,
                     _service_process_running=lambda name: False,
                     wait_port=lambda *a, **k: True,
                     subprocess=subprocess_stub(popen=Boom("Popen"))):
            assert tray.start_service("slate") is True
            assert calls == [("bootstrap", "gui/501", str(plist))], calls
            assert tray._spawned["slate"] is None


def test_darwin_start_service_direct_slate_run_sh_fallback():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        # агента нет -> launchd_start_panel False, сразу прямой запуск
        tmp = Path(home) / "app"
        tmp.mkdir()
        run_sh = tmp / "slate-run.sh"
        run_sh.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        popen_calls = []
        with patched(PLATFORM="darwin", home_dir=lambda: Path(home), SLATE_SH=run_sh,
                     port_open=lambda p, timeout=0.4: False,
                     _service_process_running=lambda name: False,
                     wait_port=lambda *a, **k: True,
                     _launchctl=Boom("launchctl"),
                     subprocess=subprocess_stub(
                         popen=_fake_popen(popen_calls, pid=5150))):
            assert tray.start_service("slate") is True
            assert len(popen_calls) == 1, popen_calls
            args, kwargs = popen_calls[0]
            assert args[0] == [str(run_sh)], args
            assert kwargs["cwd"] == str(tray.SERVICES["slate"]["cwd"])
            assert kwargs["start_new_session"] is True
            assert tray._spawned["slate"] == 5150


def test_darwin_start_service_adopts_and_refuses_like_windows():
    base = "/Users/tester/Applications/Slate"
    with patched(PLATFORM="darwin", BASE=Path(base),
                 port_open=lambda p, timeout=0.4: True,
                 pid_by_port=lambda p: 4242,
                 process_info=lambda pid: (
                     "python3", base + "/runtime/python/bin/python3 -u slate.py",
                     base + "/runtime/python/bin/python3"),
                 _launchctl=Boom("launchctl"), subprocess=subprocess_stub(
                     popen=Boom("Popen"))):
        assert tray.start_service("slate") is False
        assert tray._spawned["slate"] is None

    calls = []
    logging_stub = type("L", (), {
        "info": staticmethod(lambda *a, **k: None),
        "error": staticmethod(lambda *a, **k: calls.append(a)),
        "exception": staticmethod(lambda *a, **k: None)})
    with patched(PLATFORM="darwin", BASE=Path(base),
                 port_open=lambda p, timeout=0.4: True,
                 pid_by_port=lambda p: 4242,
                 process_info=lambda pid: ("nginx", "/opt/nginx", "/opt/nginx"),
                 logging=logging_stub,
                 _launchctl=Boom("launchctl"), subprocess=subprocess_stub(
                     popen=Boom("Popen"))):
        assert tray.start_service("slate") is False
        assert calls and "чужим" in str(calls[0]), calls


def test_darwin_process_info_uses_psutil_not_cim():
    with patched(PLATFORM="darwin",
                 _posix_process_info=lambda pid: ("python3", "slate.py", "/x/python3"),
                 subprocess=subprocess_stub(run=Boom("CIM/powershell"))):
        assert tray.process_info(1) == ("python3", "slate.py", "/x/python3")
    with patched(PLATFORM="darwin", _posix_process_info=lambda pid: ("", "", "")):
        assert tray.process_info(None) == ("", "", "")


def test_darwin_pid_by_port_psutil_then_lsof_fallback():
    calls = []

    class FakePsutil:
        CONN_LISTEN = "LISTEN"

        def net_connections(self, kind):
            raise RuntimeError("access denied")

    def fake_run(args, **kwargs):
        calls.append(args)
        return CP(0, stdout="4242\n")

    with patched(PLATFORM="darwin", _psutil_module=lambda: FakePsutil(),
                 subprocess=subprocess_stub(run=fake_run)):
        assert tray.pid_by_port(8090) == 4242
    assert calls and calls[0][:2] == ["lsof", "-nP"], calls


def test_darwin_service_process_running_uses_psutil_ownership():
    base = "/Users/tester/Applications/Slate"
    rows = [
        (11, "python3", "python3 -u slate.py", "/opt/foreign/python3"),
        (12, "python3", base + "/monitor/slate.py", base + "/runtime/python/bin/python3"),
        (13, "llama-server", base + "/bin/llama-server", base + "/bin/llama-server"),
    ]
    with patched(PLATFORM="darwin", BASE=Path(base), posix_processes=lambda: rows):
        assert tray._service_process_running("slate") is True
        assert tray._service_process_running("llama") is True
    with patched(PLATFORM="darwin", BASE=Path(base),
                 posix_processes=lambda: rows[:1]):
        assert tray._service_process_running("slate") is False
        assert tray._service_process_running("llama") is False


# ---------------------------------------------------------------- stop / ownership

def test_darwin_stop_service_bootout_then_owned_sigterm():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        _make_panel_plist(home)
        base = "/Users/tester/Applications/Slate"
        launchctl_calls = []
        kills = []

        def fake_launchctl(*args, **kwargs):
            launchctl_calls.append(args)
            return CP(0)

        with patched(PLATFORM="darwin", home_dir=lambda: Path(home), user_uid=lambda: 501,
                     BASE=Path(base),
                     _launchctl=fake_launchctl,
                     pid_by_port=lambda p: 4242,
                     process_info=lambda pid: (
                         "python3", base + "/monitor/slate.py --port 8090",
                         base + "/runtime/python/bin/python3"),
                     kill_pid_tree=lambda pid: kills.append(pid),
                     wait_port=lambda *a, **k: True):
            tray._spawned["slate"] = None
            tray.stop_service("slate")
            assert launchctl_calls[0][0] == "bootout", launchctl_calls
            assert kills == [4242], kills


def test_darwin_stop_service_foreign_owner_not_killed():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        _make_panel_plist(home)
        kills = []
        with patched(PLATFORM="darwin", home_dir=lambda: Path(home), user_uid=lambda: 501,
                     _launchctl=lambda *a, **k: CP(0),
                     pid_by_port=lambda p: 4242,
                     process_info=lambda pid: ("nginx", "/opt/nginx", "/opt/nginx"),
                     kill_pid_tree=lambda pid: kills.append(pid),
                     wait_port=lambda *a, **k: True):
            tray._spawned["slate"] = None
            tray.stop_service("slate")
            assert kills == [], kills


def test_darwin_stop_engine_signals_owned_llama_and_strata_only():
    base = "/Users/tester/Applications/Slate"
    kills = []
    errors = []

    def fake_pid_by_port(port):
        return 777

    def fake_process_info(pid):
        if int(pid) == 777:
            return ("someapp", "/opt/other/someapp --port 8082", "/opt/other/someapp")
        return ("llama-server", base + "/bin/llama-server --port 8082",
                base + "/bin/llama-server")

    rows = [
        (777, "someapp", "/opt/other/someapp --port 8082", "/opt/other/someapp"),
        (888, "llama-server", base + "/bin/llama-server --port 8082",
         base + "/bin/llama-server"),
        (999, "strata", base + "/tools/strata/bin/strata --port 8081",
         base + "/tools/strata/bin/strata"),
        (1000, "llama-server", "/opt/foreign/llama-server", "/opt/foreign/llama-server"),
        (os.getpid(), "python", "pytest", sys.executable),
    ]
    logging_stub = type("L", (), {
        "info": staticmethod(lambda *a, **k: None),
        "error": staticmethod(lambda *a, **k: errors.append(a)),
        "exception": staticmethod(lambda *a, **k: None)})
    with patched(PLATFORM="darwin", BASE=Path(base), logging=logging_stub,
                 pid_by_port=fake_pid_by_port, process_info=fake_process_info,
                 posix_processes=lambda: rows,
                 kill_pid_tree=lambda pid: kills.append(pid),
                 wait_port=lambda *a, **k: True):
        tray.stop_engine()
    assert sorted(kills) == [888, 999], kills
    assert all(pid not in (777, 1000) for pid in kills), kills
    assert errors and "чужим" in str(errors[0]), errors


def test_darwin_is_own_owner_psutil_paths_and_python_path():
    base = "/Users/tester/Applications/Slate"
    with tempfile.TemporaryDirectory(prefix="slate-mac-own-") as tmp:
        root = _base_home(tmp)
        (root / "monitor").mkdir(parents=True)
        (root / "monitor" / "slate.py").write_text("# fake", encoding="utf-8")
        pydir = root / "runtime" / "python" / "bin"
        pydir.mkdir(parents=True)
        (root / "python.path").write_text(str(pydir / "python3") + "\n",
                                         encoding="utf-8")
        norm = str(root).replace("\\", "/")
        with patched(PLATFORM="darwin", BASE=root,
                     process_info=lambda pid: (
                         "llama-server", norm + "/bin/llama-server",
                         norm + "/bin/llama-server")):
            assert tray.is_own_owner(1, "engine") is True
            tray.process_info = lambda pid: ("llama-server", "/opt/foreign/llama-server",
                                             "/opt/foreign/llama-server")
            assert tray.is_own_owner(2, "engine") is False
        with patched(PLATFORM="darwin", BASE=root,
                     process_info=lambda pid: (
                         "python3", norm + "/monitor/slate.py --port 8090",
                         norm + "/runtime/python/bin/python3")):
            assert tray.is_own_owner(3, "slate") is True
        # относительный `python3 -u slate.py` из monitor: интерпретатор из python.path
        with patched(PLATFORM="darwin", BASE=root,
                     process_info=lambda pid: (
                         "python3", '"%s" -u slate.py --port 8090' % (pydir / "python3"),
                         "")):
            assert tray.is_own_owner(4, "slate") is True
        with patched(PLATFORM="darwin", BASE=root,
                     process_info=lambda pid: (
                         "python3", '"/opt/other/python3" -u slate.py', "")):
            assert tray.is_own_owner(5, "slate") is False


def test_darwin_terminate_posix_sigterm_then_sigkill():
    signals = []
    with patched(PLATFORM="darwin",
                 _signal_pid=lambda pid, sig: signals.append((pid, sig)),
                 _pid_alive=lambda pid: True):
        tray._terminate_posix(999, timeout=0)
    assert signals == [(999, tray.SIGTERM), (999, tray.SIGKILL)], signals


def test_darwin_kill_pid_tree_uses_sigterm_not_taskkill():
    calls = []
    with patched(PLATFORM="darwin", _terminate_posix=lambda pid: calls.append(pid),
                 subprocess=subprocess_stub(run=Boom("taskkill"))):
        tray.kill_pid_tree(777)
    assert calls == [777], calls


# ---------------------------------------------------------------- autostart plist

def test_darwin_autostart_toggle_edits_run_at_load():
    with tempfile.TemporaryDirectory(prefix="slate-mac-home-") as home:
        with patched(PLATFORM="darwin", home_dir=lambda: Path(home)):
            path = tray.tray_agent_path()
            assert path.name == "org.slate.tray.plist"
            assert not path.exists()
            assert tray.autostart_enabled() is False
            # выключение при отсутствующем plist ничего не создаёт
            tray.set_autostart(False)
            assert not path.exists()

            tray.set_autostart(True)
            data = plistlib.loads(path.read_bytes())
            assert data["Label"] == "org.slate.tray", data
            assert data["RunAtLoad"] is True, data
            assert data["KeepAlive"] is False, data
            assert data["ProgramArguments"][-1].endswith("llama-tray.py"), data
            assert data["EnvironmentVariables"]["SLATE_HOME"] == str(tray.BASE)
            assert tray.autostart_enabled() is True

            # выключение правит RunAtLoad, а не удаляет plist и чужие ключи
            data["Custom"] = "keep-me"
            path.write_bytes(plistlib.dumps(data))
            tray.set_autostart(False)
            data2 = plistlib.loads(path.read_bytes())
            assert data2["RunAtLoad"] is False, data2
            assert data2["Custom"] == "keep-me", data2
            assert path.exists()
            assert tray.autostart_enabled() is False


def test_windows_autostart_still_vbs():
    with tempfile.TemporaryDirectory(prefix="slate-win-autostart-") as tmp:
        vbs = Path(tmp) / "Startup" / "llama-tray.vbs"
        with patched(PLATFORM="nt", startup_vbs_path=lambda: vbs):
            assert tray.autostart_enabled() is False
            tray.set_autostart(True)
            text = vbs.read_text(encoding="utf-8")
            assert "CreateObject" in text and "llama-tray.py" in text, text
            assert tray.autostart_enabled() is True
            tray.set_autostart(False)
            assert not vbs.exists()


# ---------------------------------------------------------------- headless/UI

def test_darwin_cli_headless_without_pystray():
    started = []
    shown = []
    with patched(PLATFORM="darwin", pystray=None,
                 show_error=lambda text: shown.append(text),
                 start_stack=lambda: started.append(True) or True):
        assert tray.main(["--start-stack"]) == 0
        assert started == [True] and shown == []
        assert tray.main([]) == 2
        assert shown and "pyobjc" in shown[0], shown
        assert "pyobjc-framework-Cocoa" in shown[0]


def test_darwin_icon_template_png_and_missing_pil():
    if tray.Image is None:
        print("SKIP icons: Pillow not installed")
        return
    with tempfile.TemporaryDirectory(prefix="slate-mac-icon-") as tmp:
        png = Path(tmp) / "tray-icon.png"
        tray.Image.new("RGBA", (44, 44), (0, 0, 0, 0)).save(png)
        with patched(PLATFORM="darwin", TRAY_ICON_PNG=png):
            img = tray.make_icon_image("ok")
            assert img.size == (44, 44), img.size
            assert img.mode == "RGBA", img.mode
        with patched(PLATFORM="darwin", TRAY_ICON_PNG=Path(tmp) / "absent.png"):
            assert tray.make_icon_image("down").size == (44, 44)
    with patched(Image=None):
        assert tray.icon_image("ok") is None


def test_darwin_status_shows_ownership():
    base = "/Users/tester/Applications/Slate"

    def fake_port_open(port, timeout=0.4):
        return port == 8090

    with patched(PLATFORM="darwin", BASE=Path(base),
                 port_open=fake_port_open,
                 pid_by_port=lambda p: 4242,
                 process_info=lambda pid: (
                     "python3", base + "/monitor/slate.py", base + "/runtime/python/bin/python3")):
        tip = tray.tooltip_text()
        menu = tray.status_menu_text()
    assert "own 4242" in tip, tip
    assert "own 4242" in menu, menu
    assert "foreign" not in tip, tip


def test_windows_start_service_never_touches_launchctl():
    with tempfile.TemporaryDirectory(prefix="slate-win-bat-") as tmp:
        bat = Path(tmp) / "slate-run.bat"
        bat.write_text("@echo off\n", encoding="utf-8")
        pops = []
        with patched(PLATFORM="nt",
                     SERVICES={"slate": {"port": 8090, "bat": bat, "cwd": Path(tmp)}},
                     port_open=lambda p, timeout=0.4: False,
                     _service_process_running=lambda name: False,
                     launchd_start_panel=Boom("launchd_start_panel"),
                     subprocess=subprocess_stub(
                         popen=_fake_popen(pops, pid=1234))):
            assert tray.start_service("slate") is True
            assert len(pops) == 1
            assert pops[0][0][0] == ["cmd.exe", "/c", str(bat)], pops[0][0]


# ---------------------------------------------------------------- structural

def test_install_command_has_with_tray_flag_and_launchagent():
    text = (ROOT / "installer" / "mac" / "install.command").read_text(encoding="utf-8")
    for token in ("--with-tray", "WITH_TRAY", "org.slate.tray", "TRAY_AGENT",
                  "RunAtLoad", "llama-tray.py", "tray-icon.png", "make-icon.py",
                  "import pystray, PIL, psutil, objc, Cocoa, Quartz",
                  "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz",
                  "Pillow psutil", "plutil -lint", "launchctl load -w"):
        assert token in text, "install.command: нет " + token
    # трей не ставится без флага
    flag_at = text.index("--with-tray) WITH_TRAY=1")
    tray_block = text.index('if [ "$WITH_TRAY" -eq 1 ]')
    assert flag_at < tray_block


def test_tray_launchagent_heredoc_is_valid_plist():
    text = (ROOT / "installer" / "mac" / "install.command").read_text(encoding="utf-8")
    marker = 'cat > "$TRAY_AGENT" <<EOF'
    assert marker in text
    body = text.split(marker, 1)[1].split("\nEOF", 1)[0].lstrip("\n")
    home = "/Users/tester/Applications/Slate"
    rendered = (body.replace("$TRAY_LABEL", "org.slate.tray")
                    .replace("$ESC_PY", home + "/runtime/python/bin/python3")
                    .replace("$ESC_HOME", home))
    data = plistlib.loads(rendered.encode("utf-8"))
    assert data["Label"] == "org.slate.tray", data
    assert data["RunAtLoad"] is True, data
    assert data["KeepAlive"] is False, data
    assert data["ProgramArguments"] == [home + "/runtime/python/bin/python3",
                                        home + "/llama-tray.py"], data
    assert data["EnvironmentVariables"]["SLATE_HOME"] == home, data
    assert data["StandardOutPath"].startswith(home + "/logs/"), data


def test_uninstall_command_removes_tray_agent_and_code():
    text = (ROOT / "installer" / "mac" / "uninstall.command").read_text(encoding="utf-8")
    for token in ("org.slate.tray", "TRAY_AGENT", "TRAY_LABEL",
                  "llama-tray.py", "tray-icon.png"):
        assert token in text, "uninstall.command: нет " + token
    assert 'rm -f "$TRAY_AGENT"' in text
    # агент трея снимается в секции автозапуска, до ветки --remove-data
    assert text.index('rm -f "$TRAY_AGENT"') < text.index("# --- 2.")


def test_mac_readme_documents_tray_deps_and_limits():
    text = (ROOT / "installer" / "mac" / "README.md").read_text(encoding="utf-8")
    for token in ("14d", "--with-tray", "org.slate.tray", "pystray",
                  "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz", "Pillow",
                  "pip install", "launchctl", "psutil", "SIGTERM",
                  "headless", "RunAtLoad"):
        assert token in text, "README mac: нет " + token


def test_build_dmg_stages_tray_payload():
    text = (ROOT / "installer" / "mac" / "build-dmg.sh").read_text(encoding="utf-8")
    assert "installer/payload/llama-tray.py" in text
    assert "installer/mac/make-icon.py" in text
    assert "llama-tray.py installer/make-icon.py" in text


def test_make_icon_script_generates_template_png():
    script = ROOT / "installer" / "mac" / "make-icon.py"
    text = script.read_text(encoding="utf-8")
    for token in ("Pillow", "template", "template.png", "--out"):
        assert token in text, "make-icon.py: нет " + token
    if tray.Image is None:
        print("SKIP make-icon run: Pillow not installed")
        return
    with tempfile.TemporaryDirectory(prefix="slate-mac-makeicon-") as tmp:
        out = Path(tmp) / "icon.png"
        cp = subprocess.run([sys.executable, str(script), "--out", str(out),
                             "--size", "44"], capture_output=True, text=True,
                            timeout=60)
        assert cp.returncode == 0, cp.stdout + cp.stderr
        assert out.is_file(), out
        from PIL import Image
        with Image.open(out) as img:
            assert img.size == (44, 44), img.size
            assert img.mode == "RGBA", img.mode


def test_tray_payload_mirror_byte_identical():
    root = (ROOT / "llama-tray.py").read_bytes()
    payload = (ROOT / "installer" / "payload" / "llama-tray.py").read_bytes()
    assert root == payload, "llama-tray.py: payload-копия разошлась с корнем"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("TRAY MACOS TESTS OK")