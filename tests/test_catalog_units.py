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


def test_companion_file_names_cover_other_and_aux_lists():
    d = {
        "other_files": [{"name": "tokenizer/tokenizer.json", "size": 1}],
        "companions": [{"name": "Model-PLE-Q4.gguf", "size": 2}],
        "mmproj_files": [{"name": "mmproj-Model-f16.gguf", "size": 3}],
        "draft_files": [{"name": "DFlash2/Model-MTP.gguf", "size": 4}],
    }
    assert catalog.companion_file_names(d) == {
        "tokenizer/tokenizer.json", "Model-PLE-Q4.gguf",
        "mmproj-Model-f16.gguf", "DFlash2/Model-MTP.gguf",
    }
    # небезопасные/пустые имена в набор не попадают
    assert catalog.companion_file_names(
        {"other_files": [{"name": "../x.json"}, {"name": "C:/y.bin"}, {"name": ""}]}) == set()


def test_companions_listed_requires_every_requested_name():
    d = {
        "other_files": [{"name": "tokenizer/tokenizer.json"}],
        "companions": [{"name": "Model-PLE-Q4.gguf"}],
        "mmproj_files": [], "draft_files": [],
    }
    orig = catalog.detail
    catalog.detail = lambda repo: d
    try:
        assert catalog.companions_listed("org/model", [{"name": "tokenizer/tokenizer.json"}]) is True
        assert catalog.companions_listed("org/model", ["Model-PLE-Q4.gguf"]) is True
        # модель в запросе не из other_files/aux-набора: нужен явный companions
        assert catalog.companions_listed(
            "org/model", [{"name": "tokenizer/tokenizer.json"},
                          {"name": "Model-Q4_K_M.gguf"}]) is False
        assert catalog.companions_listed("org/model", [{"name": "secret/unknown.bin"}]) is False
        assert catalog.companions_listed("org/model", []) is False
    finally:
        catalog.detail = orig


def test_has_companion_files_detects_non_model_requests():
    assert catalog.has_companion_files([{"name": "Model-Q4_K_M.gguf"}]) is False
    assert catalog.has_companion_files([{"name": "pack.strata"}]) is False
    assert catalog.has_companion_files([{"name": "tokenizer/tokenizer.json"}]) is True
    assert catalog.has_companion_files([{"name": "mmproj-Model-f16.gguf"}]) is True
    assert catalog.has_companion_files([]) is False


def test_downloads_start_rejects_companions_without_flag():
    with tempfile.TemporaryDirectory() as tmp:
        dl = catalog.Downloads(tmp)
        for name in ("tokenizer/tokenizer.json", "Qwen4-35B-A3B-PLE-Q4.gguf",
                     "MTP/sidecar.json", "README.md"):
            try:
                dl.start("org/model", [{"name": name, "size": 1}])
            except ValueError as exc:
                assert "разрешения" in str(exc), (name, exc)
            else:
                raise AssertionError("компаньон принят без флага: %r" % (name,))
        assert dl.list() == []


def _wait_terminal(dl, job_id, timeout=20):
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = {x["id"]: x for x in dl.list()}.get(job_id)
        if job and job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError("job не завершился: %r" % (job_id,))


def test_downloads_start_accepts_explicit_companions_with_flag():
    old = catalog.HF_WEB
    catalog.HF_WEB = "http://127.0.0.1:1"      # воркер не должен идти в реальный HF
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dl = catalog.Downloads(tmp)
            job = dl.start("org/model", [
                {"name": "Model-Q4_K_M.gguf", "size": 0},
                {"name": "tokenizer/tokenizer.json", "size": 0},
                {"name": "Qwen4-35B-A3B-PLE-Q4.gguf", "size": 0},
            ], allow_companions=True)
            assert job["files"] == ["Model-Q4_K_M.gguf", "tokenizer/tokenizer.json",
                                    "Qwen4-35B-A3B-PLE-Q4.gguf"], job
            assert job["companions"] == ["tokenizer/tokenizer.json",
                                         "Qwen4-35B-A3B-PLE-Q4.gguf"], job
            assert job["dest_dir"] == catalog._dest_dir(tmp, "org/model")
            final = _wait_terminal(dl, job["id"])
            assert final["status"] in ("error", "cancelled"), final   # сеть отключена
    finally:
        catalog.HF_WEB = old


def test_companion_gate_does_not_change_catalog_filtering():
    # классификация/фильтры каталога не расслабляются: компаньон не становится моделью
    files = [{"name": "Model-Q4_K_M.gguf", "size": 1},
             {"name": "tokenizer/tokenizer.json", "size": 2},
             {"name": "Model-PLE-Q4.gguf", "size": 3},
             {"name": "pack.strata", "size": 4}]
    assert [f["name"] for f in catalog.pick_downloadable_files(files)] == [
        "Model-Q4_K_M.gguf", "pack.strata"]
    assert catalog.downloadable_kind({"filename": "tokenizer/tokenizer.json"}) == ""
    assert catalog.downloadable_kind({"filename": "Model-PLE-Q4.gguf"}) == ""
    assert catalog.is_downloadable_file("tokenizer/tokenizer.json") is False
    assert catalog.is_downloadable_file("Model-PLE-Q4.gguf") is False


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


def test_lora_and_imatrix_are_companions():
    # LoRA-адаптер и imatrix-калибровка - не кванты модели: 0.2 ГиБ "модель" 35B
    for name in ("lora/Model-LoRA.gguf",
                 "v2/lora/Qwen4-35B-A3B-Uncensored-Heretic-v2-LoRA.gguf",
                 "Qwen4-35B-A3B-LoRA.gguf",
                 "Qwen4-35B-A3B-imatrix.gguf",
                 "imatrix.gguf"):
        assert catalog.is_aux(name) is True, name
        assert catalog.is_downloadable_file(name) is False, name
        assert catalog.engine_of(name=name) == "unknown", name
    assert catalog.is_aux("Model-Q4_K_M.gguf") is False
    assert catalog.is_aux("flora-Q4_K_M.gguf") is False


def test_detail_lora_and_imatrix_not_quants():
    fake = {"id": "acme/Model-GGUF", "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 20_000_000_000},
        {"rfilename": "v2/lora/Model-LoRA.gguf", "size": 200_000_000},
        {"rfilename": "Model-imatrix.gguf", "size": 400_000_000},
    ], "gguf": {"architecture": "qwen3moe"}}
    d = _with_fake_json(fake, lambda: catalog.detail("acme/Model-GGUF"))
    assert [g["series"] for g in d["groups"]] == ["Model-Q4_K_M.gguf"], d["groups"]
    comp = {f["name"] for f in d["companions"]}
    assert comp == {"v2/lora/Model-LoRA.gguf", "Model-imatrix.gguf"}, comp
    assert d["gguf_packs"] == 1, d["gguf_packs"]


def test_adapter_only_repo_is_not_a_model():
    fake = {"id": "acme/Model-LoRA-GGUF", "siblings": [
        {"rfilename": "lora/Model-LoRA.gguf", "size": 200_000_000},
    ], "gguf": {"architecture": "qwen3moe"}}
    d = _with_fake_json(fake, lambda: catalog.detail("acme/Model-LoRA-GGUF"))
    assert d["groups"] == [], d["groups"]
    assert d["downloadable"] is False
    assert d["downloadable_kind"] == ""
    assert catalog.filter_downloadable_search_items([d]) == []


def test_strata_mtp_pack_is_draft_not_model():
    # MTP-пак Strata - draft-голова (~0.3 ГиБ), а не модель: в группы не попадает
    fake = {"id": "strata-engine/Model-Strata", "siblings": [
        {"rfilename": "Model-Compact.strata", "size": 11_000_000_000},
        {"rfilename": "Model-MTP.strata", "size": 300_000_000},
    ], "gguf": {"architecture": "strata-ple"}}
    d = _with_fake_json(fake, lambda: catalog.detail("strata-engine/Model-Strata"))
    assert [g["series"] for g in d["groups"]] == ["Model-Compact.strata"], d["groups"]
    assert [f["name"] for f in d["draft_files"]] == ["Model-MTP.strata"], d["draft_files"]


def test_strata_vision_pack_is_companion():
    # Vision-пак Strata - проектор изображений (аналог mmproj), не модель
    assert catalog.is_downloadable_file("Model-Vision.strata") is False
    assert catalog.is_downloadable_file("Model-Compact.strata") is True
    fake = {"id": "strata-engine/Model-Strata", "siblings": [
        {"rfilename": "Model-Compact.strata", "size": 11_000_000_000},
        {"rfilename": "Model-Vision.strata", "size": 900_000_000},
    ], "gguf": {"architecture": "strata-ple"}}
    d = _with_fake_json(fake, lambda: catalog.detail("strata-engine/Model-Strata"))
    assert [g["series"] for g in d["groups"]] == ["Model-Compact.strata"], d["groups"]
    assert [f["name"] for f in d["companions"]] == ["Model-Vision.strata"], d["companions"]


def test_scan_local_vision_strata_is_companion():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "strata-engine__Model")
        os.makedirs(d)
        for n in ("Model-Compact.strata", "Model-Vision.strata"):
            with open(os.path.join(d, n), "wb") as fh:
                fh.write(b"pack")
        rows = catalog.scan_local(tmp, None, "")
        assert len(rows) == 1, rows
        assert [c["name"] for c in rows[0]["companions"]] == ["Model-Vision.strata"]


def test_scan_local_lora_is_not_a_model():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "acme__Model-GGUF")
        os.makedirs(os.path.join(d, "lora"))
        with open(os.path.join(d, "Model-Q4_K_M.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        with open(os.path.join(d, "lora", "Model-LoRA.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        rows = catalog.scan_local(tmp, None, "")
        model = [r for r in rows if r["runnable"]]
        assert len(model) == 1, rows
        assert model[0]["total_size"] == 4
        aux = [r for r in rows if not r["runnable"]]
        assert len(aux) == 1 and aux[0]["aux"] is True, rows
        assert "Strata" not in aux[0]["reason"], aux[0]
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "acme__Model-GGUF")
        os.makedirs(d)
        with open(os.path.join(d, "Model-Q4_K_M.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        with open(os.path.join(d, "Model-LoRA.gguf"), "wb") as fh:
            fh.write(b"GGUF")
        rows = catalog.scan_local(tmp, None, "")
        assert len(rows) == 1, rows
        assert [c["name"] for c in rows[0]["companions"]] == ["Model-LoRA.gguf"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
