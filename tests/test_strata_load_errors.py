# tests/test_strata_load_errors.py
"""Strata: чистые JSON-ошибки вместо падения запроса (Task 3, A4/C14).

Регрессии:
- Provider.start() с пустым exe делал Popen(["", ...]) -> OSError WinError 87,
  а load_model() не ловил исключение - HTTP-запрос умирал.
- Проверка `same` сравнивала и basename: другой файл с тем же именем в другой
  папке ложно считался «уже загруженным».
- _strata_args_for_model() не убирал склеенную форму --model=path.
Все процессы Strata в тестах фейковые: Provider подменяется, реальных запусков нет.
"""
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_provider as provider  # noqa: E402

NO_EXE_MSG = "strata.exe не найден — укажите путь в настройки"


def _make_model(name="Model.strata", subdir="dirA"):
    tmp = tempfile.mkdtemp(prefix="slate-strata-")
    d = os.path.join(tmp, subdir)
    os.makedirs(d)
    path = os.path.join(d, name)
    with open(path, "wb") as fh:
        fh.write(b"strata-dummy")
    return path


def _fake_provider_module(running=False, status_model="", start_error=None,
                          stop_error=None, status_error=None, start_ok=True):
    """Фейковый модуль slate_provider: Provider без subprocess/Popen."""
    calls = {"start": [], "stop": 0, "wait": []}

    class FakeProvider:
        def __init__(self, cfg=None, **kw):
            self.cfg = cfg or {}
            self._up = bool(running)

        def status(self, timeout=20):
            if status_error is not None:
                raise status_error
            return {"running": self._up, "model": status_model, "port": 8081, "raw": {}}

        def health(self):
            return self._up

        def stop(self):
            calls["stop"] += 1
            if stop_error is not None:
                raise stop_error
            self._up = False
            return True

        def start(self, model=None, wait_seconds=None):
            calls["start"].append(model)
            calls["wait"].append(wait_seconds)
            if start_error is not None:
                raise start_error
            self._up = True
            return start_ok

    return types.SimpleNamespace(Provider=FakeProvider), calls


def _load_with_fake(path, fake_mod):
    """load_model(strata) с подменёнными Provider, _stop_llama_runtime, _set_provider_cfg."""
    orig = (slate.provider, slate._stop_llama_runtime, slate._set_provider_cfg, slate.PROVIDER_CFG)
    slate.provider = fake_mod
    slate._stop_llama_runtime = lambda: {"stopped": False, "mode": None}

    def fake_set_cfg(name, patch=None):
        cfg = dict(slate.PROVIDER_CFG)
        cfg.update(patch or {})
        cfg["provider"] = name
        slate.PROVIDER_CFG = cfg
        return cfg

    slate._set_provider_cfg = fake_set_cfg
    try:
        return slate.load_model(path, confirm=True)
    finally:
        (slate.provider, slate._stop_llama_runtime,
         slate._set_provider_cfg, slate.PROVIDER_CFG) = orig


def _stop_strata_with_fake(fake_mod):
    orig = slate.provider
    slate.provider = fake_mod
    try:
        return slate._stop_strata_runtime()
    finally:
        slate.provider = orig


def test_provider_start_without_exe_raises_runtime_error():
    prov = provider.Provider(cfg={}, exe="")

    def boom(*a, **k):
        raise AssertionError("Popen не должен вызываться при пустом exe")

    orig_popen = provider.subprocess.Popen
    provider.subprocess.Popen = boom
    try:
        try:
            prov.start(model="C:/m/Model.strata")
        except RuntimeError as e:
            assert str(e) == NO_EXE_MSG, str(e)
        else:
            raise AssertionError("ожидалась RuntimeError до Popen")
    finally:
        provider.subprocess.Popen = orig_popen


def test_load_model_strata_missing_exe_clean_error():
    path = _make_model()
    mod, calls = _fake_provider_module(start_error=RuntimeError(NO_EXE_MSG))
    res = _load_with_fake(path, mod)
    assert res["ok"] is False and res["status"] == "failed", res
    assert res["engine"] == "strata", res
    assert "не найден" in res["error"], res
    assert calls["start"] == [os.path.normpath(path)], calls


def test_load_model_strata_start_oserror_clean_error():
    path = _make_model()
    mod, calls = _fake_provider_module(start_error=OSError(87, "The parameter is incorrect"))
    res = _load_with_fake(path, mod)
    assert res["ok"] is False and res["status"] == "failed", res
    assert res.get("error"), res


def test_load_model_strata_stop_error_clean_error():
    path = _make_model()
    other = os.path.join(os.path.dirname(os.path.dirname(path)), "dirB", "Old.strata")
    mod, calls = _fake_provider_module(running=True, status_model=other,
                                       stop_error=RuntimeError(NO_EXE_MSG))
    res = _load_with_fake(path, mod)
    assert res["ok"] is False and res["status"] == "failed", res
    assert "не найден" in res["error"], res
    assert calls["stop"] == 1 and calls["start"] == [], calls


def test_load_model_strata_uses_long_wait_budget():
    """Первый запуск скачивает движок Strata (сотни МБ) — 90 с мало."""
    path = _make_model()
    mod, calls = _fake_provider_module()
    res = _load_with_fake(path, mod)
    assert res["ok"] is True and res["status"] == "loaded", res
    assert calls["wait"] == [300], calls


def test_strata_args_strips_attached_model_form():
    orig = slate.PROVIDER_CFG
    slate.PROVIDER_CFG = dict(orig)
    slate.PROVIDER_CFG["strata_args"] = ["--model=old.strata", "--port", "8081"]
    try:
        out = slate._strata_args_for_model("C:/m/new.strata")
    finally:
        slate.PROVIDER_CFG = orig
    assert out == ["--model-path", "C:/m/new.strata", "--port", "8081"], out


def test_strata_args_strips_model_case_and_mixed_forms():
    orig = slate.PROVIDER_CFG
    slate.PROVIDER_CFG = dict(orig)
    slate.PROVIDER_CFG["strata_args"] = ["--MODEL=old.strata", "--model", "third.strata",
                                         "--Model=x.strata", "--port", "8081"]
    try:
        out = slate._strata_args_for_model("C:/m/new.strata")
    finally:
        slate.PROVIDER_CFG = orig
    assert out == ["--model-path", "C:/m/new.strata", "--port", "8081"], out


def test_load_model_strata_same_full_path_case_insensitive():
    path = _make_model()
    mod, calls = _fake_provider_module(running=True, status_model=path.upper())
    res = _load_with_fake(path, mod)
    assert res["ok"] is True and res["status"] == "already-loaded", res
    assert res.get("already") is True, res
    assert calls["start"] == [] and calls["stop"] == 0, calls


def test_load_model_strata_other_dir_same_basename_not_already():
    path = _make_model(subdir="dirA")
    other = os.path.join(os.path.dirname(os.path.dirname(path)), "dirB", "Model.strata")
    mod, calls = _fake_provider_module(running=True, status_model=other)
    res = _load_with_fake(path, mod)
    assert res.get("already") is not True, res
    assert res["ok"] is True and res["status"] == "loaded", res
    assert calls["stop"] == 1, calls
    assert calls["start"] == [os.path.normpath(path)], calls


def test_load_model_strata_bare_name_status_matches_basename():
    # CLI иногда возвращает только имя модели без пути - basename допустим.
    path = _make_model()
    mod, calls = _fake_provider_module(running=True, status_model=os.path.basename(path))
    res = _load_with_fake(path, mod)
    assert res["ok"] is True and res["status"] == "already-loaded", res
    assert calls["start"] == [] and calls["stop"] == 0, calls


def test_stop_strata_runtime_stop_error_clean():
    mod, calls = _fake_provider_module(running=True, status_model="M.strata",
                                       stop_error=RuntimeError(NO_EXE_MSG))
    res = _stop_strata_with_fake(mod)
    assert res["stopped"] is False, res
    assert res.get("error"), res
    assert calls["stop"] == 1, calls


def test_stop_strata_runtime_ok():
    mod, calls = _fake_provider_module(running=True, status_model="M.strata")
    res = _stop_strata_with_fake(mod)
    assert res["stopped"] is True and res["running"] is True, res
    assert calls["stop"] == 1, calls


def test_stop_strata_runtime_no_exe_not_running():
    mod, calls = _fake_provider_module(status_error=RuntimeError(NO_EXE_MSG))
    res = _stop_strata_with_fake(mod)
    assert res == {"stopped": False, "running": False}, res
    assert calls["stop"] == 0, calls


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
