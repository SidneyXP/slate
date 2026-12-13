import sys
sys.path.insert(0, r"C:\llama\monitor")
import slate_settings as S
import slate_setup as SS

GIB = 1024.0 ** 3
prof_total = SS.measure_profile()
models = SS.scan_models()
# На домашнем ПК IQ3_XXS нет: берём самую крупную локальную модель (UD-IQ4_XS)
iq3 = max(models, key=lambda m: m.get("total_size") or 0)
meta = iq3

def plan(free_gib, running):
    p = dict(prof_total)
    p["vram_free_max"] = free_gib * GIB if free_gib is not None else 0
    p["engine_running"] = running
    return S.recommend(meta, p, "balanced")

full = plan(None, False)                 # старое поведение: без свободной памяти
total_gib = float(prof_total.get("vram_max") or 0) / GIB   # объём карты этой машины (на ноутбуке было 8)
idle = plan(total_gib - 0.4, False)      # почти вся VRAM свободна: чужие процессы держат 0.4 ГиБ
busy = plan(total_gib - 3.3, False)      # 3.3 ГиБ заняты чужими процессами
run = plan(total_gib - 3.3, True)        # движок запущен: план по общей VRAM + предупреждение

for name, r in [("full", full), ("idle 7.6", idle), ("busy 4.7", busy), ("engine running", run)]:
    v = r["values"]
    print("%-15s ngl=%s ncmoe=%s cache=%s ctx=%s budget=%s" % (
        name, v.get("ngl"), v.get("n_cpu_moe"), v.get("moe_cache_mib"), v.get("ctx_size"),
        r["estimates"].get("budget_gib")))
    for n in r["notes"]:
        if "свободно" in n.lower() or "свободн" in n.lower():
            print("   note:", n[:150])
    for w in r["warnings"]:
        if "Движок запущен" in w:
            print("   warn:", w[:120])

assert busy["estimates"]["budget_gib"] < full["estimates"]["budget_gib"], "busy plan must use less"
assert int(busy["values"]["n_cpu_moe"]) > int(full["values"]["n_cpu_moe"]), "busy plan must move experts to CPU"
assert run["values"] == full["values"], "engine running: same as total-based plan"
assert 0.2 < float(full["estimates"]["budget_gib"]) - float(idle["estimates"]["budget_gib"]) < 0.5, "idle: budget drops by the busy part only"
print("FREE-PLAN UNIT OK")
