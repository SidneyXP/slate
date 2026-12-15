# tests/test_platform.py
"""Task 14a: платформенная абстракция Slate (Windows / macOS / Linux).

Проверяем без сети и без реальных процессов:
- имена exe/точек входа: llama-server[.exe], bin/strata[.cmd] — обе формы
  принимаются, bin/ главнее корня, расширение решает платформа;
- CUDA-строка — только Windows; на darwin/linux вместо неё строка-примечание
  Metal/CPU, установки по ней нет, гейт движка (engine_job_running) не меняется;
- пути HOME: macOS — тот же bin/, runtime/python/bin/python3;
- process management: taskkill только на nt; POSIX — SIGTERM с эскалацией в
  SIGKILL (пути инъектируются, настоящие процессы не трогаем);
- creationflags=NO_WINDOW стоит только под guard'ом платформы.
"""
import contextlib
import importlib
import os
import re
import signal
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MON = ROOT / "monitor"
sys.path.insert(0, str(MON))

import slate  # noqa: E402
import slate_components as components  # noqa: E402
import slate_platform  # noqa: E402
import slate_provider as provider  # noqa: E402


@contextlib.contextmanager
def platform(name):
    """Переопределить платформу на время блока (реестр компонентов пересобирается)."""
    components.set_platform(name)
    try:
        yield
    finally:
        components.set_platform("")


@contextlib.contextmanager
def no_module(*names):
    """Блокировать импорт psutil и т.п.: системный fallback без библиотеки."""
    import builtins
    orig = builtins.__import__

    def imp(name, *a, **k):
        if name.split(".")[0] in names:
            raise ImportError("заблокировано тестом: " + name)
        return orig(name, *a, **k)

    builtins.__import__ = imp
    try:
        yield
    finally:
        builtins.__import__ = orig


# ---------------------------------------------------------------- entry/exe

def test_entry_names_accept_both_platforms():
    with tempfile.TemporaryDirectory(prefix="slate-plat-entry-") as tmp:
        root = Path(tmp) / "strata"
        (root / "bin").mkdir(parents=True)
        # mac/linux tar: extensionless bin/strata; Windows terminal: bin/strata.cmd
        with platform("darwin"):
            assert "strata" in provider.entry_names(), provider.entry_names()
            (root / "bin" / "strata").write_bytes(b"#!/bin/sh\n")
            assert provider.find_bundle_entry(str(root)) == str(root / "bin" / "strata")
            (root / "strata.exe").write_bytes(b"stale-root")
            assert provider.find_bundle_entry(str(root)) == str(root / "bin" / "strata"), \
                "bin/ главнее корня"
        (root / "bin" / "strata.cmd").write_bytes(b"@echo off")
        with platform("nt"):
            assert provider.entry_names()[0] == "strata.cmd", provider.entry_names()
            assert provider.find_bundle_entry(str(root)) == str(root / "bin" / "strata.cmd"), \
                "на Windows .cmd главнее extensionless"


def test_find_exe_prefers_bin_and_accepts_extensionless():
    with tempfile.TemporaryDirectory(prefix="slate-plat-exe-") as tmp:
        bin_dir = Path(tmp) / "tools" / "strata" / "bin"
        bin_dir.mkdir(parents=True)
        unix = bin_dir / "strata"
        unix.write_bytes(b"#!/bin/sh\n")
        orig_home = provider.HOME
        provider.HOME = str(tmp)
        try:
            with platform("darwin"):
                assert provider.find_exe({}) == str(unix), provider.find_exe({})
                cmd = bin_dir / "strata.cmd"
                cmd.write_bytes(b"@echo off")
                # на darwin extensionless важнее .cmd
                assert provider.find_exe({}) == str(unix)
            with platform("nt"):
                assert provider.find_exe({}) == str(bin_dir / "strata.cmd")
        finally:
            provider.HOME = orig_home


def test_llama_exe_and_python_paths_per_platform():
    with tempfile.TemporaryDirectory(prefix="slate-plat-paths-") as tmp:
        with platform("nt"):
            assert slate_platform.exe_name("llama-server") == "llama-server.exe"
            assert slate_platform.llama_server_path(tmp) == os.path.join(
                tmp, "bin", "llama-server.exe")
            exe = Path(tmp) / "bin" / "llama-server.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"fake")
            assert components.probe_llama(home=tmp)["exe"] == str(exe)
            assert os.path.join(tmp, "runtime", "python", "python.exe") \
                in components.python_candidates(tmp)
        with platform("darwin"):
            assert slate_platform.exe_name("llama-server") == "llama-server"
            assert slate_platform.llama_server_path(tmp) == os.path.join(
                tmp, "bin", "llama-server")
            exe = Path(tmp) / "bin" / "llama-server"
            exe.write_bytes(b"fake")
            got = components.probe_llama(home=tmp)
            assert got["installed"] is True and got["exe"] == str(exe), got
            # python.path не задан -> смотрим runtime/python/bin/python3
            py = Path(tmp) / "runtime" / "python" / "bin" / "python3"
            assert str(py) in components.python_candidates(tmp), \
                components.python_candidates(tmp)


def test_slate_conf_engine_exe_is_platform_aware():
    """slate.CONF.engine_exe берётся из HOME/bin с именем текущей платформы."""
    tmp = Path(tempfile.mkdtemp(prefix="slate-plat-conf-"))
    env_backup = os.environ.get("SLATE_HOME")
    os.environ["SLATE_HOME"] = str(tmp)
    try:
        with platform("darwin"):
            importlib.reload(slate)
            assert slate.CONF["engine_exe"] == os.path.join(str(tmp), "bin", "llama-server")
    finally:
        os.environ.pop("SLATE_HOME", None)
        if env_backup is not None:
            os.environ["SLATE_HOME"] = env_backup
        importlib.reload(slate)           # вернуть Windows-конфиг этому процессу


# ---------------------------------------------------------------- CUDA/реестр

def test_cuda_row_windows_only_and_metal_note_elsewhere():
    with tempfile.TemporaryDirectory(prefix="slate-plat-cuda-") as tmp:
        with platform("nt"):
            rows = {x["id"]: x for x in components.list_components(home=tmp)["components"]}
            assert "cuda" in rows and "cuda" in components.BY_ID, \
                "Windows: CUDA-строка на месте"
            assert components.BY_ID["cuda"]["engine"] is True
            assert "cuda" in components.ENGINE_COMPONENTS
            assert "platform" not in rows

        with platform("darwin"):
            assert "cuda" not in components.BY_ID
            assert "cuda" not in components.COMPONENTS
            assert "cuda" not in components.ENGINE_COMPONENTS
            got = components.list_components(home=tmp)
            ids = [x["id"] for x in got["components"]]
            assert "cuda" not in ids, ids
            note = [x for x in got["components"] if x["id"] == "platform"][0]
            assert note["title"] == "Metal/CPU", note
            assert note["info"] is True and note["installable"] is False, note
            assert note["engine"] is False and note["status"] == "info", note
            assert "Metal" in " ".join(note["notes"]), note["notes"]
            err = components.start_install("cuda", "pinned", home=tmp)
            assert err.get("error") and "Windows" in err["error"], err

        with platform("linux"):
            note = [x for x in components.list_components(home=tmp)["components"]
                    if x["id"] == "platform"][0]
            assert note["title"] == "CPU", note


def test_engine_job_running_ignores_cuda_on_posix():
    with tempfile.TemporaryDirectory(prefix="slate-plat-gate-") as tmp:
        components.JOBS.clear()
        with platform("darwin"):
            job = components._new_job("install", component="cuda", target="pinned")
            try:
                assert components.engine_job_running() is None, \
                    "на macOS установки CUDA нет — гейт движка не срабатывает"
            finally:
                components._set_job(job, status="done", message="done")
                components.JOBS.clear()
            job = components._new_job("install", component="prism", target="pinned")
            try:
                assert components.engine_job_running() is job, \
                    "установка prism по-прежнему блокирует load_model"
            finally:
                components._set_job(job, status="done", message="done")
                components.JOBS.clear()


# ---------------------------------------------------------------- процессы

def test_terminate_pid_posix_sigterm_then_gone():
    signals = []

    with no_module("psutil"):
        via = slate._terminate_pid(4242, platform="darwin",
                                   kill=lambda pid, sig: signals.append(sig),
                                   alive=lambda pid: False)
    assert via == "sigterm", via
    assert signals == [signal.SIGTERM], signals


def test_terminate_posix_escalates_to_sigkill():
    signals = []
    via = slate._terminate_posix(
        4242, kill=lambda pid, sig: signals.append(sig), alive=lambda pid: True,
        wait_s=0.0, sleep=lambda _s: None)
    assert via == "sigkill", via
    assert signals == [signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)], signals


def test_terminate_posix_gone_process_reports_gone():
    def kill(pid, sig):
        raise ProcessLookupError(pid)

    assert slate._terminate_posix(4242, kill=kill, alive=lambda pid: True) == "gone"


def test_terminate_pid_taskkill_only_on_windows():
    """POSIX-ветка не зовёт taskkill; Windows-ветка — зовёт (см. test_psutil_guard)."""
    calls = []

    class CP:
        returncode = 0

    orig_run = slate.subprocess.run
    slate.subprocess.run = lambda argv, **kw: (calls.append(argv), CP())[1]
    try:
        with no_module("psutil"):
            via = slate._terminate_pid(4242, platform="linux",
                                       kill=lambda pid, sig: None,
                                       alive=lambda pid: False)
        assert via == "sigterm", via
        assert calls == [], "на POSIX taskkill не вызывается: %s" % calls
    finally:
        slate.subprocess.run = orig_run


def test_kill_process_tree_posix_uses_sigterm_first():
    calls = []
    orig = provider._posix_kill_group
    orig_alive = provider._pid_alive
    provider._posix_kill_group = lambda pid, sig: (calls.append(sig), True)[1]
    provider._pid_alive = lambda pid: False     # процесс вышел после SIGTERM
    try:
        with platform("darwin"):
            provider._kill_process_tree(4242)
    finally:
        provider._posix_kill_group = orig
        provider._pid_alive = orig_alive
        components.set_platform("")
    assert calls == ["SIGTERM"], calls
    src = (MON / "slate_provider.py").read_text(encoding="utf-8")
    assert "SIGKILL" in src and "POSIX_TERM_WAIT" in src, "нет эскалации SIGTERM->SIGKILL"


def test_creationflags_only_under_platform_guard():
    """creationflags=NO_WINDOW не должен появляться без guard'а nt/Windows."""
    for name in ("slate.py", "slate_provider.py", "slate_components.py"):
        lines = (MON / name).read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "creationflags=" not in line:
                continue
            window = "\n".join(lines[max(0, i - 8):i + 1])
            assert re.search(r'(os\.name\s*==\s*"nt"|platform\s*==\s*"nt"'
                             r'|is_windows\(\))', window), \
                "%s:%d: creationflags без guard'а платформы:\n%s" % (name, i + 1, window)


def test_hardware_cpu_name_macos_and_linux():
    """_cpu_name: sysctl на macOS и /proc/cpuinfo на Linux (без реестра Windows)."""
    import builtins
    import io
    import types
    orig_run = slate.subprocess.run
    orig_cpu = slate.Hardware.__dict__["_cpu_name"]
    try:
        def mac_run(cmd, *a, **kw):
            if cmd and cmd[0] == "sysctl":
                return types.SimpleNamespace(stdout="Apple M2 Pro\n", stderr="", returncode=0)
            raise FileNotFoundError("reg")
        slate.subprocess.run = mac_run
        assert slate.Hardware._cpu_name() == "Apple M2 Pro"

        def fail_run(cmd, *a, **kw):
            raise OSError("not found")
        def fake_open(path, *a, **kw):
            if str(path) == "/proc/cpuinfo":
                return io.StringIO("processor\t: 0\nmodel name\t: Example CPU @ 3.00GHz\n")
            return orig_open(path, *a, **kw)
        slate.subprocess.run = fail_run
        orig_open = builtins.open
        builtins.open = fake_open
        try:
            assert slate.Hardware._cpu_name() == "Example CPU @ 3.00GHz"
        finally:
            builtins.open = orig_open
    finally:
        slate.subprocess.run = orig_run
        slate.Hardware._cpu_name = orig_cpu


def test_hardware_cpu_name_without_nvml():
    """На mac/Linux без NVIDIA static.cpu_name всё равно заполняется (не только NVML-ветка)."""
    hw = object.__new__(slate.Hardware)
    hw.ps = object()                    # psutil доступен
    hw.nv_ok = False
    hw.nv = None
    hw.static = {"gpus": [], "cpu_name": "", "driver": "", "cuda": ""}
    hw.hist = []
    orig_cpu = slate.Hardware.__dict__["_cpu_name"]
    slate.Hardware._cpu_name = staticmethod(lambda: "Test CPU")
    try:
        hw._init_gpus()
    finally:
        slate.Hardware._cpu_name = orig_cpu
    assert hw.static["cpu_name"] == "Test CPU", hw.static


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("PLATFORM TESTS OK")