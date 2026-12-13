# tests/test_psutil_guard.py
"""Task 8d: psutil отсутствует — деградация, а не падение.

Регрессии аудита: restart_engine (terminate) и slate_setup.measure_profile
импортировали psutil без защиты; stop_engine молча no-op'ил без psutil.
psutil подменяется фейком/блокируется; taskkill/subprocess записываются,
реальных остановок процессов нет.
"""
import builtins
import contextlib
import inspect
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_setup  # noqa: E402


@contextlib.contextmanager
def _no_module(*names):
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


def test_terminate_pid_without_psutil_uses_taskkill():
    calls = []

    class CP:
        returncode = 0

    def fake_run(argv, **kw):
        calls.append(argv)
        return CP()

    orig_run = slate.subprocess.run
    slate.subprocess.run = fake_run
    try:
        with _no_module("psutil"):
            via = slate._terminate_pid(4242)
        assert via == "taskkill", via
        assert calls == [["taskkill", "/PID", "4242", "/T", "/F"]], calls
    finally:
        slate.subprocess.run = orig_run


def test_terminate_pid_with_psutil_terminates():
    fake = types.ModuleType("psutil")
    procs = {}

    class NoSuchProcess(Exception):
        pass

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid
            self.calls = []

        def terminate(self):
            self.calls.append("terminate")

        def wait(self, timeout=None):
            self.calls.append("wait")

        def kill(self):
            self.calls.append("kill")

    def Process(pid):
        p = FakeProc(pid)
        procs[pid] = p
        return p

    fake.Process = Process
    fake.NoSuchProcess = NoSuchProcess
    orig = sys.modules.get("psutil")
    sys.modules["psutil"] = fake

    def no_run(*a, **k):
        raise AssertionError("taskkill не нужен при живом psutil")

    orig_run = slate.subprocess.run
    slate.subprocess.run = no_run
    try:
        via = slate._terminate_pid(4242)
        assert via == "psutil", via
        assert procs[4242].calls == ["terminate", "wait"], procs[4242].calls
    finally:
        slate.subprocess.run = orig_run
        if orig is None:
            sys.modules.pop("psutil", None)
        else:
            sys.modules["psutil"] = orig


def test_terminate_pid_gone_process_no_taskkill():
    fake = types.ModuleType("psutil")

    class NoSuchProcess(Exception):
        pass

    def Process(pid):
        raise NoSuchProcess(pid)

    fake.Process = Process
    fake.NoSuchProcess = NoSuchProcess
    orig = sys.modules.get("psutil")
    sys.modules["psutil"] = fake

    def no_run(*a, **k):
        raise AssertionError("процесс уже мёртв - taskkill не нужен")

    orig_run = slate.subprocess.run
    slate.subprocess.run = no_run
    try:
        assert slate._terminate_pid(4242) == "gone"
    finally:
        slate.subprocess.run = orig_run
        if orig is None:
            sys.modules.pop("psutil", None)
        else:
            sys.modules["psutil"] = orig


def test_restart_engine_uses_guarded_terminate():
    src = inspect.getsource(slate.restart_engine)
    assert "_terminate_pid" in src, "restart_engine не использует защищённый terminate"
    assert "import psutil" not in src, "restart_engine: незащищённый import psutil"


def test_stop_engine_without_psutil_visible_warning():
    orig_app = slate.APP
    slate.APP = {"conf": {"upstream_port": 8082}}
    try:
        with _no_module("psutil"):
            plan = slate.stop_engine()
        assert plan["stopped"] is False and plan["pids"] == [], plan
        assert "psutil недоступен" in plan.get("warning", ""), plan
    finally:
        slate.APP = orig_app


def test_measure_profile_without_psutil_degrades_with_note():
    orig_cpu = slate_setup._cpu_name
    slate_setup._cpu_name = lambda: ""
    try:
        with tempfile.TemporaryDirectory(prefix="slate-psutil-") as tmp:
            with _no_module("psutil", "pynvml"):
                prof = slate_setup.measure_profile(tmp)
        assert prof["cpu_logical"] == 0 and prof["ram_bytes"] == 0.0, prof
        assert "psutil" in prof.get("note", ""), prof
        assert prof["gpus"] == [] and prof["engine_running"] is False, prof
    finally:
        slate_setup._cpu_name = orig_cpu


def test_measure_profile_with_psutil_normal():
    orig_cpu = slate_setup._cpu_name
    slate_setup._cpu_name = lambda: ""
    try:
        with tempfile.TemporaryDirectory(prefix="slate-psutil-") as tmp:
            prof = slate_setup.measure_profile(tmp)
        assert prof["ram_bytes"] > 0 and prof["cpu_logical"] > 0, prof
        assert not prof.get("note"), prof
    finally:
        slate_setup._cpu_name = orig_cpu


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
