import json, re, sys
from pathlib import Path

PINS = Path(__file__).resolve().parents[1] / "installer" / "pins.json"
def test_pins():
    data = json.loads(PINS.read_text(encoding="utf-8"))
    for comp in ("python", "llama", "strata"):
        assert comp in data, comp
        for art in data[comp]["artifacts"]:
            assert art["url"].startswith("https://github.com/"), art
            assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art
            assert art["file"].endswith((".zip", ".tar.gz")), art
    assert data["llama"]["version"] == "b13146"
    assert data["python"]["version"].startswith("3.13.")

if __name__ == "__main__":
    test_pins(); print("pins ok")
