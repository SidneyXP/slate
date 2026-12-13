"""Функции трея: порты, иконки, VBS. Иконки пишутся в temp, не в профиль пользователя."""
import importlib.util
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["SLATE_HOME"] = tempfile.mkdtemp(prefix="slate-tray-funcs-")

spec = importlib.util.spec_from_file_location("tray", ROOT / "llama-tray.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

states = m.port_states()
print("states (llama, slate):", states)
assert isinstance(states, tuple) and len(states) == 2, states
assert all(isinstance(x, bool) for x in states), states
print("pid8082:", m.pid_by_port(8082))
print("pid8080:", m.pid_by_port(8080))
assert m.pid_by_port(8082) is None or isinstance(m.pid_by_port(8082), int)
tip = m.tooltip_text()
print("tooltip:", tip.replace("\n", " | "))
assert "Slate" in tip, tip
print("autostart_enabled:", m.autostart_enabled())
assert m.autostart_enabled() in (True, False)

if m.Image is None:
    print("SKIP icons: Pillow not installed")
else:
    out = Path(tempfile.mkdtemp(prefix="slate-tray-icons-"))
    for st in ("ok", "part", "down"):
        img = m.make_icon_image(st)
        assert img.size == (64, 64), (st, img.size)
        img.resize((128, 128)).save(out / ("icon-%s.png" % st))
    print("icons ok:", out)

vbs = m.vbs_content()
print("vbs content:", vbs.strip())
assert "CreateObject" in vbs and "llama-tray.py" in vbs, vbs
print("TRAY FUNCS OK")