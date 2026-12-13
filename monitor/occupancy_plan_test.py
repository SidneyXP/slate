#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""occupancy_plan_test.py - приёмка подбора по свободной VRAM.

Два сценария, прод остановлен на время теста:
  busy - держатель занимает HOLD_GIB (3 ГиБ), план строится ПОСЛЕ его старта (свободная память
         из NVML), движок поднимается с этим планом, меряем decode и prefill;
  idle - держатель не запускается, план по полной свободной памяти (контроль: обычный случай
         не должен ухудшиться относительно эталона R1 ~29-31 tok/s).
Результат: occupancy-plan-result.json. Прод восстанавливается в конце.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "occplan"
import setup_bench as B          # noqa: E402
import fitprobe as F             # noqa: E402
import slate_setup as SS         # noqa: E402
import occupancy_test as O       # noqa: E402

OUT = os.path.join(HERE, "occupancy-plan-result.json")


def plan_values(iq3):
    profile = SS.measure_profile()
    vals, rec, errs, warns = B.installer_values(iq3, profile, "balanced")
    return vals, rec, profile, errs


def bench(name, vals):
    F.BASE = B.tokens_of(vals)
    res = O.run_variant(name, vals)
    return res


def main():
    results = []
    O.stop_production()
    holder = None
    try:
        # busy: держатель поднят ДО замера профиля, как при реальной чужой нагрузке
        holder, held = O.start_holder()
        B.say("busy: держатель %s, VRAM занята %s ГиБ" % (held, F.gib(F.vram_used())))
        iq3 = next(m for m in SS.scan_models() if (m.get("quant") or "").upper() == "IQ3_XXS")
        vals, rec, profile, errs = plan_values(iq3)
        B.say("busy план: ngl=%s ncmoe=%s cache=%s ctx=%s ошибки=%s"
              % (vals.get("ngl"), vals.get("n_cpu_moe"), vals.get("moe_cache_mib"), vals.get("ctx_size"), errs))
        r = bench("busy: план по свободной VRAM", vals)
        r["plan"] = {k: vals.get(k) for k in ("ngl", "n_cpu_moe", "moe_cache_mib", "ctx_size", "cache_type_k")}
        r["free_at_plan_gib"] = F.gib(profile.get("vram_free_max") or 0)
        results.append(r)
    finally:
        if holder:
            holder.kill()
        F.kill_engines()

    # idle: держатель снят, план по полной свободной памяти
    try:
        B.say("idle: держатель снят")
        iq3 = next(m for m in SS.scan_models() if (m.get("quant") or "").upper() == "IQ3_XXS")
        vals, rec, profile, errs = plan_values(iq3)
        B.say("idle план: ngl=%s ncmoe=%s cache=%s ctx=%s ошибки=%s"
              % (vals.get("ngl"), vals.get("n_cpu_moe"), vals.get("moe_cache_mib"), vals.get("ctx_size"), errs))
        r = bench("idle: план по полной VRAM", vals)
        r["plan"] = {k: vals.get(k) for k in ("ngl", "n_cpu_moe", "moe_cache_mib", "ctx_size", "cache_type_k")}
        r["free_at_plan_gib"] = F.gib(profile.get("vram_free_max") or 0)
        results.append(r)
    finally:
        F.kill_engines()
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump({"results": results}, fh, ensure_ascii=False, indent=1, default=str)
        B.say("восстанавливаю прод")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))


if __name__ == "__main__":
    main()
