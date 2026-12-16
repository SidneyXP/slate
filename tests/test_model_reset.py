# tests/test_model_reset.py
"""Файл модели удалён вручную: мёртвый путь не пишется и не запускается, сброс к дефолту.

Регрессия item 36 (симптом C): при ручном удалении файла модели draft/bat остаётся
с несуществующим путём - движок с него никогда не стартует, а панель вечно показывает
мёртвую модель. Требование: при старте и при применении, если путь модели не существует
и hf-repo не задан, Slate не должен писать и запускать такой путь, а должен вернуть
движок к дефолту (состояние «модель не выбрана», как первый запуск) или явно предложить
выбрать модель.

Запуск: python tests\test_model_reset.py
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "monitor"))
import slate                  # noqa: E402
import slate_settings as es   # noqa: E402


def _env(tmp, model):
    """draft + bat с путём модели (возможно мёртвым); conf с синтетическим exe."""
    settings_file = os.path.join(tmp, "slate.settings.json")
    bat = os.path.join(tmp, "start-engine.bat")
    with open(settings_file, "w", encoding="utf-8") as fh:
        json.dump({"values": {"model": model, "ctx_size": "8192"}, "saved_at": 1.0}, fh)
    with open(bat, "w", encoding="utf-8", newline="") as fh:
        fh.write('@echo off\r\nrem synthetic\r\n"C:\\tools\\llama-server.exe" '
                 '--model "%s" --ctx-size 8192\r\n' % model)
    exe = os.path.join(tmp, "llama-server.exe")
    with open(exe, "wb") as fh:
        fh.write(b"MZ")
    return {"start_bat": bat, "settings_file": settings_file, "engine_exe": exe,
            "upstream_port": 8082, "models_dir": tmp}


def _restart(conf, dry_run=False, pending=""):
    """restart_engine с заглушками всего внешнего: нет реальных процессов и загрузок."""
    orig_app = dict(slate.APP)
    orig_cp = es.current_from_process
    orig_dp = slate.download_pending_for
    try:
        slate.APP.update({"conf": conf})
        es.current_from_process = lambda: None
        slate.download_pending_for = lambda p: pending
        return slate.restart_engine(dry_run=dry_run)
    finally:
        slate.APP.clear()
        slate.APP.update(orig_app)
        es.current_from_process = orig_cp
        slate.download_pending_for = orig_dp


def test_restart_engine_resets_deleted_model():
    with tempfile.TemporaryDirectory() as tmp:
        dead = os.path.join(tmp, "models", "alesha-pro__x", "qwen4-35b-a3b-cvec-nht.gguf")
        conf = _env(tmp, dead)
        res = _restart(conf)
        assert res.get("reset") is True, res
        assert res.get("model_missing") == dead, res
        assert "выберите модель" in (res.get("error") or ""), res
        assert "pid" not in res, "движок не должен запускаться"
        # draft: идентичность очищена, остальные настройки сохранены
        with open(conf["settings_file"], encoding="utf-8") as fh:
            vals = json.load(fh)["values"]
        assert not str(vals.get("model") or "").strip(), vals
        assert vals.get("ctx_size") == "8192", vals
        # bat: мёртвый путь убран, остальные флаги и шапка сохранены
        text = open(conf["start_bat"], encoding="utf-8").read()
        assert dead not in text, text
        assert "--ctx-size 8192" in text, text
        assert "rem synthetic" in text, text
        bvals, _ = es.parse_bat(text)
        assert not str(bvals.get("model") or "").strip(), bvals
        assert bvals.get("ctx_size") == "8192", bvals
        print("ok: мёртвый путь -> сброс к дефолту, движок не запущен, draft/bat очищены")


def test_restart_engine_pending_download_not_reset():
    with tempfile.TemporaryDirectory() as tmp:
        dead = os.path.join(tmp, "models", "new-model.gguf")   # идёт загрузка
        conf = _env(tmp, dead)
        res = _restart(conf, pending="job-1")
        assert not res.get("reset"), res
        assert "job-1" in (res.get("error") or ""), res
        # draft и bat не тронуты: путь появится, когда загрузка допишет файл
        with open(conf["settings_file"], encoding="utf-8") as fh:
            assert json.load(fh)["values"]["model"] == dead
        assert dead in open(conf["start_bat"], encoding="utf-8").read()
        print("ok: загрузка в фоне -> сброса нет, конфиг не тронут")


def test_restart_engine_dry_run_no_side_effects():
    with tempfile.TemporaryDirectory() as tmp:
        dead = os.path.join(tmp, "models", "gone.gguf")
        conf = _env(tmp, dead)
        res = _restart(conf, dry_run=True)
        assert res.get("would_reset") is True, res
        assert "reset" not in res, res
        with open(conf["settings_file"], encoding="utf-8") as fh:
            assert json.load(fh)["values"]["model"] == dead
        assert dead in open(conf["start_bat"], encoding="utf-8").read()
        print("ok: dry-run -> сброса нет, побочных эффектов нет")


class _FakeHandler(object):
    """Минимальный handler: методы эндпоинта без сокета (как в test_setup_download)."""

    _body_json = staticmethod(slate.Handler._body_json)

    def _json(self, obj, code=200):
        return (code, obj)


def test_apply_deleted_model_offers_choice():
    with tempfile.TemporaryDirectory() as tmp:
        dead = os.path.join(tmp, "no-such-dir", "gone.gguf")
        conf = _env(tmp, dead)          # draft/bat в tmp - apply ничего не должен писать
        orig_dl = slate.APP.get("downloads")
        try:
            slate.APP["downloads"] = type("Dl", (), {"list": lambda self: []})()
            body = json.dumps({"values": {"model": dead, "hf_repo": ""}}).encode("utf-8")
            code, res = slate.Handler.api_settings_apply(_FakeHandler(), body)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 400, (code, res)
        assert res.get("model_missing") == dead, res
        assert res.get("suggest") == "choose_model", res
        msg = (res.get("error") or {}).get("message") or ""
        assert "не найден" in msg and "выберите модель" in msg, msg
        print("ok: apply с мёртвым путём -> 400 + предложение выбрать модель (не пишет)")


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("MODEL RESET TESTS OK")
