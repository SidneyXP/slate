import importlib.util
import sys
from pathlib import Path


def load_tray():
    root = Path(__file__).resolve().parents[1]
    mod_path = root / "llama-tray.py"
    spec = importlib.util.spec_from_file_location("llama_tray_testmod", mod_path)
    mod = importlib.util.module_from_spec(spec)
    # Prevent side effects from __main__ guard (none) but setup_logging() runs at import.
    spec.loader.exec_module(mod)
    return mod


def test_services_only_slate():
    tray = load_tray()
    assert list(tray.SERVICES.keys()) == ["slate"]
    assert "llama" not in tray.SERVICES


def test_start_stack_starts_slate_only():
    tray = load_tray()
    calls = []
    tray.start_service = lambda name: calls.append(("start", name)) or True
    tray.stop_engine = lambda: calls.append(("stop_engine",))
    tray.stop_service = lambda name: calls.append(("stop", name))
    calls.clear()
    tray.start_stack()
    assert calls == [("start", "slate")]


def test_restart_stack_does_not_start_engine():
    tray = load_tray()
    calls = []
    tray.stop_service = lambda name: calls.append(("stop", name))
    tray.start_service = lambda name: calls.append(("start", name)) or True
    tray.wait_port = lambda *a, **k: True
    tray.restart_stack()
    assert ("start", "llama") not in calls
    assert ("start", "slate") in calls
    # Should only restart slate control plane.
    assert calls == [("stop", "slate"), ("start", "slate")]


def test_stop_stack_stops_engine_and_slate_without_starting():
    tray = load_tray()
    calls = []
    tray.stop_engine = lambda: calls.append(("stop_engine",))
    tray.stop_service = lambda name: calls.append(("stop", name))
    tray.start_service = lambda name: calls.append(("start", name)) or True
    tray.stop_stack()
    assert ("start", "llama") not in calls
    assert ("stop_engine",) in calls
    assert ("stop", "slate") in calls


def test_provider_label_uses_base_not_root():
    # Regression: old code referenced undefined ROOT.
    tray = load_tray()
    assert not hasattr(tray, "ROOT")
    assert hasattr(tray, "BASE")
    # Should not raise NameError.
    label = tray.provider_label()
    assert isinstance(label, str)
    assert "8082" in label or "Strata" in label
