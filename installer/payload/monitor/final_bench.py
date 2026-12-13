#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""final_bench.py - приёмка итогового варианта установщика полным замером.

Кейсы: FA - эталон (текущий start-engine.bat); FB - план balanced, который выдаёт установщик
в итоговом варианте (явный -ngl, --fit off, подбор по свободной VRAM). Харнесс fitprobe:
soak + stress + storm. Результат: setup-bench-results-final.{json,md}.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "final"
import setup_bench as B          # noqa: E402
import slate_setup as SS         # noqa: E402


def main():
    profile = SS.measure_profile()
    iq3 = next(m for m in SS.scan_models() if (m.get("quant") or "").upper() == "IQ3_XXS")
    fvals, rec, errs, warns = B.installer_values(iq3, profile, "balanced")
    if errs:
        print("ошибки плана:", errs)
        return 1
    B.say("итоговый план: ngl=%s ncmoe=%s cache=%s ctx=%s fit=%s"
          % (fvals.get("ngl"), fvals.get("n_cpu_moe"), fvals.get("moe_cache_mib"),
             fvals.get("ctx_size"), fvals.get("fit")))
    base = "FA эталон bat"
    cases = [(base, B.bat_values(), "текущий start-engine.bat"),
             ("FB итоговый установщик balanced", fvals, "явный -ngl, fit off, план по свободной VRAM")]
    try:
        rows = B.run_cases(cases)
    finally:
        B.say("восстанавливаю боевой движок (тем же bat)...")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))
    B.write_md(rows, base)


if __name__ == "__main__":
    main()
