# tests/test_port_defaults.py
"""Task 8e: дефолты портов согласованы (Slate 8090, движок 8082).

Регрессии аудита: install.ps1/uninstall.ps1 дефолтили SlatePort 8080 (против
8090 везде), uninstall -StopStack ждал не тот порт; slate_setup/slate_bench
валидировали/останавливали литерал 8082 при сдвинутом порте движка.
Схема slate_settings (UPSTREAM_PORT_DEFAULT=8082) не меняется.
"""
import importlib
import inspect
import os
import re
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_settings  # noqa: E402
import slate_setup  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _text(p):
    return p.read_text(encoding="utf-8-sig", errors="replace")


def test_install_ps1_default_slate_port_8090():
    t = _text(ROOT / "installer" / "install.ps1")
    assert re.search(r"\[int\]\$SlatePort\s*=\s*8090", t), "install.ps1: дефолт SlatePort не 8090"
    assert not re.search(r"SlatePort\s*=\s*8080", t), "install.ps1: остался дефолт 8080"
    assert "по умолчанию 8080" not in t and "-SlatePort 8080" not in t, \
        "install.ps1: документация всё ещё обещает 8080"
    assert re.search(r"\[int\]\$EnginePort\s*=\s*8082", t), "install.ps1: дефолт EnginePort не 8082"


def test_uninstall_ps1_default_slate_port_8090():
    for rel in ("installer/uninstall.ps1", "installer/payload/uninstall.ps1"):
        t = _text(ROOT / rel)
        assert re.search(r"\[int\]\$SlatePort\s*=\s*8090", t), f"{rel}: дефолт SlatePort не 8090"
        assert not re.search(r"SlatePort\s*=\s*8080", t), f"{rel}: остался дефолт 8080"
        assert "(:8080)" not in t, f"{rel}: документация всё ещё про :8080"


def test_install_ps1_exports_engine_port_for_setup():
    """сдвинутый порт движка доезжает до slate_setup/slate_bench через LLAMA_ENGINE_PORT."""
    t = _text(ROOT / "installer" / "install.ps1")
    m = re.search(r"\$env:LLAMA_ENGINE_PORT\s*=\s*\"?\$engine", t)
    assert m, "install.ps1: не выставляет LLAMA_ENGINE_PORT для шага подбора/замера"
    assert t.index("LLAMA_ENGINE_PORT") < t.index("Invoke-ModelSetup $py.Path"), \
        "LLAMA_ENGINE_PORT должен выставляться до запуска подбора модели"


def test_configured_upstream_port():
    orig = os.environ.get("LLAMA_ENGINE_PORT")
    os.environ.pop("LLAMA_ENGINE_PORT", None)
    try:
        assert slate_settings.configured_upstream_port() == 8082
        assert slate_settings.configured_upstream_port({"port": "8085"}) == 8085
        os.environ["LLAMA_ENGINE_PORT"] = "8099"
        assert slate_settings.configured_upstream_port({"port": "8085"}) == 8099  # env важнее
        os.environ["LLAMA_ENGINE_PORT"] = "abc"
        assert slate_settings.configured_upstream_port({"port": "8085"}) == 8085
        os.environ["LLAMA_ENGINE_PORT"] = "0"
        assert slate_settings.configured_upstream_port() == 8082
    finally:
        if orig is None:
            os.environ.pop("LLAMA_ENGINE_PORT", None)
        else:
            os.environ["LLAMA_ENGINE_PORT"] = orig


def test_setup_uses_configured_port_not_literal():
    for fn in (slate_setup.plan, slate_setup.write_from_bench):
        src = inspect.getsource(fn)
        assert "configured_upstream_port" in src, f"{fn.__name__}: не читает настроенный порт"
        assert not re.search(r"validate\(\s*values\s*,\s*8082", src), \
            f"{fn.__name__}: остался литерал 8082 в validate"
    # схема не редизайнится: дефолт validate по-прежнему UPSTREAM_PORT_DEFAULT
    assert slate_settings.UPSTREAM_PORT_DEFAULT == 8082
    sig = inspect.signature(slate_settings.validate)
    assert sig.parameters["upstream_port"].default == slate_settings.UPSTREAM_PORT_DEFAULT


def test_bench_prod_port_reads_env():
    import slate_bench
    orig = os.environ.get("LLAMA_ENGINE_PORT")
    try:
        os.environ["LLAMA_ENGINE_PORT"] = "8085"
        importlib.reload(slate_bench)
        assert slate_bench.PROD_PORT == 8085, slate_bench.PROD_PORT
        os.environ.pop("LLAMA_ENGINE_PORT", None)
        importlib.reload(slate_bench)
        assert slate_bench.PROD_PORT == 8082, slate_bench.PROD_PORT
    finally:
        if orig is None:
            os.environ.pop("LLAMA_ENGINE_PORT", None)
        else:
            os.environ["LLAMA_ENGINE_PORT"] = orig
        importlib.reload(slate_bench)


def test_bench_engine_pids_default_port_fallback():
    """llama-server без --port слушает свой дефолт 8082, а не сдвинутый PROD_PORT."""
    import slate_bench
    fake = types.ModuleType("psutil")
    rows = [
        types.SimpleNamespace(pid=11, info={"name": "llama-server.exe",
                                            "cmdline": ["llama-server.exe", "--model", "x"]}),
        types.SimpleNamespace(pid=12, info={"name": "llama-server.exe",
                                            "cmdline": ["llama-server.exe", "--port", "8085"]}),
    ]
    fake.process_iter = lambda attrs: iter(rows)
    orig = sys.modules.get("psutil")
    sys.modules["psutil"] = fake
    try:
        assert slate_bench.engine_pids(8082) == [11], slate_bench.engine_pids(8082)
        assert slate_bench.engine_pids(8085) == [12], slate_bench.engine_pids(8085)
    finally:
        if orig is None:
            sys.modules.pop("psutil", None)
        else:
            sys.modules["psutil"] = orig


def test_install_ps1_parses_as_powershell():
    import subprocess
    ps = ("$t=$null;$e=$null;"
          "[void][System.Management.Automation.Language.Parser]::ParseFile("
          "'" + str(ROOT / "installer" / "install.ps1") + "',[ref]$t,[ref]$e);"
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
