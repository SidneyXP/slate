#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slate_setup.py - офлайн-подбор модели и режима под железо (без запущенного Slate).

Один и тот же код использует:
  * установщик install.ps1 (шаг «Анализ ТТХ и подбор модели»): CLI --report;
  * тесты сравнения (setup_bench.py).

Что делает:
  measure_profile()  - ТТХ машины через NVML/psutil/реестр (как hardware_profile в slate.py,
                       но без работающего Slate);
  scan_models()      - локальные GGUF с заголовками (точные байты экспертов/dense);
  choose_model()     - выбирает модель под режим из локальных: самый «качественный»
                       квант, который не теряет скорость против самого быстрого
                       вариант, влезающего в бюджет режима;
  plan()             - полный план: модель + режим + значения флагов + пояснения.

CLI:
  python slate_setup.py --report [--mode balanced|speed|quality] [--json]
  python slate_setup.py --write  --mode balanced   (запись в start-engine.bat с бэкапом,
                                                    только при явном --yes)
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import slate_catalog as catalog      # noqa: E402
import slate_settings as settings    # noqa: E402

MODELS_DIR = r"C:\llama\models"
BAT = r"C:\llama\start-engine.bat"
EXE = r"C:\llama\bin\llama-server.exe"
GIB = 1024.0 ** 3


def _cpu_name():
    try:
        out = subprocess.run(["reg", "query", r"HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                              "/v", "ProcessorNameString"], capture_output=True, text=True, timeout=5).stdout
        import re
        m = re.search(r"ProcessorNameString\s+REG_SZ\s+(.+)", out)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def engine_running():
    """Работает ли llama-server: тогда его собственная VRAM неотделима от чужой (NVML на Windows
    не даёт память по процессам), и план строится по общей памяти."""
    try:
        import psutil
        return any((p.info["name"] or "").lower().startswith("llama-server")
                   for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def measure_profile(models_dir=MODELS_DIR):
    """ТТХ без сервера: NVML (GPU, VRAM, драйвер), psutil (CPU, RAM), диск моделей."""
    gpus, driver, cuda = [], "", ""
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import pynvml as nv
            nv.nvmlInit()
        for i in range(nv.nvmlDeviceGetCount()):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            mi = nv.nvmlDeviceGetMemoryInfo(h)
            gpus.append({"name": str(nv.nvmlDeviceGetName(h)),
                         "vram_bytes": float(mi.total), "vram_free_bytes": float(mi.free),
                         "vram_used_bytes": float(mi.used)})
        driver = str(nv.nvmlSystemGetDriverVersion())
        try:
            cv = nv.nvmlSystemGetCudaDriverVersion_v2()
            cuda = "%d.%d" % (cv // 1000, cv % 1000)
        except Exception:
            pass
    except Exception:
        pass
    try:
        import psutil
        vm = psutil.virtual_memory()
        cpu_logical = psutil.cpu_count(logical=True) or 0
        cpu_physical = psutil.cpu_count(logical=False) or 0
        ram_bytes, ram_available = float(vm.total), float(vm.available)
        note = ""
    except Exception:
        # без psutil замер CPU/RAM пропускаем, а не валим подбор модели
        cpu_logical = cpu_physical = 0
        ram_bytes = ram_available = 0.0
        note = "psutil недоступен: CPU/RAM не замерены (pip install psutil)"
    out = {"cpu_name": _cpu_name(), "cpu_logical": cpu_logical,
           "cpu_physical": cpu_physical,
           "ram_bytes": ram_bytes, "ram_available": ram_available,
           "gpus": gpus, "gpu_count": len(gpus),
           "vram_max": max([g["vram_bytes"] for g in gpus], default=0.0),
           "vram_total": sum(g["vram_bytes"] for g in gpus),
           "vram_free_max": max([g.get("vram_free_bytes", 0.0) for g in gpus], default=0.0),
           "engine_running": engine_running(),
           "driver": driver, "cuda": cuda, "disk": catalog.disk_free(models_dir),
           "models_dir": models_dir}
    if note:
        out["note"] = note
    return out


def scan_models(models_dir=MODELS_DIR, active=""):
    """Локальные модели с метаданными для recommend(). Заголовок читаем через slate.Weights."""
    import slate as S
    out = []
    for g in catalog.scan_local(models_dir, S.Weights, active):
        meta = S.model_meta_local(g["first_path"])
        meta["path"] = g["first_path"]
        meta["series"] = g["series"]
        out.append(meta)
    return out


# Ранг качества квантов по битности (грубо, но детерминированно): выше - ближе к оригиналу.
_QUANT_RANK = {"F32": 32, "BF16": 16, "F16": 16, "Q8_0": 8.5, "Q6_K": 6.6, "Q5_K_M": 5.7, "Q5_K_XL": 5.8,
               "Q5_K_S": 5.5, "Q4_K_XL": 4.8, "Q4_K_M": 4.8, "Q4_K_S": 4.6, "IQ4_XS": 4.3, "IQ4_NL": 4.5,
               "IQ3_XXS": 3.1, "IQ3_M": 3.4, "IQ2_M": 2.7, "IQ2_XS": 2.4, "IQ1_S": 1.6, "MXFP4": 4.25}


def quality_rank(meta):
    q = (meta.get("quant") or "").upper()
    if q in _QUANT_RANK:
        return _QUANT_RANK[q]
    for k, v in _QUANT_RANK.items():
        if q.startswith(k):
            return v
    return float(meta.get("size") or 0) / GIB      # неизвестный квант: больше файл - выше качество


def choose_model(candidates, profile, mode="balanced", slack=1.15):
    """Выбор модели под режим.

    Для каждого локального кандидата считаем рекомендацию. Скорость decode у MoE
    определяется долей экспертов, которую приходится читать с CPU/PCIe на токен.
    Берём самый качественный квант (quality_rank), у которого эта доля не больше
    `slack` × лучшей среди кандидатов: так не жертвуем скоростью ради битов сверх
    разумного. Для режима «скорость» slack=1.0 - выбираем только лучший по скорости.
    Возвращает (выбранный_кандидат, все_планы).
    """
    if not candidates:
        return None, []
    plans = []
    for meta in candidates:
        rec = settings.recommend(meta, profile, mode)
        est = rec["estimates"]
        cpu_exp = float(est.get("expert_cpu_gib") or 0.0)
        plans.append({"meta": meta, "rec": rec, "cpu_expert_gib": cpu_exp,
                      "warnings": rec["warnings"], "quality": quality_rank(meta)})
    # предупреждения (например «веса почти равны RAM») - не повод исключать модель: её
    # проверяет замер. Исключает только скорость: кандидат, который заметно медленнее.
    ok = plans
    best_speed = min(p["cpu_expert_gib"] for p in ok)
    limit = best_speed * (1.0 if mode == "speed" else slack) + 1e-9
    pool = [p for p in ok if p["cpu_expert_gib"] <= limit] or ok
    chosen = max(pool, key=lambda p: (p["quality"], -p["cpu_expert_gib"]))
    if mode == "speed":
        chosen = min(ok, key=lambda p: (p["cpu_expert_gib"], -p["quality"]))
    return chosen, plans


def plan(mode="balanced", models_dir=MODELS_DIR, profile=None, models=None):
    profile = profile or measure_profile(models_dir)
    if models is None:
        cur = ""
        models = scan_models(models_dir, active=cur)
    chosen, plans = choose_model(models, profile, mode)
    if not chosen:
        return {"ok": False, "reason": "локальных GGUF не найдено в %s" % models_dir, "profile": profile}
    base = {}
    try:
        text, _ = settings.read_bat_text(BAT)
        base, _ = settings.parse_bat(text)
    except Exception:
        base = {}
    rec = chosen["rec"]
    values = dict(base)
    values.update({"model": chosen["meta"]["path"], "hf_repo": ""})
    values.update(rec["values"])
    errors, warnings = settings.validate(values, settings.configured_upstream_port(values),
                                         gpu_count=profile.get("gpu_count") or None)
    # bat мог указывать на квант, которого на этой машине нет (типичный случай: bat
    # приехал с другой машины). Это предупреждение, а не ошибка: план строится по
    # найденным GGUF, но пользователь должен знать, что сейчас запустится не то.
    bat_model = (base or {}).get("model") or ""
    notes_extra = []
    if bat_model and not os.path.exists(bat_model):
        notes_extra.append("start-engine.bat указывает на отсутствующий файл модели: %s "
                           "(план построен по локальным GGUF, bat не менялся)" % bat_model)
    elif bat_model and os.path.abspath(bat_model) != os.path.abspath(chosen["meta"]["path"]):
        notes_extra.append("start-engine.bat запускает %s, а план - %s; запись в bat только с --write"
                           % (os.path.basename(bat_model), os.path.basename(chosen["meta"]["path"])))
    return {"ok": not errors, "mode": mode, "model": chosen["meta"]["name"],
            "model_path": chosen["meta"]["path"], "quant": chosen["meta"].get("quant"),
            "values": values, "auto": rec["values"], "notes": list(rec["notes"]) + notes_extra,
            "estimates": rec["estimates"], "warnings": list(rec["warnings"]) + warnings,
            "errors": errors, "profile": profile,
            "command": settings.command_text(values, EXE),
            "alternatives": [{"model": p["meta"]["name"], "quant": p["meta"].get("quant"),
                              "cpu_expert_gib": round(p["cpu_expert_gib"], 2),
                              "warnings": p["warnings"]} for p in plans]}


def run_bench_cli(args):
    """Замер: эталон (bat) + план balanced + план speed для выбранной модели. Рекомендация - только
    после замера; bat не меняется."""
    import slate_bench as BENCH
    profile = measure_profile(args.models_dir)
    models = scan_models(args.models_dir)
    chosen, _plans = choose_model(models, profile, "balanced")
    if not chosen:
        print("ОШИБКА: локальных GGUF нет - замерять нечего")
        return 1
    cands = [("эталон", BENCH.bat_values())]
    for mode in ("balanced", "speed"):
        p = plan(mode, args.models_dir, profile=profile, models=models)
        if p.get("errors"):
            print("план %s с ошибками, пропускаю: %s" % (mode, p["errors"]))
            continue
        cands.append(("план %s" % mode, p["values"]))
    rep = BENCH.run_bench(cands, stop_engine=args.stop_engine, log=None)
    if not rep.get("ok"):
        print("ЗАМЕР НЕ ВЫПОЛНЕН: " + rep.get("error", ""))
        return 2
    print("")
    print("Результаты замера:")
    for r in rep["results"]:
        print("  %-18s decode %-6s prefill %-6s VRAM %-5s жив %s %s"
              % (r["name"], r.get("decode_med"), r.get("prefill"), r.get("vram_peak_gib"),
                 "да" if r.get("alive") else "нет", ("ошибки: " + "; ".join(r["errors"])) if r.get("errors") else ""))
    print("Рекомендация (после замера): %s - %s" % (rep["chosen"], rep["reason"]))
    if rep.get("stopped_engine") and rep.get("restored") is False:
        print("ВНИМАНИЕ: движок на %d после замера не поднялся - запустите C:\\llama\\stack-up.ps1"
              % BENCH.PROD_PORT)
    return 0


def write_from_bench(args):
    import slate_bench as BENCH
    if not os.path.exists(BENCH.SELECTION):
        print("Нет результатов замера (%s). Сначала --bench." % BENCH.SELECTION)
        return 4
    sel = json.load(open(BENCH.SELECTION, encoding="utf-8"))
    name = sel.get("chosen")
    values = (sel.get("values") or {}).get(name)
    if not values:
        print("В результатах замера нет значений для %s" % name)
        return 5
    if not args.yes:
        print("Запись не выполнена: нужен --yes. Выбрано замером: %s" % name)
        return 2
    errs, _w = settings.validate(values, settings.configured_upstream_port(values),
                                 gpu_count=(measure_profile(args.models_dir).get("gpu_count") or None))
    if errs:
        print("Запись отменена: " + "; ".join(errs))
        return 3
    res = settings.apply_bat(BAT, values, confirm=True, exe=EXE)
    print("Записано: %s. Бэкап: %s" % (name, res.get("backup")))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Подбор модели и флагов под ТТХ (офлайн)")
    ap.add_argument("--mode", default="balanced", choices=["balanced", "speed", "quality"])
    ap.add_argument("--models-dir", default=MODELS_DIR)
    ap.add_argument("--report", action="store_true", help="показать план (по умолчанию)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true", help="записать план в start-engine.bat")
    ap.add_argument("--yes", action="store_true", help="подтверждение записи (без него --write не пишет)")
    ap.add_argument("--bench", action="store_true",
                    help="замерить эталон и планы на этой машине, выбрать по результатам (bat не меняется)")
    ap.add_argument("--stop-engine", action="store_true",
                    help="разрешить остановку работающего движка на время замера (с восстановлением)")
    ap.add_argument("--from-bench", action="store_true",
                    help="с --write: записать конфигурацию, выбранную замером (setup-selection.json)")
    args = ap.parse_args(argv)
    if args.bench:
        return run_bench_cli(args)
    if args.from_bench:
        return write_from_bench(args)
    p = plan(args.mode, args.models_dir)
    if args.json:
        print(json.dumps(p, ensure_ascii=False, indent=1, default=str))
    else:
        prof = p["profile"]
        print("ТТХ: %s · %d ядер · RAM %.1f ГиБ · GPU %s (%.1f ГиБ VRAM)"
              % (prof.get("cpu_name") or "?", prof.get("cpu_logical") or 0, prof["ram_bytes"] / GIB,
                 ", ".join(g["name"] for g in prof["gpus"]) or "нет", prof["vram_max"] / GIB))
        if not p.get("ok") and "model" not in p:
            print("ОШИБКА:", p.get("reason") or p.get("errors"))
            return 1
        print("Режим: %s · модель: %s (%s)" % (args.mode, p["model"], p.get("quant") or "?"))
        for n in p["notes"]:
            print("  - " + n)
        for w in p["warnings"]:
            print("  ! " + w)
        for e in p["errors"]:
            print("  ОШИБКА: " + e)
        print("Команда:\n" + p["command"])
    if args.write:
        if not args.yes:
            print("Запись не выполнена: нужен --yes (покажу дифф через --report без --write).")
            return 2
        if p.get("errors"):
            print("Запись отменена: есть ошибки валидации.")
            return 3
        res = settings.apply_bat(BAT, p["values"], confirm=True, exe=EXE)
        print("Записано. Бэкап: %s" % res.get("backup"))
    return 0 if p.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
