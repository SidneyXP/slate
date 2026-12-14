# tests/test_engines.py
"""Реестр движков Slate: четыре движка, каталоги, пины и удаление.

Запуск: python tests\\test_engines.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_engines as engines  # noqa: E402

PINS = json.loads((ROOT / "installer" / "pins.json").read_text(encoding="utf-8"))


def test_four_engines_and_unique_ids():
    ids = engines.ids()
    assert ids == ["llama", "llama-upstream", "ik_llama", "strata"], ids
    assert len(set(ids)) == len(ids)
    for item in engines.ENGINES:
        for key in ("id", "title", "desc", "dir", "pin", "repo", "exe", "build"):
            assert key in item, (item.get("id"), key)


def test_engine_dirs_do_not_overlap():
    home = "C:/slate"
    seen = {}
    for item in engines.ENGINES:
        path = engines.dir_path(item, home)
        low = os.path.normcase(path)
        for other_id, other_path in seen.items():
            assert not (low == other_path or low.startswith(other_path + os.sep)
                        or other_path.startswith(low + os.sep)), \
                "каталоги движков пересекаются: %s и %s" % (item["id"], other_id)
        seen[item["id"]] = low
    assert len(engines.dirs(home)) == 4


def test_each_engine_pin_or_no_build():
    for item in engines.ENGINES:
        if item["build"] == "none":
            assert item["id"] == "ik_llama", item["id"]
            assert engines.pin_key(item) == ""
            assert engines.supported(item) is False, "слот без сборки не установим"
            continue
        key = engines.pin_key(item)
        assert key in PINS, (item["id"], key)
        assert PINS[key]["repo"] == engines.repo(item), item["id"]
        assert PINS[key]["version"], item["id"]


def test_serve_slot_is_prismml_and_others_are_side():
    serve = engines.serve_engine()
    assert serve["id"] == "llama" and serve["dir"] == ("bin",)
    assert serve["flavor"] == "prismml"
    assert 142 in serve["ggml_types"]
    for item in engines.ENGINES:
        if item["id"] != "llama":
            assert not item.get("serve"), item["id"]


def test_ik_llama_has_no_official_build():
    ik = engines.get("ik_llama")
    assert ik["repo"] == "ikawrakow/ik_llama.cpp"
    assert ik["build"] == "none"
    assert ik["platforms"] == ()


def test_meta_engine_prismml_not_upstream():
    # Ternary-Bonsai 2.5: PQ2_0 + теги prismml/llama.cpp -> PrismML, не upstream.
    got = engines.meta_engine(tags=["gguf", "prismml", "llama.cpp"],
                              quants=["PQ2_0"], names=["Ternary-Bonsai-2.5-27B-PQ2_0.gguf"])
    assert got == ("llama", "metadata"), got
    # обычный Q4_K_M из ggml-org -> upstream по метаданным
    got = engines.meta_engine(tags=["gguf", "llama.cpp"], quants=["Q4_K_M"],
                              names=["gpt-oss-20b-Q4_K_M.gguf"])
    assert got == ("llama-upstream", "metadata"), got
    # .strata — точный признак
    got = engines.meta_engine(tags=[], quants=[], names=["Bonsai-27B.strata"])
    assert got == ("strata", "exact"), got
    assert engines.meta_engine(tags=[], quants=[], names=["notes.txt"]) == ("", "")


def test_engine_for_ggml_types():
    assert engines.engine_for_ggml_types([142]) == "llama"
    assert engines.engine_for_ggml_types([142, 143]) == "llama"
    assert engines.engine_for_ggml_types([42, 12]) == ""
    assert engines.engine_for_ggml_types([]) == ""


def _fake_home(tmp):
    """HOME с рабочим слотом bin/ (активный PrismML), моделями и side-движком."""
    home = Path(tmp)
    (home / "bin").mkdir()
    (home / "bin" / "llama-server.exe").write_bytes(b"MZ")
    (home / "bin" / "cudart64_13.dll").write_bytes(b"dll")
    (home / "bin" / "cublas64_13.dll").write_bytes(b"dll")
    (home / "models").mkdir()
    (home / "models" / "m.gguf").write_bytes(b"GGUF")
    side = home / "engines" / "upstream"
    side.mkdir(parents=True)
    (side / "llama-server.exe").write_bytes(b"MZ")
    (side / "ggml-cuda.dll").write_bytes(b"dll")
    return str(home)


def test_delete_active_engine_refused():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home = _fake_home(tmp)
        try:
            engines.delete_engine("llama", home, active="llama")
        except engines.EngineError as exc:
            assert "активный" in str(exc).lower(), exc
            assert exc.code == 409, exc.code
        else:
            raise AssertionError("активный движок удалился")
        # рабочий слот bin защищён и без явного active (там общие CUDA DLL)
        try:
            engines.delete_engine("llama", home)
        except engines.EngineError as exc:
            assert "bin" in str(exc), exc
        else:
            raise AssertionError("рабочий слот bin удалился")
        assert (Path(home) / "bin" / "llama-server.exe").is_file()


def test_delete_inactive_keeps_models_and_shared_cuda_dlls():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home = _fake_home(tmp)
        res = engines.delete_engine("llama-upstream", home, active="llama")
        assert res["engine"] == "llama-upstream", res
        assert not (Path(home) / "engines" / "upstream").exists()
        # модели и общие CUDA DLL рабочего слота не тронуты
        assert (Path(home) / "models" / "m.gguf").is_file()
        assert (Path(home) / "bin" / "cudart64_13.dll").is_file()
        assert (Path(home) / "bin" / "cublas64_13.dll").is_file()
        assert (Path(home) / "bin" / "llama-server.exe").is_file()


def test_delete_missing_engine_reports_installed_state():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home = _fake_home(tmp)
        try:
            engines.delete_engine("strata", home)
        except engines.EngineError as exc:
            assert "не установлен" in str(exc), exc
        else:
            raise AssertionError("удаление неустановленного движка прошло")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINES TESTS OK")
