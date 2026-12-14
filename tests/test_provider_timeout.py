# tests/test_provider_timeout.py
"""Provider._run: timeout не должен вешать панель (живой регресс).

Windows: tools/strata/bin/strata.cmd -> cmd.exe -> бандл-python (внук).
subprocess.run(capture_output=True, timeout=N) по таймауту убивает только
cmd.exe; внук продолжает жить и держит унаследованные пайпы, поэтому
post-kill communicate() ждёт EOF бесконечно -> prov.status(timeout=3) висел
>400 с и load_model не доходил до start. Здесь НАСТОЯЩИЙ, но безвредный .cmd
со спящим внуком: _run обязан (а) вернуться в бюджет, (б) убить дерево,
(в) сохранить частичный вывод, (г) убрать временные файлы.

Реального strata/движка нет: .cmd запускает python -c sleep, порты не трогаются.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_provider as provider  # noqa: E402


def _write_cmd(tmp, name, *lines):
    """Настоящий Windows .cmd (опасные символы не нужны: только вызовы python)."""
    path = os.path.join(tmp, name)
    body = "@echo off\r\n" + "".join(line + "\r\n" for line in lines)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(body)
    return path


def _pid_alive(pid):
    """psutil, без него — tasklist (критерий задания: psutil or tasklist)."""
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        pass
    out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                         capture_output=True, text=True, timeout=15)
    return str(pid) in (out.stdout or "")


def _wait_dead(pid, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if not _pid_alive(pid):
            return True
        time.sleep(0.2)
    return False


class _MkstempSpy:
    """Запоминает пути, созданные provider'ом, чтобы проверить уборку."""

    def __init__(self):
        self.paths = []
        self._orig = None

    def __enter__(self):
        self._orig = tempfile.mkstemp

        def spy(*args, **kwargs):
            fd, path = self._orig(*args, **kwargs)
            self.paths.append(path)
            return fd, path

        tempfile.mkstemp = spy
        return self

    def __exit__(self, *_exc):
        tempfile.mkstemp = self._orig
        return False


def _read_pid(pidfile, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if os.path.exists(pidfile):
            try:
                with open(pidfile, encoding="utf-8") as fh:
                    text = fh.read().strip()
            except OSError:
                text = ""
            if text:
                return int(text)
        time.sleep(0.05)
    return 0


def test_run_timeout_kills_tree_and_returns_within_budget():
    with tempfile.TemporaryDirectory(prefix="strata-hang-") as tmp:
        pidfile = os.path.join(tmp, "grandchild.pid")
        script = os.path.join(tmp, "hang.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("import os, sys, time\n"
                     "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
                     "print('grandchild-started', flush=True)\n"
                     "time.sleep(20)\n")
        cmd = _write_cmd(tmp, "hang.cmd",
                         '"%s" "%s" "%s"' % (sys.executable, script, pidfile))
        prov = provider.Provider(exe=cmd, cfg={})
        box = {}

        def worker():
            started = time.time()
            try:
                prov._run(["launch", "--status", "--output", "json"], timeout=2)
                box["result"] = "returned"
            except BaseException as exc:      # noqa: BLE001 - проверяем тип ниже
                box["exc"] = exc
            box["elapsed"] = time.time() - started

        with _MkstempSpy() as spy:
            th = threading.Thread(target=worker, daemon=True)
            th.start()
            th.join(8.0)
            assert not th.is_alive(), (
                "_run(timeout=2) завис: внук держит пайпы, дерево не убито")
        assert box.get("elapsed", 99) < 6.0, box
        exc = box.get("exc")
        assert isinstance(exc, subprocess.TimeoutExpired), box
        # temp-файлы прочитаны ДО raise: частичный вывод вендора не теряется
        assert "grandchild-started" in (exc.output or ""), exc.output
        # дерево мертво: внук, которого cmd.exe бросил бы жить, убит
        pid = _read_pid(pidfile)
        assert pid, "внук не стартовал — тест не воспроизвёл сценарий"
        assert _wait_dead(pid), "внук жив после timeout: убит только cmd.exe"
        # временные файлы убраны в finally
        assert spy.paths, "вывод не писался во временные файлы"
        left = [p for p in spy.paths if os.path.exists(p)]
        assert not left, left


def test_run_fast_cmd_captures_stdout_stderr_rc_and_cleans_temp():
    with tempfile.TemporaryDirectory(prefix="strata-fast-") as tmp:
        code = ("import sys;print('out-marker');"
                "print('err-marker', file=sys.stderr);sys.exit(3)")
        cmd = _write_cmd(tmp, "fast.cmd",
                         '"%s" -c "%s"' % (sys.executable, code))
        prov = provider.Provider(exe=cmd, cfg={})
        with _MkstempSpy() as spy:
            cp = prov._run(["launch", "--status", "--output", "json"], timeout=20)
        assert cp.returncode == 3, cp
        assert "out-marker" in cp.stdout, cp.stdout
        assert "err-marker" in cp.stderr, cp.stderr
        assert spy.paths, "вывод не писался во временные файлы"
        left = [p for p in spy.paths if os.path.exists(p)]
        assert not left, left


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")