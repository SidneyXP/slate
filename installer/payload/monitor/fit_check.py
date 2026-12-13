#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fit_check.py - проверка варианта A: установщик БЕЗ явного -ngl, с --fit on.

Сравнивается с R1 из setup-bench-results-v2 (явный -ngl 42, --fit on - где подгонка
не работает). Тот же харнесс, тот же план balanced, та же модель; меняется только
то, что число слоёв на GPU выбирает автоподгонка движка.
Результат: setup-bench-results-fitcheck.{json,md}; вывод строк подгонки из лога.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "fitcheck"
import setup_bench as B          # noqa: E402
import fitprobe as F             # noqa: E402
import slate_setup as SS         # noqa: E402


def main():
    profile = SS.measure_profile()
    models = SS.scan_models()
    iq3 = next(m for m in models if (m.get("quant") or "").upper() == "IQ3_XXS")
    vals, _rec, errs, _w = B.installer_values(iq3, profile, "balanced")
    if errs:
        print("ошибки плана:", errs)
        return 1
    vals.pop("ngl", None)                   # ключевое отличие: число слоёв решает подгонка
    vals["fit"] = "on"
    vals["fit_target"] = "512"
    B.RUN = "fitcheck"
    cases = [("SB-FIT балансировка без -ngl", vals,
              "план balanced, но -ngl не задан: слои выбирает --fit on (fit-target 512)")]
    try:
        rows = B.run_cases(cases)
    finally:
        B.say("восстанавливаю боевой движок (тем же bat)...")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))
    for r in rows:
        log = r.get("log") or ""
        fit_lines = [l for l in re.split(r"\s\|\|\s", log) if re.search(r"fit|adjust|ngl|layers", l, re.I)]
        print("FIT-СТРОКИ:", fit_lines[:6])
    B.write_md(rows, "SB-FIT балансировка без -ngl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
