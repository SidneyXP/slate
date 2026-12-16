"""Мастер /setup: Strata-паки не модель llama.cpp, настройки применяются во время загрузки.

Ещё две ветки «Модель и применение»: уже скачанная серия настраивается локальным
путём (а не --hf-repo, который apply отвергал без файла), и hf-repo-only -
самостоятельный режим, который apply принимает с предупреждением.

Запуск: python tests\test_setup_download.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate  # noqa: E402


class Fake(object):
    """Минимальный handler: методы, которые вызывают эндпоинты, без сокета."""

    _body_json = staticmethod(slate.Handler._body_json)

    def _settings_result(self, values, confirm=False):
        return slate.Handler._settings_result(self, values, confirm=confirm)

    def _json(self, obj, code=200):
        return (code, obj)


def _conf(tmp, bat_name="start-engine.bat"):
    # exe только подставляется в текст .bat (никто его не запускает), поэтому путь
    # синтетический: в тестах не должно быть жёстких путей установки.
    return {"start_bat": os.path.join(tmp, bat_name),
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


def test_model_path_problem_strata_and_companion():
    with tempfile.TemporaryDirectory() as tmp:
        pack = os.path.join(tmp, "M-Compact.strata")
        with open(pack, "wb") as fh:
            fh.write(b"pack")
        reason = slate.model_path_problem(pack)
        assert "Strata" in reason, reason
        assert "компаньон" not in reason, reason

        ple = os.path.join(tmp, "Qwen4-35B-A3B-PLE-Q4.gguf")
        with open(ple, "wb") as fh:
            fh.write(b"GGUF")
        reason = slate.model_path_problem(ple)
        assert "компаньон" in reason or "Strata" in reason, reason

        assert slate.model_path_problem(os.path.join(tmp, "nope.gguf")) == "файл модели не найден"


def test_download_pending_for_matches_active_job():
    with tempfile.TemporaryDirectory() as tmp:
        orig_dl = slate.APP.get("downloads")
        try:
            slate.APP["downloads"] = DlStub([
                {"id": "dl_done", "status": "done", "dest_dir": tmp, "files": ["sub/m.gguf"]},
                {"id": "dl_err", "status": "error", "dest_dir": tmp, "files": ["x/m.gguf"]},
                {"id": "dl_001", "status": "running", "dest_dir": tmp, "files": ["sub/m.gguf"]},
            ])
            target = os.path.join(tmp, "sub", "m.gguf")
            assert slate.download_pending_for(target) == "dl_001"
            assert slate.download_pending_for(target.upper()) in ("dl_001", "")  # регистр: Windows регистронезависим
            assert slate.download_pending_for(os.path.join(tmp, "other.gguf")) == ""
            assert slate.download_pending_for("") == ""
        finally:
            slate.APP["downloads"] = orig_dl


def test_apply_tolerates_pending_download():
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        model = os.path.join(tmp, "m.gguf")
        orig_dl = slate.APP.get("downloads")
        slate.APP["downloads"] = DlStub([
            {"id": "dl_001", "status": "running", "dest_dir": tmp, "files": ["m.gguf"]}])
        try:
            code, res = _apply({"model": model, "hf_repo": ""}, conf)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 200, (code, res)
        assert res.get("ok") is True, res
        assert any("скачивается" in w for w in res.get("warnings") or []), res
        assert not os.path.exists(conf["settings_file"]), "confirm=False не должен писать файлы"

        slate.APP["downloads"] = DlStub([])
        try:
            code, res = _apply({"model": model, "hf_repo": ""}, conf)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 400, (code, res)
        assert "файл модели не найден" in res["error"]["message"], res

        # Strata-пак во время загрузки тоже терпится (фильтр движка Strata делает
        # его выбираемым): 200 + «скачивается», как у обычного GGUF
        pack = os.path.join(tmp, "m.strata")
        slate.APP["downloads"] = DlStub([
            {"id": "dl_002", "status": "running", "dest_dir": tmp, "files": ["m.strata"]}])
        try:
            code, res = _apply({"model": pack, "hf_repo": ""}, conf)
        finally:
            slate.APP["downloads"] = orig_dl
        assert code == 200, (code, res)
        assert any("скачивается" in w for w in res.get("warnings") or []), res


STRATA_DETAIL = {
    "id": "org/m", "groups": [{"series": "M-Compact.strata", "quant": "STRATA",
                               "engine": "strata", "kind": "strata", "runnable": False,
                               "files": [{"name": "M-Compact.strata", "size": 100}],
                               "total_size": 100}],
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

PROFILE = {"vram_max": 0, "ram_bytes": 32 * 1024 ** 3, "logical_cpus": 8, "gpu_count": 0,
           "cpu_name": "test", "cpu_logical": 8, "cpu_physical": 4, "ram_available": 8 * 1024 ** 3,
           "gpus": [], "disk": {"free": 100 * 1024 ** 3, "total": 200 * 1024 ** 3},
           "vram_free_max": 0, "engine_running": False, "models_dir": ""}


def _recommend(detail, series):
    body = json.dumps({"mode": "balanced",
                       "model": {"kind": "remote", "repo": "org/m", "series": series}}).encode("utf-8")
    return slate.Handler.api_setup_recommend(Fake(), body)


def test_recommend_accepts_strata_pack():
    """Strata-пак выбираем при фильтре движка Strata: recommend отдаёт 200
    с предупреждением про провайдер Strata (детали - test_setup_strata_select)."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        stubs = _stub_remote(STRATA_DETAIL, conf)
        try:
            code, res = _recommend(STRATA_DETAIL, "M-Compact.strata")
        finally:
            _restore(stubs)
        assert code == 200, (code, res)
        assert res.get("errors") == [], res.get("errors")
        assert any("Strata" in w for w in res.get("warnings") or []), res.get("warnings")


def test_recommend_mixed_repo_picks_gguf_only():
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        orig_detail = slate.catalog.detail
        orig_profile = slate.hardware_profile
        orig_conf = slate.APP.get("conf")
        slate.catalog.detail = lambda repo: dict(MIXED_DETAIL)
        slate.hardware_profile = lambda: dict(PROFILE)
        slate.APP["conf"] = conf
        try:
            code, res = _recommend(MIXED_DETAIL, "Mix-Compact.strata")
            assert code == 200, (code, res)
            assert res.get("errors") == [], res.get("errors")
            assert any("Strata" in w for w in res.get("warnings") or []), res.get("warnings")

            code, res = _recommend(MIXED_DETAIL, "Mix-Q4_K_M")
            assert code == 200, (code, res)
            assert res["values"]["hf_repo"] == "org/m:Q4_K_M", res["values"]
            assert res["model_label"].startswith("org/m"), res["model_label"]
        finally:
            slate.catalog.detail = orig_detail
            slate.hardware_profile = orig_profile
            slate.APP["conf"] = orig_conf


SPLIT_DETAIL = {
    "id": "org/split",
    "groups": [{"series": "Split-Q4_K_M", "quant": "Q4_K_M", "engine": "llama.cpp",
                "kind": "llama.cpp", "runnable": True,
                "files": [{"name": "Split-00001-of-00002.gguf", "size": 2 * 1024 ** 3},
                          {"name": "Split-00002-of-00002.gguf", "size": 2 * 1024 ** 3}],
                "total_size": 4 * 1024 ** 3}],
    "gguf_groups": [{"series": "Split-Q4_K_M", "quant": "Q4_K_M", "engine": "llama.cpp",
                     "kind": "llama.cpp", "runnable": True,
                     "files": [{"name": "Split-00001-of-00002.gguf", "size": 2 * 1024 ** 3},
                               {"name": "Split-00002-of-00002.gguf", "size": 2 * 1024 ** 3}],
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


def test_recommend_local_series_uses_local_file():
    """Серия, уже скачанная целиком, настраивается локальным путём: --hf-repo
    заставил бы движок качать то же самое заново, а apply отвергает значения
    без пути к файлу («файл модели не найден»)."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        repo_dir = slate.catalog._dest_dir(tmp, "org/m")
        os.makedirs(repo_dir, exist_ok=True)
        local = os.path.join(repo_dir, "Mix-Q4_K_M.gguf")
        with open(local, "wb") as fh:
            fh.write(b"GGUF")
        stubs = _stub_remote(MIXED_DETAIL, conf)
        try:
            code, res = _recommend(MIXED_DETAIL, "Mix-Q4_K_M")
        finally:
            _restore(stubs)
        assert code == 200, (code, res)
        assert res["values"]["model"] == local, res["values"]
        assert res["values"]["hf_repo"] == "", res["values"]


def test_recommend_partial_series_stays_hf_repo():
    """Недокачанная серия (нет второго шарда) - не локальная модель: остаёмся
    на --hf-repo, мастер сам заменит путь после завершения загрузки."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        repo_dir = slate.catalog._dest_dir(tmp, "org/m")
        os.makedirs(repo_dir, exist_ok=True)
        first = os.path.join(repo_dir, "Split-00001-of-00002.gguf")
        second = os.path.join(repo_dir, "Split-00002-of-00002.gguf")
        with open(first, "wb") as fh:
            fh.write(b"GGUF")
        stubs = _stub_remote(SPLIT_DETAIL, conf)
        try:
            code, res = _recommend(SPLIT_DETAIL, "Split-Q4_K_M")
            assert code == 200, (code, res)
            assert res["values"]["hf_repo"] == "org/m:Q4_K_M", res["values"]
            assert res["values"]["model"] == "", res["values"]

            with open(second, "wb") as fh:   # доехал второй шард - серия локальна
                fh.write(b"GGUF")
            code, res = _recommend(SPLIT_DETAIL, "Split-Q4_K_M")
            assert code == 200, (code, res)
            assert res["values"]["model"] == first, res["values"]
            assert res["values"]["hf_repo"] == "", res["values"]
        finally:
            _restore(stubs)


def test_apply_hf_repo_only_accepted_with_warning():
    """--hf-repo user/model:QUANT - самостоятельный режим (README: движок сам
    скачает GGUF в кэш HF при старте); apply не должен требовать локальный файл."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        code, res = _apply({"model": "", "hf_repo": "org/m:Q4_K_M"}, conf)
        assert code == 200, (code, res)
        assert res.get("ok") is True, res
        assert any("Hugging Face" in w for w in res.get("warnings") or []), res
        assert not os.path.exists(conf["settings_file"]), "confirm=False не должен писать файлы"


def test_apply_model_and_hf_repo_rejected():
    """Оба заданы - по-прежнему ошибка validate,hf-режим её не обходит."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = _conf(tmp)
        code, res = _apply({"model": os.path.join(tmp, "m.gguf"), "hf_repo": "org/m:Q4_K_M"}, conf)
        assert code == 400, (code, res)
        assert "--hf-repo" in res["error"]["message"], res


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
