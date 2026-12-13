# -*- coding: utf-8 -*-
"""Per-модель профили настроек (model-settings.json) + последовательность switch.

Проверяет: классификация общих/персональных ключей, сохранение профиля модели,
удаление профиля вместе с файлами модели, а также что switch_model сначала
останавливает (выгружает) текущую модель и только потом запускает новую,
подставляя в bat профиль выбранной модели и общие настройки."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "monitor"))

import slate
import slate_settings as ss

tmp = tempfile.mkdtemp(prefix="slate-profiles-")
models = os.path.join(tmp, "models")
os.makedirs(models)
meta = os.path.join(tmp, "model-settings.json")
old_path = os.path.join(models, "OldModel-Q4_K_M-00001-of-00002.gguf")
new_path = os.path.join(models, "NewModel-Q4_K_M.gguf")
for p in (old_path, new_path):
    with open(p, "wb") as fh:
        fh.write(b"gguf-dummy")

# --- классификация: общие vs персональные ---
common, per = ss.split_values({
    "model": new_path, "hf_repo": "", "threads": "9", "alias": "m1",
    "host": "127.0.0.1", "ngl": "42", "ctx_size": "32768", "temp": "0.7",
    "threads_batch": "4", "spec_draft_n_max": "3", "unknown_key": "x",
})
assert common.get("threads") == "9" and common.get("alias") == "m1" and common.get("host") == "127.0.0.1", common
assert per.get("ngl") == "42" and per.get("ctx_size") == "32768" and per.get("temp") == "0.7", per
assert "threads" not in per and "alias" not in per and "model" not in per, per
assert "unknown_key" not in common and "unknown_key" not in per, (common, per)

# --- сохранение и чтение профиля ---
entry = ss.put_model_profile(meta, new_path,
                             {"model": new_path, "threads": "9", "alias": "m1",
                              "ngl": "40", "ctx_size": "16384"})
assert entry["values"] == {"ngl": "40", "ctx_size": "16384"}, entry
loaded = ss.load_model_meta(meta)
assert loaded["common"].get("threads") == "9", loaded
prof = ss.get_model_profile(meta, new_path)
assert prof and prof["values"]["ngl"] == "40", prof
# регистр/разделители пути не важны
assert ss.get_model_profile(meta, new_path.replace("\\", "/").upper()) is not None

# --- switch_model: stop ДО restart, профиль и общие попадают в bat ---
bat = os.path.join(tmp, "start-engine.bat")
with open(bat, "w", encoding="utf-8") as fh:
    fh.write('@echo off\r\n"C:\\llama\\llama-server.exe" --model "%s" '
             '--threads 11 --ngl 10 --ctx-size 8192\r\n' % old_path.replace("\\", "\\\\"))

slate.APP["conf"] = {"start_bat": bat, "models_dir": models,
                     "model_settings_file": meta,
                     "upstream_host": "127.0.0.1", "upstream_port": 18082,
                     "engine_exe": r"C:\llama\llama-server.exe",
                     "settings_file": os.path.join(tmp, "slate.settings.json")}
order = []

def fake_stop(dry_run=False):
    order.append("stop")
    return {"stopped": True, "alive": [], "pids": [4242]}

def fake_restart(dry_run=False):
    order.append("restart")
    text, _c = ss.read_bat_text(bat)
    assert "NewModel-Q4_K_M.gguf" in text, text
    assert "--n-gpu-layers 40" in text, text
    assert "--ctx-size 16384" in text, text
    assert "--threads 9" in text, text  # общая настройка из метаданных (мета авторитетна над bat)
    assert "--threads 11" not in text, text
    return {"ok": True, "waited_s": 1}

orig = (slate.fetch, slate.stop_engine, slate.restart_engine, slate.machine_info)
slate.fetch = lambda *a, **k: True
slate.stop_engine = fake_stop
slate.restart_engine = fake_restart
slate.machine_info = lambda: {"gpu_count": 1}
try:
    res = slate.switch_model(new_path)
finally:
    slate.fetch, slate.stop_engine, slate.restart_engine, slate.machine_info = orig

assert res["ok"] and res["unloaded"] and res["has_profile"], res
assert order == ["stop", "restart"], order

# --- отказ для файла вне папки моделей: ничего не останавливается ---
outside = os.path.join(tmp, "outside.gguf")
with open(outside, "wb") as fh:
    fh.write(b"x")
order2 = []
slate.APP["conf"].update({"start_bat": bat, "models_dir": models,
                          "model_settings_file": meta})
orig = (slate.fetch, slate.stop_engine, slate.restart_engine, slate.machine_info)
slate.fetch = lambda *a, **k: True
slate.stop_engine = lambda dry_run=False: order2.append("stop") or {"stopped": True, "alive": []}
slate.restart_engine = lambda dry_run=False: order2.append("restart") or {"ok": True}
slate.machine_info = lambda: {"gpu_count": 1}
try:
    bad = slate.switch_model(outside)
finally:
    slate.fetch, slate.stop_engine, slate.restart_engine, slate.machine_info = orig
assert not bad["ok"] and "вне папки" in bad["error"], bad
assert order2 == [], order2

# --- профиль удаляется вместе с моделью (по второму шарду той же серии) ---
ss.put_model_profile(meta, old_path, {"threads": "9", "ngl": "33"})
removed = ss.drop_model_profiles(meta, [old_path.replace("-00001-of-00002", "-00002-of-00002")])
assert removed >= 1, removed
loaded = ss.load_model_meta(meta)
assert ss.get_model_profile(meta, old_path) is None, loaded
assert ss.get_model_profile(meta, new_path) is not None, loaded

# draft-файл как основная модель запрещён валидацией (нет токенайзера -> движок не грузится)
errs, _w = ss.validate({"model": os.path.join(models, "DFlash2", "GLM-5.3-Flash-DFlash2-Q4_K_M.gguf")})
assert any("draft" in e.lower() for e in errs), errs
assert ss._looks_draft(r"C:\models\repo\DFlash2\GLM-5.3-Flash-DFlash2-Q4_K_M.gguf")
assert not ss._looks_draft(r"C:\models\Nemotron-3.5-Bolt-E4B-Artemis-Q8_K_XL.gguf")

# вспомогательный файл (vocab) как основная модель тоже запрещён
errs2, _w = ss.validate({"model": os.path.join(models, "vision", "GLM-5.3-Flash-vocab.gguf")})
assert any("вспомогательный" in e for e in errs2), errs2
assert ss._looks_aux(r"C:\models\vision\GLM-5.3-Flash-vocab.gguf")
assert not ss._looks_aux(r"C:\models\Nemotron-3.5-Bolt-E4B-Artemis-Q8_K_XL.gguf")

print("model profiles + switch OK")
