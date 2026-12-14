"""Settings must distinguish a BAT model path from a locally cataloged model."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_stale_bat_model_is_marked_without_hiding_bat_settings():
    js = (ROOT / "monitor" / "web" / "settings.js").read_text(encoding="utf-8")
    assert "function modelInLocalCatalog(path)" in js
    assert "(m.files || []).some(f => normPath(f.path) === key)" in js
    assert "в каталоге моделей не обнаружена" in js
    assert "модель не обнаружена в каталоге; настройки взяты из start-engine.bat" in js
    # Keep the BAT model as an editable target even when it is absent locally.
    assert "const bp = batModelPath();" in js
    assert "if (bp && !have(bp)) add(bp" in js


def test_release_payload_matches_settings_source():
    source = (ROOT / "monitor" / "web" / "settings.js").read_bytes()
    payload = (ROOT / "installer" / "payload" / "monitor" / "web" / "settings.js").read_bytes()
    assert payload == source, "installer payload must ship the same Settings UI"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("SETTINGS MODEL PICKER TESTS OK")
