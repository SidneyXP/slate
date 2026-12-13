# tests/test_model_lifecycle.py
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402


def test_select_engine_for_model():
    assert slate.engine_for_model("C:/m/model-Q4_K_M.gguf") == "llama.cpp"
    assert slate.engine_for_model("C:/m/Qwen.strata") == "strata"


def test_load_rejects_unknown():
    try:
        slate.plan_model_load("C:/m/mmproj-f16.gguf")
    except ValueError as e:
        msg = str(e).lower()
        assert "mmproj" in msg or "aux" in msg or "unsupported" in msg or "неподдерж" in msg
    else:
        raise AssertionError("expected ValueError")


def test_plan_model_load_llama():
    plan = slate.plan_model_load("C:/m/model-Q4_K_M.gguf")
    assert plan["engine"] == "llama.cpp"
    assert plan["path"].endswith("model-Q4_K_M.gguf")


def test_plan_model_load_strata():
    plan = slate.plan_model_load("C:/m/Qwen.strata")
    assert plan["engine"] == "strata"
    assert plan["path"].endswith("Qwen.strata")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
