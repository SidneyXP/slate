import json, re, sys
from pathlib import Path

PINS = Path(__file__).resolve().parents[1] / "installer" / "pins.json"
PINS_MAC = Path(__file__).resolve().parents[1] / "installer" / "pins-mac.json"
def test_pins():
    data = json.loads(PINS.read_text(encoding="utf-8"))
    for comp in ("python", "prism", "upstream", "strata"):
        assert comp in data, comp
        for art in data[comp]["artifacts"]:
            assert art["url"].startswith("https://github.com/"), art
            assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art
            assert art["file"].endswith((".zip", ".tar.gz")), art
    # PQ2_0/PTQ1_0 (Ternary-Bonsai) читает только форк PrismML: пин на его сборку.
    assert data["prism"]["version"] == "prism-b12368-cefef7c"
    assert data["prism"]["repo"] == "PrismML-Eng/llama.cpp"
    assert data["prism"]["cuda"] == "13.3"
    assert data["python"]["version"].startswith("3.13.")

def test_mac_pins_same_ids_as_registry():
    mac = json.loads(PINS_MAC.read_text(encoding="utf-8"))
    win = json.loads(PINS.read_text(encoding="utf-8"))
    assert mac["prism"]["version"] == win["prism"]["version"]
    assert mac["prism"]["repo"] == win["prism"]["repo"]
    for art in mac["prism"]["artifacts"]:
        assert "PrismML-Eng/llama.cpp" in art["url"], art
        assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art
    assert mac["upstream"]["version"] == win["upstream"]["version"] == "b13265"
    assert [a["arch"] for a in mac["upstream"]["artifacts"]] == ["arm64"]
    assert mac["strata"]["repo"] == win["strata"]["repo"]

if __name__ == "__main__":
    test_pins()
    test_mac_pins_same_ids_as_registry()
    print("pins ok")
