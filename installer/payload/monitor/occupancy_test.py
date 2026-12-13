#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""occupancy_test.py - поведение A и B при VRAM, занятой ДО старта движка.

Держатель (отдельный процесс torch) занимает HOLD_GIB видеопамяти и держит её.
Затем по очереди поднимаются:
  A - план balanced БЕЗ -ngl, --fit on (подгонка выбирает слои под свободную память);
  B - тот же план с явным -ngl 42, --fit off (как сейчас в установщике).
Для каждого: поднялся ли движок, сколько слоёв (из лога подгонки), пик VRAM, и отвечает ли он
на короткий запрос. Результат: occupancy-result.json. Прод восстанавливается в конце.
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["SETUP_BENCH_RUN"] = "occupancy"
import setup_bench as B          # noqa: E402
import fitprobe as F             # noqa: E402
import slate_setup as SS         # noqa: E402

HOLD_GIB = float(os.environ.get("HOLD_GIB", "1.5"))
OUT = os.path.join(HERE, "occupancy-result.json")
HOLDER = (
    "import torch,time,sys\n"
    "x=torch.empty(int(float(sys.argv[1])*2**30),dtype=torch.uint8,device='cuda')\n"
    "print('held',flush=True)\n"
    "time.sleep(100000)\n"
)


def stop_production():
    import psutil
    for p in psutil.process_iter(["name", "cmdline"]):
        if (p.info["name"] or "").lower().startswith("llama-server"):
            p.terminate()
    time.sleep(5)
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower().startswith("llama-server"):
            p.kill()


def start_holder():
    h = subprocess.Popen([r"C:\Python315\python.exe", "-c", HOLDER, str(HOLD_GIB)],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = h.stdout.readline().strip()
    time.sleep(2)
    return h, line


def run_variant(name, vals):
    F.BASE = B.tokens_of(vals) + ["--verbosity", "4"]
    F.drop_leftovers()
    if os.path.exists(F.LOG):
        os.remove(F.LOG)
    args = F.variant({})
    free_before = F.gib(F.vram_total() - F.vram_used())
    B.say("== %s | свободно до старта: %s ГиБ" % (name, free_before))
    res = {"name": name, "free_before_gib": free_before, "ready": False, "answer": None,
           "fit_lines": [], "layers": None, "peak_gib": None, "crash": None}
    proc = F.server(args)
    try:
        res["ready"] = F.wait_ready(300)
        if not res["ready"]:
            res["crash"] = "не поднялся (процесс %s)" % ("умер" if proc.poll() is not None else "завис")
        else:
            tim, wall, obj = F.send(2, 16, salt=3)
            res["raw_reply"] = json.dumps(obj, ensure_ascii=False, default=str)[:400]
            ch = (obj.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            res["answer"] = msg.get("content") or msg.get("reasoning_content") or ""
            res["finish"] = ch.get("finish_reason")
            speeds = []
            for k in range(3):
                tim2, _w2, obj2 = F.send(4, 200, salt=10 + k)
                if tim2.get("predicted_per_second"):
                    speeds.append(round(tim2["predicted_per_second"], 1))
            res["decode_tok_s"] = speeds
            res["decode_med"] = sorted(speeds)[len(speeds) // 2] if speeds else None
            res["peak_gib"] = F.gib(F.vram_used())
    finally:
        time.sleep(2)
        res["alive_after"] = proc.poll() is None
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            pass
        F.kill_engines()
    txt = (open(F.LOG, encoding="utf-8", errors="replace").read() if os.path.exists(F.LOG) else "")
    import re
    txt = re.sub(r"\x1b\[[0-9;]*m", "", txt)
    res["fit_lines"] = [l for l in txt.splitlines() if re.search(
        r"failed to fit|successfully fit|projected|will leave|offloaded \d+/\d+|offloading \d+ repeating", l)][:6]
    m = [re.search(r"offloaded (\d+)/(\d+) layers", l) for l in res["fit_lines"]]
    m = [x for x in m if x]
    res["layers"] = "%s/%s" % m[-1].groups() if m else None
    if not res["ready"] and res["crash"] is None:
        res["crash"] = "нет ответа"
    B.say("   итог %s: ready=%s layers=%s peak=%s alive=%s crash=%s"
          % (name, res["ready"], res["layers"], res["peak_gib"], res.get("alive_after"), res["crash"]))
    return res


def main():
    profile = SS.measure_profile()
    models = SS.scan_models()
    iq3 = next(m for m in models if (m.get("quant") or "").upper() == "IQ3_XXS")
    a_vals, _r, _e, _w = B.installer_values(iq3, profile, "balanced")
    a_vals.pop("ngl", None)
    a_vals["fit"] = "on"
    a_vals["fit_target"] = "512"
    b_vals, _r2, _e2, _w2 = B.installer_values(iq3, profile, "balanced")
    b_vals["ngl"] = "42"
    b_vals["fit"] = "off"
    F.FORCE = True
    results = []
    B.say("останавливаю прод для теста")
    stop_production()
    holder, held = start_holder()
    B.say("держатель: %s, VRAM занята: %s ГиБ" % (held, F.gib(F.vram_used())))
    try:
        results.append(run_variant("A: без -ngl, fit on", a_vals))
        results.append(run_variant("B: -ngl 42, fit off", b_vals))
    finally:
        holder.kill()
        F.kill_engines()
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump({"hold_gib": HOLD_GIB, "results": results}, fh, ensure_ascii=False, indent=1, default=str)
        B.say("держатель остановлен, восстанавливаю прод")
        ok = B.restore_production()
        B.say("боевой движок на 8082: %s" % ("поднят" if ok else "НЕ ответил"))


if __name__ == "__main__":
    main()
