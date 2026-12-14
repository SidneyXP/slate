# tests/test_strata_launch_flags.py
"""Strata launch: локальные паки — --model-path, неинтерактивный --yes, stdin закрыт.

Стоковый CLI v0.2.30 (launch --help, живой бандл):
- `--model NAME` принимает только tier/имя (Q2_0, Compact, Ultra...);
- локальный файл/папка — только `--model-path PATH` («a folder of shards, or one
  .gguf or one .strata file»), иначе «There is no model called '<path>'»;
- `--yes` — «do not ask questions (for one: whether to download the model on a
  computer with no engine yet)»; без него первый запуск спрашивает интерактивно
  и вешает поток-обработчик, если stdin открыт.
Все запуски фейковые: Popen подменён, реального strata/движка нет.
"""
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_provider as provider  # noqa: E402

DEVNULL = -3


def _fake_popen(store):
    class FakePopen:
        def __init__(self, args, **kw):
            store.append({"argv": list(args), "kwargs": dict(kw)})

    return FakePopen


def _run_start(cfg, model=None, wait_seconds=None):
    """Provider.start() на фейковом Popen; возвращает записанные запуски."""
    store = []
    orig = provider.subprocess
    provider.subprocess = types.SimpleNamespace(Popen=_fake_popen(store),
                                                DEVNULL=DEVNULL)
    try:
        prov = provider.Provider(exe=r"C:\tools\strata\bin\strata.cmd", cfg=cfg)
        prov.health = lambda: True
        if wait_seconds is None:
            prov.start(model=model)
        else:
            prov.start(model=model, wait_seconds=wait_seconds)
    finally:
        provider.subprocess = orig
    assert len(store) == 1, store
    return store[0]["argv"], store[0]["kwargs"]


def _cfg(**patch):
    cfg = {"strata_port": 8081, "strata_args": []}
    cfg.update(patch)
    return cfg


def test_start_local_strata_path_uses_model_path():
    argv, _kw = _run_start(_cfg(), model=r"C:\models\my build.strata")
    assert "--model-path" in argv, argv
    assert argv[argv.index("--model-path") + 1] == r"C:\models\my build.strata", argv
    assert "--model" not in argv, argv
    assert argv.count("--yes") == 1, argv


def test_start_bare_tier_name_uses_model_flag():
    argv, _kw = _run_start(_cfg(), model="Q2_0")
    assert "--model" in argv, argv
    assert "--model-path" not in argv, argv
    assert argv[argv.index("--model") + 1] == "Q2_0", argv


def test_start_gguf_and_existing_dir_are_local_paths():
    folder = tempfile.mkdtemp(prefix="strata-pack-")
    try:
        for model in (r"C:\models\custom.gguf", folder):
            argv, _kw = _run_start(_cfg(), model=model)
            assert "--model-path" in argv, (model, argv)
            assert argv[argv.index("--model-path") + 1] == model, (model, argv)
    finally:
        os.rmdir(folder)


def test_start_yes_injected_once_and_not_duplicated_from_extra():
    argv, _kw = _run_start(_cfg(), model="Compact")
    assert argv.count("--yes") == 1, argv

    argv2, _kw2 = _run_start(_cfg(strata_args=["--yes", "--extra"]), model="Compact")
    assert argv2.count("--yes") == 1, argv2
    assert "--extra" in argv2, argv2

    argv3, _kw3 = _run_start(_cfg(strata_args=["--YES"]), model="Compact")
    assert len([a for a in argv3 if a.lower() == "--yes"]) == 1, argv3


def test_start_popen_stdin_closed_and_vendor_output_logged():
    """stdin закрыт (вопросы не вешают поток), а stdout/stderr — в лог-файл.

    DEVNULL скрывал причину неудачного запуска вендора; logs/strata-launch.out
    (append) делает вывод диагностируемым, не меняя CREATE_NO_WINDOW.
    """
    with tempfile.TemporaryDirectory(prefix="strata-home-") as home:
        store = []

        class LoggingPopen:
            def __init__(self, args, **kw):
                store.append({"argv": list(args), "kwargs": dict(kw)})
                kw["stdout"].write(b"vendor: engine downloading\n")

        orig = provider.subprocess
        orig_home = provider.HOME
        provider.subprocess = types.SimpleNamespace(Popen=LoggingPopen,
                                                    DEVNULL=DEVNULL)
        provider.HOME = home
        try:
            prov = provider.Provider(exe=r"C:\tools\strata\bin\strata.cmd",
                                     cfg=_cfg())
            prov.health = lambda: True
            assert prov.start(model="Q2_0") is True
        finally:
            provider.subprocess = orig
            provider.HOME = orig_home
        kw = store[0]["kwargs"]
        assert kw.get("stdin") == DEVNULL, kw
        out = kw.get("stdout")
        assert out is not None and out is not DEVNULL, kw
        assert out is kw.get("stderr"), "stdout и stderr в один лог-файл"
        assert os.path.basename(getattr(out, "name", "")) == "strata-launch.out", out
        log = provider.launch_log_path(home)
        assert os.path.dirname(log) == os.path.join(home, "logs"), log
        with open(log, "rb") as fh:
            assert b"vendor: engine downloading" in fh.read()


def test_start_passes_wait_budget_to_wait_up():
    seen = []
    store = []
    orig = provider.subprocess
    provider.subprocess = types.SimpleNamespace(Popen=_fake_popen(store),
                                                DEVNULL=DEVNULL)
    try:
        prov = provider.Provider(exe=r"C:\tools\strata\bin\strata.cmd", cfg=_cfg())
        prov.wait_up = lambda seconds=90: seen.append(seconds) or True
        assert prov.start(model="Q2_0", wait_seconds=300) is True
        assert prov.start(model="Q2_0") is True
    finally:
        provider.subprocess = orig
    # явный бюджет первого запуска и стоковый дефолт для остальных проб
    assert seen == [300, 90], seen


def test_start_drops_stale_model_args_from_extra():
    argv, _kw = _run_start(
        _cfg(strata_args=["--model", r"C:\old\old.strata", "--port", "9000"]),
        model=r"C:\new\new.strata")
    assert argv.count("--model-path") == 1, argv
    assert "--model" not in argv, argv
    assert r"C:\old\old.strata" not in argv, argv
    assert r"C:\new\new.strata" in argv, argv
    assert "9000" in argv, argv


def _with_strata_args(stored, target):
    orig = slate.PROVIDER_CFG
    slate.PROVIDER_CFG = dict(orig)
    slate.PROVIDER_CFG["strata_args"] = list(stored)
    try:
        return slate._strata_args_for_model(target)
    finally:
        slate.PROVIDER_CFG = orig


def test_strata_args_strip_both_shapes_of_both_model_flags():
    stored = ["--model", "a.strata", "--MODEL=b.strata",
              "--model-path", "c.strata", "--Model-Path=d.strata",
              "--port", "8081"]
    out = _with_strata_args(stored, r"C:\m\new.strata")
    assert out == ["--model-path", r"C:\m\new.strata", "--port", "8081"], out


def test_strata_args_tier_target_uses_model_flag():
    out = _with_strata_args(["--model-path", "old.strata"], "Q2_0")
    assert out == ["--model", "Q2_0"], out


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")