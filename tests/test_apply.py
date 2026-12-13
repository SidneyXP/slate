"""apply_bat: dry-run не трогает файл, confirm пишет бэкап и канонический bat."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_settings as s  # noqa: E402

tmp = tempfile.mkdtemp(prefix="slate-apply-test-")
bat = os.path.join(tmp, "start-engine.bat")
canonical = ROOT / "start-engine.bat"
if canonical.is_file():
    shutil.copy(str(canonical), bat)
else:
    # Чистый checkout/CI: боевого bat нет. Тесту нужен формат, а не машина.
    with open(bat, "w", encoding="utf-8", newline="") as fh:
        fh.write('@echo off\r\n'
                 'rem synthetic start-engine\r\n'
                 '"C:\\tools\\llama-server.exe" --model "C:\\data\\m.gguf" '
                 '--ctx-size 4096 --temp 0.8\r\n')

orig = open(bat, encoding="utf-8").read()
vals, _ = s.parse_bat(orig)
vals["ctx_size"] = "16384"
vals["temp"] = "0.7"

dry = s.apply_bat(bat, vals, confirm=False)
assert open(bat, encoding="utf-8").read() == orig, "dry run изменил файл!"
print("dry-run: файл не тронут, changed =", dry["changed"])

res = s.apply_bat(bat, vals, confirm=True)
new = open(bat, encoding="utf-8").read()
assert res.get("backup") and os.path.isfile(res["backup"]), res
assert open(res["backup"], encoding="utf-8").read() == orig
vals2, unk = s.parse_bat(new)
assert vals2["ctx_size"] == "16384" and vals2["temp"] == "0.7", vals2
assert "16384" in new and "--ctx-size" in new
print("apply: backup =", os.path.basename(res["backup"]))
print("apply: новый bat содержит --ctx-size 16384, temp =", vals2["temp"])
print("diff lines:", len(res["diff"].splitlines()))
print("и шапка rem сохранилась:", new.splitlines()[1].startswith("rem"))
print("APPLY TEST OK")