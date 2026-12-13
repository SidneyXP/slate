"""Запуск: только настоящие GGUF-модели llama.cpp.

Запуск: python tests\test_guard.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate  # noqa: E402


def test_ple_rejected_by_name():
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "Qwen4-35B-A3B-PLE-Q4.gguf")
        with open(p, "wb") as f:
            f.write(b"GGUF")
        reason = slate.model_path_problem(p)
        assert "Strata" in reason or "вспомогательн" in reason, reason


def test_strata_pack_rejected():
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "M-Compact.strata")
        with open(p, "wb") as f:
            f.write(b"pack")
        reason = slate.model_path_problem(p)
        assert "Strata" in reason, reason


def test_missing_file_rejected():
    assert slate.model_path_problem(r"C:\nope\m.gguf")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
