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


def _with_fake_json(payload, fn):
    old = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (payload, {})
    try:
        return fn()
    finally:
        catalog._get_json = old


def test_detail_strata_repo():
    fake = {"id": "strata-engine/Qwen4-35B-A3B-Strata", "siblings": [
        {"rfilename": "Qwen4-35B-A3B-Compact.strata", "size": 11_490_000_000},
        {"rfilename": "Qwen4-35B-A3B-PLE-Q4.gguf", "size": 11_520_226_288},
    ], "gguf": {"architecture": "strata-ple"}}

    d = _with_fake_json(fake, lambda: catalog.detail("strata-engine/Qwen4-35B-A3B-Strata"))
    assert d["runnable"] is False, "Strata-репозиторий признан запускаемым"
    assert d["engine"] == "strata"
    assert d["groups"] == []
    assert d["strata_packs"][0]["name"].endswith(".strata")


def test_detail_gguf_repo_is_runnable():
    fake = {"id": "acme/Model-GGUF", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 4_000_000_000},
        {"rfilename": "mmproj-Model-f16.gguf", "size": 100_000_000},
    ], "gguf": {"architecture": "qwen3moe"}}

    d = _with_fake_json(fake, lambda: catalog.detail("acme/Model-GGUF"))
    assert d["runnable"] is True
    assert d["engine"] == "llama.cpp"
    assert [g["series"] for g in d["groups"]] == ["Model-Q4_K_M.gguf"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
