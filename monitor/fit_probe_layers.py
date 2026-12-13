#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fit_probe_layers.py - что решает --fit on без -ngl: только загрузка, без генерации.

Запускает план balanced без -ngl с --verbosity 4, ждёт готовности, сохраняет строки
про слои/подгонку/буферы и пик VRAM, гасит пробирку, восстанавливает боевой движок.
"""
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "fitlayers"
import setup_bench as B          # noqa: E402
import fitprobe as F             # noqa: E402
import slate_setup as SS         # noqa: E402

OUT = os.path.join(HERE, "fit-layers-probe.txt")


def main():
    profile = SS.measure_profile()
    models = SS.scan_models()
    iq3 = next(m for m in models if (m.get("quant") or "").upper() == "IQ3_XXS")
    vals, _rec, errs, _w = B.installer_values(iq3, profile, "balanced")
    vals.pop("ngl", None)
    vals["fit"] = "on"
    vals["fit_target"] = "512"
    F.FORCE = True
    F.BASE = B.tokens_of(vals) + ["--verbosity", "4"]
    try:
        F.drop_leftovers()
        foreign = F.foreign_engine()
        if foreign:
            import subprocess
            subprocess.run(["taskkill", "/F", "/PID", str(foreign), "/T"], capture_output=True, timeout=60)
            F.kill_engines(mine=F.OWNED + [foreign])
        if os.path.exists(F.LOG):
            os.remove(F.LOG)
        args = F.variant({})
        proc = F.server(args)
        ready = F.wait_ready(300)
        time.sleep(3)
        used = F.gib(F.vram_used())
        txt = (open(F.LOG, encoding="utf-8", errors="replace").read() if os.path.exists(F.LOG) else "")
        txt = re.sub(r"\x1b\[[0-9;]*m", "", txt)
        keep = [l for l in txt.splitlines() if re.search(
            r"fit|offload|layers|n_gpu|ngl|CUDA0|buffer size|compute buffer|KV buffer|model buffer", l, re.I)]
        with open(OUT, "w", encoding="utf-8") as fh:
            fh.write("ready=%s vram_after_load_gib=%s\n" % (ready, used))
            fh.write("\n".join(keep) + "\n")
        print("ready", ready, "vram", used)
        for l in keep[:30]:
            print(l[:200])
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            pass
        F.kill_engines()
        B.say("восстанавливаю боевой движок (тем же bat)...")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))


if __name__ == "__main__":
    main()
