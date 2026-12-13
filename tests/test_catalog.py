# tests/test_catalog.py
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_catalog as catalog


def test_engine_of_llama_gguf():
    assert catalog.engine_of(name="Model-Q4_K_M.gguf", arch="qwen35moe") == "llama.cpp"


def test_engine_of_strata_pack():
    assert catalog.engine_of(name="Qwen4-35B-A3B-Compact.strata", arch="") == "strata"
    assert catalog.engine_of(name="Qwen4-35B-A3B-PLE-Q4.gguf", arch="strata-ple") == "strata"


def test_aux_not_runnable():
    assert catalog.is_aux("mmproj-model-f16.gguf") is True
    assert catalog.is_runnable_local("C:/m/mmproj-model-f16.gguf") is False
    assert catalog.is_runnable_local("C:/m/model-Q4_K_M.gguf") is True


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
