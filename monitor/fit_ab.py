#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fit_ab.py - повторный парный замер: B (явный -ngl 42, fit off) против A (без -ngl, fit on).

Одна сессия, один отпуск боевого движка: порядок B, A. Нужен, чтобы отличить шум от эффекта
автоподгонки. Результат: setup-bench-results-fitab.{json,md}.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "fitab"
import setup_bench as B          # noqa: E402
import slate_setup as SS         # noqa: E402


def main():
    profile = SS.measure_profile()
    models = SS.scan_models()
    iq3 = next(m for m in models if (m.get("quant") or "").upper() == "IQ3_XXS")
    b_vals, _r, e1, _w = B.installer_values(iq3, profile, "balanced")
    a_vals = dict(b_vals)
    a_vals.pop("ngl", None)
    a_vals["fit"] = "on"
    a_vals["fit_target"] = "512"
    b_vals["fit"] = "off"                    # B: явный -ngl, подгонка выключена (как проверено)
    B.RUN = "fitab"
    cases = [("SB-B явный ngl 42, fit off", b_vals, "явный -ngl 42, --fit off"),
             ("SB-A без ngl, fit on", a_vals, "число слоёв выбирает --fit on")]
    try:
        rows = B.run_cases(cases)
    finally:
        B.say("восстанавливаю боевой движок (тем же bat)...")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))
    B.write_md(rows, "SB-B явный ngl 42, fit off")


if __name__ == "__main__":
    main()
