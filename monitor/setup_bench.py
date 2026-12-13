#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""setup_bench.py - сравнение: что выбрал бы установщик против текущей боевой конфигурации.

Методика та же, что у fitprobe (soak / stress / storm, пик VRAM, decode/prefill), на
том же изолированном порту 8092. Отличие: базой служит не bat-команда, а полный
набор флагов, который строит slate_setup/recommend для каждого кандидата.

Кейсы:
  A  - текущий start-engine.bat как есть (эталон, «не хуже текущей» сравниваем с ним);
  R1 - установщик, режим balanced, модель, которую он выбрал (IQ3_XXS);
  R2 - установщик, режим speed (та же модель);
  R3 - установщик, режим quality (та же модель, KV f16);
  R4 - альтернатива, которую установщик ИСКЛЮЧИЛ (IQ4_XS, balanced) - проверка правила.

Перед запуском боевой движок на 8082 гасится (VRAM одна на всех), после прогона
восстанавливается тем же start-engine.bat.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fitprobe as F            # noqa: E402  (соберёт BASE из bat, nvml, функции прогона)
import slate_bench as BENCH       # noqa: E402  (общий поиск pythonw для восстановления прода)
import slate_setup as SS        # noqa: E402
import slate_settings as S      # noqa: E402

RUN = os.environ.get("SETUP_BENCH_RUN", "v2")
OUT_JSON = os.path.join(HERE, "setup-bench-results-%s.json" % RUN)
OUT_MD = os.path.join(HERE, "setup-bench-results-%s.md" % RUN)
BAT = r"C:\llama\start-engine.bat"
ENGINE_LAUNCHER = os.path.join(HERE, "engine-start.pyw")
PYTHONW = BENCH.PYTHONW
DROP_VALUE_KEYS = {"api_key_file", "log_file", "port", "host"}   # fitprobe задаёт свои (8092, без ключа)


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def tokens_of(values):
    """Значения -> токены флагов для fitprobe.variant(); ключ, лог, порт и хост - не наши."""
    v = {k: x for k, x in values.items() if k not in DROP_VALUE_KEYS}
    toks = []
    for chunk in S.build_chunks(v):
        toks += chunk.split(" ")
    return toks


def bat_values():
    text, _ = S.read_bat_text(BAT)
    vals, _ = S.parse_bat(text)
    return vals


def installer_values(meta, profile, mode):
    base = bat_values()
    base.update({"model": meta["path"], "hf_repo": ""})
    rec = S.recommend(meta, profile, mode)
    base.update(rec["values"])
    errs, warns = S.validate(base, 8082, gpu_count=profile.get("gpu_count") or None)
    return base, rec, errs, warns


def ngl_from_log(path):
    if not path or not os.path.exists(path):
        return None
    txt = open(path, encoding="utf-8", errors="replace").read()
    m = re.findall(r"offloaded (\d+)/(\d+) layers", txt)
    return "%s/%s" % m[-1] if m else None


def restore_production():
    """Поднять боевой движок тем же bat-файлом (как restart_engine в Slate)."""
    ps = ("Start-Process -WindowStyle Hidden -FilePath '%s' -ArgumentList '\"%s\" \"%s\"'"
          % (PYTHONW, ENGINE_LAUNCHER, BAT))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=60)
    for _ in range(120):
        time.sleep(3)
        try:
            import urllib.request
            with urllib.request.urlopen("http://127.0.0.1:8082/health", timeout=3) as r:
                if b"ok" in r.read():
                    return True
        except Exception:
            pass
    return False


def run_cases(cases):
    results = []
    F.FORCE = True                          # гасим боевой движок на 8082 (VRAM одна на всех)
    for name, values, meta_note in cases:
        F.BASE = tokens_of(values)
        say("=== %s ===" % name)
        say("флаги: %s" % " ".join(F.BASE)[:400])
        row = F.run_case(name, over={}, env={})
        row["plan"] = {k: values.get(k) for k in ("model", "ngl", "n_cpu_moe", "moe_cache_mib",
                                                 "ctx_size", "cache_type_k", "spec_type", "fit", "fit_target")}
        row["plan"]["model"] = os.path.basename(str(row["plan"].get("model") or ""))
        row["note"] = meta_note
        results.append(row)
        with open(OUT_JSON, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=1, default=str)
        say("итог: %s" % {k: row.get(k) for k in ("med_tg", "med_pp", "peak_gib", "alive_after",
                                                  "crash", "ngl_loaded")})
    return results


def fmt(v, nd=1):
    return "-" if v is None else (("%." + str(nd) + "f") % v if isinstance(v, float) else str(v))


def write_md(results, base_name):
    base = next((r for r in results if r["name"] == base_name), None)
    lines = ["# Сравнение: установщик vs текущая конфигурация (%s)" % RUN, "",
             "Методика: fitprobe (soak 14 запросов, stress 30→95% контекста, storm 3 клиента), "
             "порт 8092, та же модель и промпты. «Не хуже» = decode и prefill не ниже 95% эталона, "
             "пик VRAM < 7.6 ГиБ, движок жив, без CUDA OOM.", "",
             "| кейс | план: ngl / ncmoe / кэш MiB / ctx / KV | decode мед. | prefill мед. | пик VRAM ГиБ | жив | крах | vs эталон decode | vs эталон prefill | вердикт |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        if r.get("skipped"):
            lines.append("| %s | - | - | - | - | - | %s | - | - | пропущен |" % (r["name"], r["skipped"]))
            continue
        vd = vp = None
        if base and base.get("med_tg") and r.get("med_tg"):
            vd = r["med_tg"] / base["med_tg"]
        if base and base.get("med_pp") and r.get("med_pp"):
            vp = r["med_pp"] / base["med_pp"]
        try:
            peak = float(r.get("peak_gib") or 0)
        except ValueError:
            peak = 0
        ok = (r.get("alive_after") and not r.get("crash") and peak < 7.6
              and (vd is None or vd >= 0.95) and (vp is None or vp >= 0.95))
        verdict = "не хуже" if ok else "ХУЖЕ/риск"
        if r["name"] == base_name:
            verdict = "эталон"
        p = r.get("plan") or {}
        plan_txt = "%s / %s / %s / %s / %s" % (p.get("ngl", "-"), p.get("n_cpu_moe", "-"),
                                              p.get("moe_cache_mib", "-"), p.get("ctx_size", "-"),
                                              p.get("cache_type_k", "-"))
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["name"], plan_txt, fmt(r.get("med_tg")), fmt(r.get("med_pp"), 0),
            r.get("peak_gib"), "да" if r.get("alive_after") else "**нет**",
            (r.get("crash") or "-")[:70].replace("|", "/"),
            fmt(vd, 2) if vd is not None else "-", fmt(vp, 2) if vp is not None else "-", verdict))
    with open(OUT_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return "\n".join(lines)


def main():
    base_name = "SB-A эталон bat"
    profile = SS.measure_profile()
    models = SS.scan_models()
    iq3 = next(m for m in models if (m.get("quant") or "").upper() == "IQ3_XXS")
    iq4 = next(m for m in models if (m.get("quant") or "").upper() == "IQ4_XS")
    chosen, _ = SS.choose_model(models, profile, "balanced")
    say("установщик выбрал для balanced: %s" % chosen["meta"]["quant"])
    cases = [(base_name, bat_values(), "текущий start-engine.bat, без изменений")]
    if RUN == "v2":
        cases.append(("SB-A2 контроль bat (повтор)", bat_values(), "повтор эталона: дрейф машины"))
    for mode, label in (("balanced", "SB-R1 установщик balanced"), ("speed", "SB-R2 установщик speed"),
                        ("quality", "SB-R3 установщик quality")):
        v, rec, errs, warns = installer_values(iq3, profile, mode)
        say("%s: ngl=%s ncmoe=%s cache=%s ctx=%s kv=%s errors=%s"
            % (label, v.get("ngl"), v.get("n_cpu_moe"), v.get("moe_cache_mib"),
               v.get("ctx_size"), v.get("cache_type_k"), errs))
        cases.append((label, v, "IQ3_XXS, " + mode + "; предупреждения: " + "; ".join(warns)[:120]))
    if RUN == "v1":
        v4, rec4, errs4, warns4 = installer_values(iq4, profile, "balanced")
        cases.append(("R4 исключённый IQ4_XS balanced", v4,
                      "установщик исключил по предупреждению: " + "; ".join(rec4["warnings"])[:160]))
    try:
        results = run_cases(cases)
    finally:
        say("восстанавливаю боевой движок (тем же bat)...")
        ok = restore_production()
        say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил - смотрите Engine log"))
    md = write_md(results, base_name)
    print(md)


if __name__ == "__main__":
    main()
