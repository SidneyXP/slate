# tests/test_setup_strata_select.py
"""Мастер: при фильтре движка Strata кванты Strata выбираемы и применяются.

Регрессия (item 37): мастер отказывал Strata-группам в recommend (400 «запускается
двигом Strata…») и в apply (400 «llama.cpp её не открывает»), не терпел .strata
в ожидающей загрузке, а plan_model_load маршрутизировал strata-арх GGUF по имени
в llama.cpp (и переворачивал провайдера на llama.cpp). Когда пользователь во
втором шаге мастера выбирает фильтр движка Strata, Strata-пак - это и есть нужная
модель: recommend/apply принимают её с предупреждением (запуск идёт через провайдер
Strata со страницы Models), plan_model_load маршрутизирует strata-артефакты в Strata,
а restart_engine честно отказывается открывать их llama-server.

Запуск: python tests\test_setup_strata_select.py
"""
import json
import os
import struct
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "monitor"))
import slate                  # noqa: E402


class Fake(object):
    """Минимальный handler: методы, которые вызывают эндпоинты, без сокета."""

    _body_json = staticmethod(slate.Handler._body_json)

    def _settings_result(self, values, confirm=False):
        return slate.Handler._settings_result(self, values, confirm=confirm)

    def _json(self, obj, code=200):
        return (code, obj)


def _conf(tmp):
    return {"start_bat": os.path.join(tmp, "start-engine.bat"),
            "settings_file": os.path.join(tmp, "slate.settings.json"),
            "model_settings_file": os.path.join(tmp, "model-settings.json"),
            "upstream_port": 8082,
            "models_dir": tmp,
            "engine_exe": os.path.join(tmp, "bin", "llama-server.exe")}


class DlStub(object):
    def __init__(self, jobs):
        self.jobs = jobs

    def list(self):
        return list(self.jobs)


def _apply(values, conf):
    body = json.dumps({"values": values, "confirm": False}).encode("utf-8")
    orig_conf, orig_dl = slate.APP.get("conf"), slate.APP.get("downloads")
    slate.APP["conf"] = conf
    try:
        return slate.Handler.api_settings_apply(Fake(), body)
    finally:
        slate.APP["conf"] = orig_conf
        slate.APP["downloads"] = orig_dl


def _write_strata_gguf(path, arch="strata-ple", name="Qwen3.8-Flash-Next-NVFP4-GPTQ"):
    """Минимальный GGUF с иностранной архитектурой.

    Weights.arch выводится из префикса KV-ключей (strata-ple.block_count ->
    strata-ple), не из general.architecture - поэтому kv именно такой."""
    def s(text):
        b = text.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    kv = (s("general.name") + struct.pack("<I", 8) + s(name)
          + s(arch + ".block_count") + struct.pack("<I", 4) + struct.pack("<I", 32))
    with open(path, "wb") as fh:
        fh.write(b"GGUF" + struct.pack("<IQQ", 3, 0, 2) + kv)
    return path


def _write_plain_gguf(path, name="Qwen4-35B-A3B-Q4_K_M"):
    """GGUF без архитектурных KV-ключей: arch '' -> llama.cpp по имени."""
    def s(text):
        b = text.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    kv = s("general.name") + struct.pack("<I", 8) + s(name)
    with open(path, "wb") as fh:
        fh.write(b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + kv)
    return path


PROFILE = {"vram_max": 0, "ram_bytes": 32 * 1024 ** 3, "logical_cpus": 8, "gpu_count": 0,
           "cpu_name": "test", "cpu_logical": 8, "cpu_physical": 4, "ram_available": 8 * 1024 ** 3,
           "gpus": [], "disk": {"free": 100 * 1024 ** 3, "total": 200 * 1024 ** 3},
           "vram_free_max": 0, "engine_running": False, "models_dir": ""}

STRATA_DETAIL = {
    "id": "Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata", "groups": [
        {"series": "Qwen3.8-Flash-Next-NVFP4-GPTQ.strata", "quant": "STRATA",
         "engine": "strata", "kind": "strata", "runnable": False,
         "files": [{"name": "qwen-nvfp4-gptq-dense.gguf", "size": 6 * 1024 ** 3},
                   {"name": "token-embd-bf16.gguf", "size": 1024 ** 3}],
         "total_size": 7 * 1024 ** 3}],
    "gguf_groups": [], "tags": ["strata"], "arch": "", "context_length": 0, "gguf_total": 0,
}

MIXED_DETAIL = {
    "id": "org/mix",
    "groups": [
        {"series": "Mix-Q4_K_M", "quant": "Q4_K_M", "engine": "llama.cpp", "kind": "llama.cpp",
         "runnable": True, "files": [{"name": "Mix-Q4_K_M.gguf", "size": 4 * 1024 ** 3}],
         "total_size": 4 * 1024 ** 3},
        {"series": "Mix-Compact.strata", "quant": "STRATA", "engine": "strata",
         "kind": "strata", "runnable": False,
         "files": [{"name": "Mix-Compact.strata", "size": 100}], "total_size": 100},
    ],
    "gguf_groups": [{"series": "Mix-Q4_K_M", "quant": "Q4_K_M", "engine": "llama.cpp",
                     "kind": "llama.cpp", "runnable": True,
                     "files": [{"name": "Mix-Q4_K_M.gguf", "size": 4 * 1024 ** 3}],
                     "total_size": 4 * 1024 ** 3}],
    "tags": ["gguf"], "arch": "qwen", "context_length": 32768, "gguf_total": 4 * 1024 ** 3,
}


def _stub_remote(detail, conf):
    """catalog.detail/hardware_profile/APP[conf] -> (orig_detail, orig_profile, orig_conf)."""
    orig_detail = slate.catalog.detail
    orig_profile = slate.hardware_profile
    orig_conf = slate.APP.get("conf")
    slate.catalog.detail = lambda repo: dict(detail)
    slate.hardware_profile = lambda: dict(PROFILE)
    slate.APP["conf"] = conf
    return orig_detail, orig_profile, orig_conf


def _restore(stubs):
    slate.catalog.detail, slate.hardware_profile, slate.APP["conf"] = stubs


def _recommend(spec):
    body = json.dumps({"mode": "balanced", "model": spec}).encode("utf-8")
    return slate.Handler.api_setup_recommend(Fake(), body)


def test_recommend_remote_accepts_strata_group():
    """Фильтр движка Strata: Strata-группа выбираема - recommend отдаёт 200
    с предупреждением про провайдер Strata, ошибки не блокируют применение."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        stubs = _stub_remote(STRATA_DETAIL, conf)
        try:
            code, res = _recommend({"kind": "remote", "repo": STRATA_DETAIL["id"],
                                    "series": "Qwen3.8-Flash-Next-NVFP4-GPTQ.strata"})
        finally:
            _restore(stubs)
        assert code == 200, (code, res)
        assert res.get("errors") == [], res.get("errors")
        assert any("Strata" in w for w in res.get("warnings") or []), res.get("warnings")
        print("ok: recommend(remote strata) -> 200 + предупреждение, errors пусты")


def test_recommend_mixed_repo_strata_and_gguf():
    """Смешанный репозиторий: strata-серия принимается с предупреждением,
    llama.cpp-серия ведёт себя как раньше (без strata-предупреждения)."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        stubs = _stub_remote(MIXED_DETAIL, conf)
        try:
            code, res = _recommend({"kind": "remote", "repo": "org/mix",
                                    "series": "Mix-Compact.strata"})
            assert code == 200, (code, res)
            assert res.get("errors") == [], res.get("errors")
            assert any("Strata" in w for w in res.get("warnings") or []), res.get("warnings")

            code, res = _recommend({"kind": "remote", "repo": "org/mix",
                                    "series": "Mix-Q4_K_M"})
            assert code == 200, (code, res)
            assert res["values"]["hf_repo"] == "org/mix:Q4_K_M", res["values"]
            assert not any("Strata" in w for w in res.get("warnings") or []), res.get("warnings")
        finally:
            _restore(stubs)
        print("ok: смешанный репозиторий - strata принят, llama.cpp-серия не тронута")


def test_recommend_local_accepts_strata_file():
    """Локальная ветка: strata-артефакт (файл .strata или GGUF со strata-архитектурой)
    принимается с предупреждением - их показывает вкладка Models/локальный скан."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        pack = os.path.join(tmp, "M-Compact.strata")
        with open(pack, "wb") as fh:
            fh.write(b"pack")
        gguf = _write_strata_gguf(os.path.join(tmp, "qwen-nvfp4-gptq-dense.gguf"))
        orig_profile = slate.hardware_profile
        orig_conf = slate.APP.get("conf")
        slate.hardware_profile = lambda: dict(PROFILE)
        slate.APP["conf"] = conf
        try:
            for path in (pack, gguf):
                code, res = _recommend({"kind": "local", "path": path})
                assert code == 200, (path, code, res)
                assert res.get("errors") == [], (path, res.get("errors"))
                assert any("Strata" in w for w in res.get("warnings") or []), (path, res.get("warnings"))
        finally:
            slate.hardware_profile = orig_profile
            slate.APP["conf"] = orig_conf
        print("ok: recommend(local strata) -> 200 + предупреждение (.strata и strata-арх GGUF)")


def test_apply_accepts_existing_strata_artifacts():
    """Apply: существующий strata-артефакт (.strata или GGUF со strata-архитектурой)
    принимается (200 + предупреждение) и пре-настраивает strata_model провайдера."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        pack = os.path.join(tmp, "M-Compact.strata")
        with open(pack, "wb") as fh:
            fh.write(b"pack")
        gguf = _write_strata_gguf(os.path.join(tmp, "qwen-nvfp4-gptq-dense.gguf"))
        orig_sp = slate._set_provider_cfg
        calls = []
        slate._set_provider_cfg = lambda name, patch=None: calls.append((name, dict(patch or {})))
        try:
            for path in (pack, gguf):
                code, res = _apply({"model": path, "hf_repo": ""}, conf)
                assert code == 200, (path, code, res)
                assert res.get("ok") is True, (path, res)
                assert any("Strata" in w for w in res.get("warnings") or []), (path, res.get("warnings"))
            assert calls == [("strata", {"strata_model": pack}),
                             ("strata", {"strata_model": gguf})], calls
        finally:
            slate._set_provider_cfg = orig_sp
        assert not os.path.exists(conf["settings_file"]), "confirm=False не должен писать файлы"
        print("ok: apply(existing strata) -> 200 + предупреждение, strata_model пре-настроен")


def test_apply_tolerates_pending_strata_download():
    """Загрузка .strata в фоне: apply терпит ожидающий путь (200 + «скачивается»);
    без активной загрузки - по-прежнему 400 «файл модели не найден»."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        pack = os.path.join(tmp, "m.strata")
        orig_dl = slate.APP.get("downloads")
        slate.APP["downloads"] = DlStub([
            {"id": "dl_002", "status": "running", "dest_dir": tmp, "files": ["m.strata"]}])
        try:
            code, res = _apply({"model": pack, "hf_repo": ""}, conf)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 200, (code, res)
        assert res.get("ok") is True, res
        assert any("скачивается" in w for w in res.get("warnings") or []), res.get("warnings")
        assert not os.path.exists(conf["settings_file"]), "confirm=False не должен писать файлы"

        slate.APP["downloads"] = DlStub([])
        try:
            code, res = _apply({"model": pack, "hf_repo": ""}, conf)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 400, (code, res)
        assert "файл модели не найден" in res["error"]["message"], res
        print("ok: pending .strata терпится (200 + «скачивается»), без загрузки -> 400")


def test_plan_model_load_routes_strata_artifacts():
    """plan_model_load: strata-арх .gguf и .strata уходят в ветку strata (порт Strata),
    обычный GGUF - в llama.cpp. Без чтения заголовка strata-арх .gguf по имени
    ошибочно маршрутизировался в llama.cpp (и load_model переворачивал провайдера)."""
    with tempfile.TemporaryDirectory() as tmp:
        gguf = _write_strata_gguf(os.path.join(tmp, "qwen-nvfp4-gptq-dense.gguf"))
        plain = _write_plain_gguf(os.path.join(tmp, "qwen4-35b-q4.gguf"))
        pack = os.path.join(tmp, "M-Compact.strata")
        with open(pack, "wb") as fh:
            fh.write(b"pack")
        plan = slate.plan_model_load(gguf)
        assert plan["engine"] == "strata", plan
        assert plan["applied_settings"] == {"model": gguf}, plan
        plan = slate.plan_model_load(pack)
        assert plan["engine"] == "strata", plan
        assert plan["applied_settings"] == {"model": pack}, plan
        plan = slate.plan_model_load(plain)
        assert plan["engine"] == "llama.cpp", plan
        print("ok: plan_model_load - strata-артефакты в strata, обычный GGUF в llama.cpp")


def test_is_strata_artifact():
    with tempfile.TemporaryDirectory() as tmp:
        gguf = _write_strata_gguf(os.path.join(tmp, "qwen-nvfp4-gptq-dense.gguf"))
        plain = _write_plain_gguf(os.path.join(tmp, "qwen4-35b-q4.gguf"))
        pack = os.path.join(tmp, "M-Compact.strata")
        with open(pack, "wb") as fh:
            fh.write(b"pack")
        assert slate._is_strata_artifact(gguf) is True
        assert slate._is_strata_artifact(pack) is True
        assert slate._is_strata_artifact(plain) is False
        assert slate._is_strata_artifact(os.path.join(tmp, "gone.strata")) is False
        assert slate._is_strata_artifact("") is False
        print("ok: _is_strata_artifact - strata-арх GGUF/.strata да, остальное нет")


def test_restart_engine_refuses_strata_artifact():
    """restart_engine (кнопка перезапуска при провайдере llama.cpp): strata-артефакт
    в настройках - честная ошибка вместо старта llama-server с 90-секундным таймаутом;
    draft/bat не тронуты, процесс не запускается."""
    with tempfile.TemporaryDirectory() as tmp:
        settings_file = os.path.join(tmp, "slate.settings.json")
        bat = os.path.join(tmp, "start-engine.bat")
        exe = os.path.join(tmp, "llama-server.exe")
        with open(exe, "wb") as fh:
            fh.write(b"MZ")
        model = _write_strata_gguf(os.path.join(tmp, "qwen-nvfp4-gptq-dense.gguf"))
        with open(settings_file, "w", encoding="utf-8") as fh:
            json.dump({"values": {"model": model, "ctx_size": "8192"}, "saved_at": 1.0}, fh)
        with open(bat, "w", encoding="utf-8", newline="") as fh:
            fh.write('@echo off\r\n"C:\\tools\\llama-server.exe" --model "%s" --ctx-size 8192\r\n' % model)
        conf = {"start_bat": bat, "settings_file": settings_file, "engine_exe": exe,
                "upstream_port": 8082, "models_dir": tmp}
        import slate_settings as es
        orig_app = dict(slate.APP)
        orig_cp = es.current_from_process
        orig_dp = slate.download_pending_for
        try:
            slate.APP.update({"conf": conf})
            es.current_from_process = lambda: None
            slate.download_pending_for = lambda p: ""
            res = slate.restart_engine(dry_run=False)
        finally:
            slate.APP.clear()
            slate.APP.update(orig_app)
            es.current_from_process = orig_cp
            slate.download_pending_for = orig_dp
        assert "pid" not in res, "движок не должен запускаться"
        assert "Strata" in (res.get("error") or ""), res
        assert not res.get("reset"), res
        with open(settings_file, encoding="utf-8") as fh:
            assert json.load(fh)["values"]["model"] == model
        print("ok: restart_engine(strata-артефакт) -> честная ошибка, ничего не запущено")


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("STRATA SELECT TESTS OK")
