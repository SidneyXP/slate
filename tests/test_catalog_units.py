"""Юнит-проверки каталога без сети: компаньоны, Strata-паки, локальный скан.

Запуск: python tests\test_catalog_units.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate_catalog as catalog  # noqa: E402


def test_ple_is_companion():
    assert catalog.is_aux("Qwen4-35B-A3B-PLE-Q4.gguf") is True, "PLE не признан компаньоном"
    assert catalog.is_aux("model-Q4_K_M.gguf") is False, "обычный квант признан компаньоном"


def test_strata_pack_is_not_llama():
    assert catalog.engine_of(name="x.strata", arch="") == "strata"
    assert catalog.engine_of(name="x-PLE-Q4.gguf", arch="strata-ple") == "strata"
    assert catalog.engine_of(name="x-Q4_K_M.gguf", arch="qwen3moe") == "llama.cpp"
    assert catalog.engine_of(name="README.md", arch="") == "unknown"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
