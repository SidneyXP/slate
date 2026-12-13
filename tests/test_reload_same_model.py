# tests/test_reload_same_model.py
"""Повторная загрузка той же модели после остановки движка.

Регрессия: switch_model(та же модель) при остановленном движке возвращал
тупиковую ошибку «нажмите «Запустить»» - этой кнопки в UI больше нет.
Теперь загрузка той же модели сама запускает движок через restart_engine;
если движок уже работает - остаётся быстрый путь already=True без запуска."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_settings as ss  # noqa: E402


def _setup():
    tmp = tempfile.mkdtemp(prefix="slate-reload-")
    models = os.path.join(tmp, "models")
    os.makedirs(models)
    model = os.path.join(models, "SameModel-Q4_K_M.gguf")
    with open(model, "wb") as fh:
        fh.write(b"gguf-dummy")
    bat = os.path.join(tmp, "start-engine.bat")
    with open(bat, "w", encoding="utf-8") as fh:
        fh.write('@echo off\r\n"C:\\llama\\llama-server.exe" --model "%s" '
                 '--threads 8 --ngl 10\r\n' % model.replace("\\", "/"))
    conf = {"start_bat": bat, "models_dir": models,
            "model_settings_file": os.path.join(tmp, "model-settings.json"),
            "settings_file": os.path.join(tmp, "slate.settings.json"),
            "upstream_host": "127.0.0.1", "upstream_port": 18082,
            "engine_exe": r"C:\llama\llama-server.exe"}
    return model, conf


def test_reload_same_model_stopped_starts_engine():
    model, conf = _setup()
    slate.APP["conf"] = conf
    calls = []

    def fake_restart(dry_run=False):
        calls.append(dry_run)
        return {"ok": True, "waited_s": 1}

    orig = (slate.fetch, slate.engine_pids_on, slate.restart_engine)
    slate.fetch = lambda *a, **k: None
    slate.engine_pids_on = lambda port: []
    slate.restart_engine = fake_restart
    try:
        res = slate.switch_model(model)
    finally:
        slate.fetch, slate.engine_pids_on, slate.restart_engine = orig
    assert res["ok"] is True, res
    assert res.get("already") is True, res
    assert calls == [False], calls  # именно restart_engine(dry_run=False)
    assert res.get("start", {}).get("ok") is True, res
    assert "Запустить" not in str(res.get("error") or ""), res


def test_reload_same_model_running_fast_path():
    model, conf = _setup()
    slate.APP["conf"] = conf
    calls = []
    orig = (slate.fetch, slate.engine_pids_on, slate.restart_engine)
    slate.fetch = lambda *a, **k: (200, b"{}")
    slate.engine_pids_on = lambda port: []
    slate.restart_engine = lambda dry_run=False: calls.append(dry_run) or {"ok": True}
    try:
        res = slate.switch_model(model)
    finally:
        slate.fetch, slate.engine_pids_on, slate.restart_engine = orig
    assert res["ok"] is True and res.get("already") is True, res
    assert calls == [], calls  # работающий движок не трогаем


def test_reload_same_model_stopped_start_failure_propagates():
    model, conf = _setup()
    slate.APP["conf"] = conf
    err = "llama-server завершился сразу после запуска (код 1)"
    orig = (slate.fetch, slate.engine_pids_on, slate.restart_engine)
    slate.fetch = lambda *a, **k: None
    slate.engine_pids_on = lambda port: []
    slate.restart_engine = lambda dry_run=False: {"ok": False, "error": err}
    try:
        res = slate.switch_model(model)
    finally:
        slate.fetch, slate.engine_pids_on, slate.restart_engine = orig
    assert res["ok"] is False, res
    assert res.get("already") is True, res
    assert res.get("error") == err, res
    assert "Запустить" not in str(res.get("error")), res


def test_reload_same_model_stopped_diverged_draft_full_switch():
    """bat указывает на target, но черновик (slate.settings.json) - на другую
    модель: быстрый рестарт запустил бы НЕ ту модель. Должен отработать полный
    switch (apply_bat + сохранение draft), и запуск получить именно target."""
    model, conf = _setup()
    slate.APP["conf"] = conf
    other = os.path.join(conf["models_dir"], "OtherModel-Q4_K_M.gguf")
    with open(other, "wb") as fh:
        fh.write(b"gguf-dummy")
    with open(conf["settings_file"], "w", encoding="utf-8") as fh:
        json.dump({"values": {"model": other, "threads": "8", "ngl": "10"},
                   "saved_at": 0}, fh)
    launched = []

    def fake_restart(dry_run=False):
        # тот же источник, что читает настоящий restart_engine: draft -> bat
        launched.append(slate.launch_values().get("model"))
        return {"ok": True, "waited_s": 1}

    orig = (slate.fetch, slate.engine_pids_on, slate.restart_engine, slate.machine_info)
    slate.fetch = lambda *a, **k: None
    slate.engine_pids_on = lambda port: []
    slate.restart_engine = fake_restart
    slate.machine_info = lambda: {"gpu_count": 1}
    try:
        res = slate.switch_model(model)
    finally:
        slate.fetch, slate.engine_pids_on, slate.restart_engine, slate.machine_info = orig
    assert res["ok"] is True, res
    assert not res.get("already"), res  # полный switch, не быстрый путь
    assert len(launched) == 1, launched
    assert ss.profile_key(launched[0]) == ss.profile_key(model), launched
    # bat и черновик после switch указывают на выбранную модель
    text, _c = ss.read_bat_text(conf["start_bat"])
    assert os.path.basename(model) in text, text
    with open(conf["settings_file"], encoding="utf-8") as fh:
        saved = json.load(fh)["values"]["model"]
    assert ss.profile_key(saved) == ss.profile_key(model), saved


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
