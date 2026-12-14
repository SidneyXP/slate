"""Модуль провайдера Strata: фейковый exe, статус/ключ, конфиг."""
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate_provider as provider  # noqa: E402


def test_fake_exe_status_and_key():
    with tempfile.TemporaryDirectory(prefix="strata-fake-") as d:
        p = pathlib.Path(d) / "fake-strata.py"
        p.write_text(
            "import json,sys\n"
            "a=sys.argv[1:]\n"
            "if '--status' in a: print(json.dumps({'running':True,'model':'Qwen4-35B-A3B-Compact','port':8081}))\n"
            "elif '--stop' in a: print('{}')\n"
            "elif '--show-key' in a: print('sk-test')\n",
            encoding="utf-8")
        prov = provider.Provider(exe=sys.executable, args_prefix=[str(p)])
        st = prov.status()
        assert st["running"] is True and st["model"].startswith("Qwen4"), st
        assert prov.show_key() == "sk-test", prov.show_key()


def test_status_without_exe_raises():
    # Явный exe="" не зависит от того, установлена ли Strata в этом HOME.
    prov = provider.Provider(cfg={}, exe="")
    try:
        prov.status()
        raise AssertionError("ожидалась RuntimeError")
    except RuntimeError:
        pass


def test_config_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        path = provider.config_path(d)
        provider.save(path, {"provider": "strata", "strata_port": 9090})
        cfg = provider.load(path)
        assert cfg["provider"] == "strata", cfg
        assert cfg["strata_port"] == 9090, cfg
        assert cfg["strata_exe"] == "", cfg
        assert cfg["strata_autostart"] is False, cfg


def test_find_exe_with_explicit_path():
    with tempfile.TemporaryDirectory() as d:
        exe = os.path.join(d, "strata.exe")
        pathlib.Path(exe).write_text("", encoding="utf-8")
        assert provider.find_exe({"strata_exe": exe}) == exe


def test_run_argv_shape_for_cmd_and_exe():
    """Transport: .cmd и .exe идут в argv-списке без shell и без обёртки cmd.exe.

    CreateProcess запускает .cmd через системный cmd.exe сам (проверено на живой
    Windows: rc и аргументы доходят, в т.ч. пути с пробелами), поэтому argv
    стокового CLI не меняется.
    """
    cmd = r"C:\tools\strata\bin\strata.cmd"
    exe = r"C:\tools\strata\strata.exe"

    def fake_run(calls, out):
        def run(args, **kw):
            calls.append(list(args))
            cp = type("CP", (), {})()
            cp.returncode = 0
            cp.stdout = out
            cp.stderr = ""
            return cp
        return run

    calls = []
    prov = provider.Provider(exe=cmd, cfg={"strata_port": 8081},
                             run=fake_run(calls, '{"running": true}'))
    prov.status()
    assert calls == [[cmd, "launch", "--status", "--output", "json"]], calls
    assert not any(os.path.basename(a).lower() in ("cmd.exe", "cmd") for a in calls[0]), calls

    calls2 = []
    prov2 = provider.Provider(exe=exe, cfg={"strata_port": 8081},
                              run=fake_run(calls2, "{}"))
    prov2.stop()
    assert calls2 == [[exe, "launch", "--stop"]], calls2


def test_start_popen_argv_shape_for_cmd_and_exe():
    import types

    calls = []

    class FakePopen:
        def __init__(self, args, **kw):
            calls.append(list(args))

    orig = provider.subprocess
    provider.subprocess = types.SimpleNamespace(Popen=FakePopen, DEVNULL=-3)
    try:
        cmd = r"C:\tools\strata\bin\strata.cmd"
        prov = provider.Provider(exe=cmd, cfg={"strata_port": 8081, "strata_args": []})
        prov.health = lambda: True
        assert prov.start() is True

        exe = r"C:\tools\strata\strata.exe"
        prov2 = provider.Provider(exe=exe,
                                  cfg={"strata_port": 8181, "strata_args": ["--extra"]})
        prov2.health = lambda: True
        assert prov2.start() is True
    finally:
        provider.subprocess = orig
    assert calls == [
        [cmd, "launch", "--no-tui", "--port", "8081", "--yes"],
        [exe, "launch", "--no-tui", "--port", "8181", "--yes", "--extra"],
    ], calls


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
