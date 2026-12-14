# tests/test_engines.py
"""Реестр движков Slate: четыре движка, каталоги, таблица квантов и удаление.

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


def test_four_engines_unique_ids_and_fields():
    assert engines.ids() == ["prism", "upstream", "ik_llama", "strata"], engines.ids()
    for item in engines.ENGINES:
        for key in ("id", "title", "desc", "dir", "repo", "exe", "build", "enabled"):
            assert key in item, (item.get("id"), key)
        assert engines.pin_key(item) == item["id"], item["id"]


def test_engine_dirs_do_not_overlap():
    home = "C:/slate"
    seen = {}
    for item in engines.ENGINES:
        path = os.path.normcase(engines.dir_path(item, home))
        for other_id, other_path in seen.items():
            assert not (path == other_path or path.startswith(other_path + os.sep)
                        or other_path.startswith(path + os.sep)), \
                "каталоги движков пересекаются: %s и %s" % (item["id"], other_id)
        seen[item["id"]] = path
    assert len(engines.dirs(home)) == 4


def test_pins_use_engine_ids_and_exist():
    for item in engines.ENGINES:
        if item["build"] == "none":
            assert item["id"] == "ik_llama" and item["enabled"] is False
            continue
        assert item["id"] in PINS, item["id"]
        assert PINS[item["id"]]["repo"] == engines.repo(item), item["id"]
        assert PINS[item["id"]]["version"], item["id"]


def test_prism_is_the_serve_slot_and_ik_has_no_build():
    assert engines.serve_engine()["id"] == "prism"
    assert engines.serve_engine()["dir"] == ("bin",)
    assert engines.supported(engines.get("ik_llama")) is False
    assert engines.get("ik_llama")["build"] == "none"


def test_quant_table_is_the_single_source():
    # Ternary-Bonsai: PQ2_0 читает только PrismML — это данные таблицы, не UI.
    assert engines.engines_for_quant("PQ2_0") == ("prism",)
    assert engines.is_prism_only("PTQ1_0") is True
    assert engines.quant_engine("PQ2_0M") == "prism"
    # обычный квант читают обе сборки, предпочтение — upstream (порядок таблицы)
    assert engines.engines_for_quant("Q4_K_M") == ("upstream", "prism")
    assert engines.quant_engine("q4_k_m") == "upstream"
    # незнакомый квант таблица не знает: решение — по HF-тегам
    assert engines.engines_for_quant("Q9_ZZ") == ()
    assert engines.quant_engine("Q9_ZZ") == ""


def test_ggml_types_and_meta_engine():
    assert engines.engines_for_ggml_types([142]) == ("prism",)
    assert engines.engines_for_ggml_types([42]) == ("prism", "upstream")
    assert engines.engines_for_ggml_types([142, 42]) == ("prism",)
    assert engines.engine_for_ggml_types([142]) == "prism"
    assert engines.engine_for_ggml_types([]) == ""
    got = engines.meta_engine(tags=["gguf", "prismml", "llama.cpp"],
                              quants=["PQ2_0"], names=["Ternary-Bonsai-PQ2_0.gguf"])
    assert got == ("prism", "metadata"), got
    got = engines.meta_engine(tags=["gguf"], quants=["Q4_K_M"],
                              names=["gpt-oss-20b-Q4_K_M.gguf"])
    assert got == ("upstream", "metadata"), got
    assert engines.meta_engine(names=["m.strata"]) == ("strata", "exact")
    assert engines.meta_engine(names=["notes.txt"]) == ("", "")


def test_engine_for_exe_follows_configuration():
    with tempfile.TemporaryDirectory(prefix="slate-exe-") as tmp:
        home = Path(tmp)
        (home / "bin").mkdir()
        (home / "bin" / "llama-server.exe").write_bytes(b"MZ")
        side = home / "engines" / "upstream"
        side.mkdir(parents=True)
        (side / "llama-server.exe").write_bytes(b"MZ")
        assert engines.engine_for_exe(str(home / "bin" / "llama-server.exe"), tmp) == "prism"
        assert engines.engine_for_exe(str(side / "llama-server.exe"), tmp) == "upstream"
        assert engines.engine_for_exe(str(home / "elsewhere" / "x.exe"), tmp) == ""


def _fake_home(tmp):
    """HOME с рабочим слотом bin/, общими CUDA DLL, моделями и side-движком."""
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
    return str(home), side


def test_delete_active_engine_refused():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home, _side = _fake_home(tmp)
        try:
            engines.delete_engine("prism", home, active="prism")
        except engines.EngineError as exc:
            assert "активный" in str(exc).lower(), exc
            assert exc.code == 409, exc.code
        else:
            raise AssertionError("активный движок удалился")
        assert (Path(home) / "bin" / "llama-server.exe").is_file()


def test_delete_inactive_leaves_models_and_shared_cuda():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home, side = _fake_home(tmp)
        res = engines.delete_engine("upstream", home, active="prism")
        assert res["engine"] == "upstream" and res["removed"] >= 2, res
        assert not side.exists()
        assert (Path(home) / "models" / "m.gguf").is_file()
        assert (Path(home) / "bin" / "cudart64_13.dll").is_file()
        assert (Path(home) / "bin" / "llama-server.exe").is_file()


def test_delete_keeps_shared_cuda_inside_engine_dir():
    """Если в каталоге движка лежит общий cudart — он остаётся, движок уходит."""
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home, side = _fake_home(tmp)
        (side / "cudart64_13.dll").write_bytes(b"dll")
        res = engines.delete_engine("upstream", home, active="")
        assert "cudart64_13.dll" in res["kept"], res
        left = sorted(p.name for p in side.iterdir())
        assert left == ["cudart64_13.dll"], left
        assert (Path(home) / "models" / "m.gguf").is_file()


def test_delete_missing_engine_and_not_an_engine():
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home, _side = _fake_home(tmp)
        try:
            engines.delete_engine("strata", home)
        except engines.EngineError as exc:
            assert "не установлен" in str(exc), exc
        else:
            raise AssertionError("удаление неустановленного движка прошло")
        try:
            engines.delete_engine("python", home)
        except engines.EngineError as exc:
            assert "неизвестный движок" in str(exc), exc
        else:
            raise AssertionError("не-движок удалился")


def test_delete_refuses_when_files_are_held():
    """Занятые процессом файлы: «остановите сервер», каталог не тронут."""
    with tempfile.TemporaryDirectory(prefix="slate-engines-") as tmp:
        home, side = _fake_home(tmp)
        saved = os.rename

        def deny(_src, _dst):
            raise PermissionError(32, "file is in use")

        os.rename = deny
        try:
            try:
                engines.delete_engine("upstream", home, active="prism")
            except engines.EngineError as exc:
                assert "остановите сервер" in str(exc), exc
                assert exc.code == 409, exc.code
            else:
                raise AssertionError("удаление при занятых файлах прошло")
        finally:
            os.rename = saved
        assert side.is_dir()
        assert (side / "llama-server.exe").is_file(), "частичное удаление"
        assert (Path(home) / "models" / "m.gguf").is_file()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINES TESTS OK")
