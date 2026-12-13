"""Модуль провайдера Strata: фейковый exe, статус/ключ, конфиг."""
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate_provider as provider  # noqa: E402


def test_fake_exe_status_and_key():
    p = pathlib.Path("fake-strata.py")
    p.write_text(
        "import json,sys\n"
        "a=sys.argv[1:]\n"
        "if '--status' in a: print(json.dumps({'running':True,'model':'Qwen4-35B-A3B-Compact','port':8081}))\n"
        "elif '--stop' in a: print('{}')\n"
        "elif '--show-key' in a: print('sk-test')\n",
        encoding="utf-8")
    try:
        prov = provider.Provider(exe=sys.executable, args_prefix=[str(p)])
        st = prov.status()
        assert st["running"] is True and st["model"].startswith("Qwen4"), st
        assert prov.show_key() == "sk-test", prov.show_key()
    finally:
        p.unlink()


def test_status_without_exe_raises():
    prov = provider.Provider(cfg={})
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


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
