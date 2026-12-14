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
    assert d["runnable"] is False, "Strata-репозиторий напрямую запускать нельзя"
    assert d["engine"] == "strata"
    assert d["downloadable"] is True
    assert [g["series"] for g in d["groups"]] == ["Qwen4-35B-A3B-Compact.strata"]
    assert d["groups"][0]["kind"] == "strata"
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

def test_detail_mixed_repo_keeps_gguf_runnable_and_strata_downloadable():
    fake = {"id": "acme/Mixed-Strata-GGUF", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 4_000_000_000},
        {"rfilename": "Model.strata", "size": 1_000_000_000},
    ], "gguf": {"architecture": "llama"}}

    d = _with_fake_json(fake, lambda: catalog.detail("acme/Mixed-Strata-GGUF"))
    assert d["runnable"] is True
    assert d["downloadable"] is True
    assert d["engine"] == "llama.cpp"
    kinds = {(g["series"], g.get("kind"), g.get("engine"), g.get("runnable")) for g in d["groups"]}
    assert ("Model-Q4_K_M.gguf", "llama.cpp", "llama.cpp", True) in kinds
    assert ("Model.strata", "strata", "strata", False) in kinds
    assert [p["name"] for p in d["strata_packs"]] == ["Model.strata"]


def test_detail_other_files_lists_non_model_siblings():
    fake = {"id": "acme/Model-GGUF", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 4_000_000_000},
        {"rfilename": "mmproj-Model-f16.gguf", "size": 100_000_000},
        {"rfilename": "tokenizer/tokenizer.json", "size": 12_345},
        {"rfilename": "tokenizer/chat_template.jinja", "size": 678},
        {"rfilename": "README.md", "size": 42},
    ], "gguf": {"architecture": "qwen3moe"}}

    d = _with_fake_json(fake, lambda: catalog.detail("acme/Model-GGUF"))
    other = {f["name"]: f["size"] for f in d["other_files"]}
    assert other == {
        "tokenizer/tokenizer.json": 12_345,
        "tokenizer/chat_template.jinja": 678,
        "README.md": 42,
    }, other
    # model/companion gguf уже отдаются отдельными полями, не дублируются
    assert all(not name.endswith(".gguf") for name in other), other
    assert [g["series"] for g in d["groups"]] == ["Model-Q4_K_M.gguf"]


def test_detail_other_files_empty_for_model_only_repo():
    fake = {"id": "acme/Model-GGUF", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 4_000_000_000},
    ], "gguf": {"architecture": "qwen3moe"}}
    d = _with_fake_json(fake, lambda: catalog.detail("acme/Model-GGUF"))
    assert d["other_files"] == []


def test_safe_rel_accepts_safe_relative_subpaths():
    safe = catalog._safe_rel
    assert safe("tokenizer/chat_template.jinja") == "tokenizer/chat_template.jinja"
    assert safe("DFlash2\\tiny-Q4_K_M.gguf") == "DFlash2/tiny-Q4_K_M.gguf"
    assert safe("a/b/c/Model.strata") == "a/b/c/Model.strata"
    assert safe("Model-Q4_K_M.gguf") == "Model-Q4_K_M.gguf"
    assert safe("tokenizer/tokenizer.json") == "tokenizer/tokenizer.json"


def test_safe_rel_rejects_unsafe_paths_per_segment():
    bad = [
        "", "   ", " tokenizer/tokenizer.json ", "../x.gguf", "a/../../x.gguf", "a/../x.gguf",
        "/abs/x.gguf", "\\abs\\x.gguf", "C:/x.gguf", "c:\\x.gguf",
        "//server/share/x.gguf", "x.gguf:ads", "a/x.gguf:ads",
        "tokenizer//x.gguf", "tokenizer/./x.gguf", "tokenizer/../x.gguf",
        "tokenizer/.hidden/x.gguf", ".hidden/x.gguf",
        "tokenizer/ x.gguf", "tokenizer/x.gguf ",
        "tokenizer/x./x.gguf", "tokenizer/x /x.gguf",
        "tokenizer/x?.gguf", "tokenizer/x*.gguf", "tokenizer/x<.gguf",
        "tokenizer/x>.gguf", "tokenizer/x|.gguf", 'tokenizer/x".gguf',
        "tokenizer/x\x01.gguf",
        "CON", "con/x.gguf", "nul.gguf", "com1.gguf", "lpt9/x.gguf",
        "tokenizer/CON.txt", "tokenizer/aux.json",
    ]
    for name in bad:
        assert catalog._safe_rel(name) == "", name


def test_scan_local_marks_ple():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "strata-engine__Repo")
        os.makedirs(d)
        with open(os.path.join(d, "Qwen4-35B-A3B-PLE-Q4.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        with open(os.path.join(d, "Qwen4-35B-A3B-Compact.strata"), "wb") as fh:
            fh.write(b"pack")
        rows = catalog.scan_local(tmp, None, "")
        row = [r for r in rows if r["series"] == "Qwen4-35B-A3B-Compact"][0]
        assert row["engine"] == "strata", row
        assert row["runnable"] is False
        assert (row.get("header") or {}).get("arch", "") in ("", "strata-ple")
        assert all("PLE" not in f["name"].upper() for f in row["files"])
        assert [c["name"] for c in row["companions"]] == ["Qwen4-35B-A3B-PLE-Q4.gguf"]


def test_scan_local_gguf_is_runnable():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "acme__Model-GGUF")
        os.makedirs(d)
        with open(os.path.join(d, "Model-Q4_K_M.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        with open(os.path.join(d, "Model-Q4_K_M-PLE.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        rows = catalog.scan_local(tmp, None, "")
        assert len(rows) == 1, rows
        assert rows[0]["engine"] == "llama.cpp"
        assert rows[0]["runnable"] is True
        assert rows[0]["total_size"] == 4


def test_scan_local_ple_only_dir_shows_row():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "strata-engine__Qwen4-35B-A3B-Strata")
        os.makedirs(d)
        with open(os.path.join(d, "Qwen4-35B-A3B-PLE-Q4.gguf"), "wb") as f:
            f.write(b"GGUF")
        rows = catalog.scan_local(tmp)
        assert len(rows) == 1, rows
        r = rows[0]
        assert r["engine"] == "strata", r
        assert r["runnable"] is False, r
        assert r["files"][0]["name"].endswith("PLE-Q4.gguf"), r


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
