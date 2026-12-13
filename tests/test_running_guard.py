"""Трей: статус сервисов/портов и портируемые пути (без записи в пользовательские папки)."""
import importlib.util
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["SLATE_HOME"] = tempfile.mkdtemp(prefix="slate-tray-home-")

spec = importlib.util.spec_from_file_location("tray", ROOT / "llama-tray.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

print("llama running:", m._service_process_running("llama"))
print("slate running:", m._service_process_running("slate"))
states = m.port_states()
print("ports:", states)
assert isinstance(states, tuple) and len(states) == 2, states
assert all(isinstance(x, bool) for x in states), states
assert m._service_process_running("llama") in (True, False)
assert m._service_process_running("slate") in (True, False)
pid = m.pid_by_port(8082)
assert pid is None or isinstance(pid, int), pid
tip = m.tooltip_text()
assert "Slate" in tip and "Engine" in tip, tip
assert m.autostart_enabled() in (True, False)
assert str(m.BASE) == os.environ["SLATE_HOME"], (m.BASE, os.environ["SLATE_HOME"])
print("TRAY RUNNING GUARD OK")