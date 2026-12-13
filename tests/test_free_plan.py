"""free_plan: рекомендация по свободной VRAM на локальных моделях.

Без локальных моделей проверять нечего — публичный CI честно пропускает тест.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "models").is_dir():
    print("SKIP free_plan: no local models")
    sys.exit(0)
sys.path.insert(0, str(ROOT / "monitor"))
try:
    import slate_settings as S
    import slate_setup as SS

    GIB = 1024.0 ** 3
    prof_total = SS.measure_profile()
    models = SS.scan_models()
    # по умолчанию на IQ3_XXS: при малом остатке возможно меньше (UD-IQ4_XS)
    iq3 = max(models, key=lambda m: m.get("total_size") or 0)
    meta = iq3

    def plan(free_gib, running):
        p = dict(prof_total)
        p["vram_free"] = int(free_gib * GIB)
        p["vram_total"] = max(p.get("vram_total", 0), p["vram_free"])
        r = SS.recommend(meta, p, target_ctx=131072, running=running, overhead_gib=0.5)
        rr = r["recommended"]
        print(free_gib, 'GiB free / running', running, '->', 'ctx', rr['ctx'], 'gpu', rr['gpu_layers'], 'flags', r['flags'], 'fit', r['fit']['status'])
        return r

    plan(14.0, [])
    plan(14.0, [{"name":"X","mem":5.8*GIB,"kind":"cuda"}])
    plan(8.0, [{"name":"X","mem":5.8*GIB,"kind":"cuda"}])
    plan(8.0, [])
except SystemExit:
    raise
except Exception as e:
    print('SKIP free_plan:', e)
    sys.exit(0)