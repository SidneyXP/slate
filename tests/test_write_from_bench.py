"""write_from_bench: запись выбранного замера в bat.

Нужны локальные setup-selection.json и start-engine.bat; в публичном checkout
их нет — тест честно пропускается.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEL = ROOT / "monitor" / "setup-selection.json"
BAT = ROOT / "start-engine.bat"
if not (SEL.is_file() and BAT.is_file()):
    print("SKIP write_from_bench: no local setup-selection/start-engine.bat")
    sys.exit(0)

sys.path.insert(0, str(ROOT / "monitor"))
import slate_setup as SS  # noqa: E402
import slate_bench as BENCH  # noqa: E402

tmp = tempfile.mkdtemp(prefix="slate-fb-")
bat_copy = os.path.join(tmp, "start-engine.bat")
shutil.copy(str(BAT), bat_copy)
# в копии заведомо расходимся с рекомендацией: без этого шага bat уже совпадает с замером
raw = open(bat_copy, "rb").read().replace(b"--n-gpu-layers 42", b"--n-gpu-layers 1")
open(bat_copy, "wb").write(raw)
orig = open(bat_copy, "rb").read()

SS.BAT = bat_copy  # пишем только в копию
sel = json.load(open(SEL, encoding="utf-8"))
chosen = sel["chosen"]
vals = sel["values"][chosen]
print("chosen:", chosen, "| ngl", vals.get("ngl"), "ncmoe", vals.get("n_cpu_moe"), "cache", vals.get("moe_cache_mib"), "fit", vals.get("fit"))

args = argparse.Namespace(yes=True, models_dir=SS.MODELS_DIR)
rc = SS.write_from_bench(args)
assert rc == 0, rc
new = open(bat_copy, "rb").read()
assert new != orig
text = new.decode("utf-8", "replace")
assert "--n-gpu-layers %s" % vals["ngl"] in text, "ngl not written"
assert "--n-cpu-moe %s" % vals["n_cpu_moe"] in text, "ncmoe not written"
assert "--fit off" in text, "fit not written"
bak = [f for f in os.listdir(tmp) if f.startswith("start-engine.bat.")]
assert bak, "backup missing"
assert open(os.path.join(tmp, bak[0]), "rb").read() == orig, "backup content differs"
print("WRITE-FROM-BENCH OK (бэкап: %s)" % bak[0])