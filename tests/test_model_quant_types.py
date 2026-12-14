# tests/test_model_quant_types.py
"""Несовместимое квантование: понятная ошибка до старта движка, а не «не ответил за 90 с».

Регрессия: Ternary-Bonsai-2.5-27B-PQ2_0.gguf (ggml type 142, форк PrismML) на
upstream llama.cpp b13146 падает в "tensor 'output.weight' has invalid ggml
type 142. should be in [0, 44)", а Slate показывал только общий таймаут.
Запуск: python tests\\test_model_quant_types.py
"""
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="slate-quant-"))


def write_gguf(path, tensor_type=142, name="Ternary-Bonsai-2.5-27B-PQ2_0", tensor="output.weight"):
    """Минимальный GGUF: строка метаданных general.name + один тензор нужного типа."""
    def s(text):
        b = text.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    kv = s("general.name") + struct.pack("<I", 8) + s(name)
    tensors = (s(tensor) + struct.pack("<I", 2) + struct.pack("<QQ", 5120, 248320)
               + struct.pack("<I", tensor_type) + struct.pack("<Q", 0))
    Path(path).write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + kv + tensors + b"\0" * 64)
    return str(path)


def with_engine_support(value, fn):
    """Проба движка: True/False/None без чтения реального bin/.

    Предложение движка и отказ до старта идут через serve_build_reads (типы из
    заголовка GGUF сравниваются с реестром), поэтому подменяем обе точки входа.
    """
    saved_reads = slate.serve_build_reads
    saved_probe = slate.llama_engine_supports_prism_types
    saved_current = slate.current_engine_id
    slate.serve_build_reads = lambda types, bin_dir="": value
    slate.llama_engine_supports_prism_types = lambda bin_dir="": value
    slate.current_engine_id = lambda: "prism"      # рабочий слот bin/ по конфигурации
    try:
        return fn()
    finally:
        slate.serve_build_reads = saved_reads
        slate.llama_engine_supports_prism_types = saved_probe
        slate.current_engine_id = saved_current


def test_weights_collect_tensor_types():
    p = write_gguf(WORK / "a.gguf", 142)
    assert slate.Weights(p).dtypes == {142}, slate.Weights(p).dtypes
    p2 = write_gguf(WORK / "b.gguf", 42)
    assert slate.Weights(p2).dtypes == {42}


def test_quant_problem_names_type_and_way_out():
    p = write_gguf(WORK / "pq2.gguf", 142)
    msg = with_engine_support(False, lambda: slate.unsupported_quant_problem(p))
    assert "PQ2_0" in msg and "142" in msg, msg
    assert "PrismML" in msg, msg


def test_quant_problem_silent_when_engine_supports():
    p = write_gguf(WORK / "pq2-ok.gguf", 142)
    assert with_engine_support(True, lambda: slate.unsupported_quant_problem(p)) == ""


def test_quant_problem_silent_for_upstream_types():
    p = write_gguf(WORK / "q2.gguf", 42)
    assert with_engine_support(False, lambda: slate.unsupported_quant_problem(p)) == ""
    assert with_engine_support(None, lambda: slate.unsupported_quant_problem(p)) == ""


def test_quant_problem_silent_when_support_unknown():
    p = write_gguf(WORK / "pq2-unknown.gguf", 142)
    assert with_engine_support(None, lambda: slate.unsupported_quant_problem(p)) == ""


def test_engine_probe_reads_type_name_from_libs():
    bin_dir = WORK / "bin-fork"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "llama-server.exe").write_bytes(b"MZ")
    (bin_dir / "llama.dll").write_bytes(b"\x00ggml_type_name PQ2_0\x00")
    assert slate.llama_engine_supports_prism_types(str(bin_dir)) is True
    stock = WORK / "bin-stock"
    stock.mkdir(exist_ok=True)
    (stock / "llama-server.exe").write_bytes(b"MZ")
    (stock / "llama.dll").write_bytes(b"\x00ggml_type_name Q2_0\x00")
    assert slate.llama_engine_supports_prism_types(str(stock)) is False
    empty = WORK / "bin-empty"
    empty.mkdir(exist_ok=True)
    assert slate.llama_engine_supports_prism_types(str(empty)) is None


def test_load_model_refuses_before_starting_engine():
    """Несовместимый файл: отказ с причиной, движок не запускался."""
    p = write_gguf(WORK / "refuse.gguf", 142)
    saved_components = slate.components
    saved_switch = slate.switch_model
    started = {"called": False}

    def boom(*a, **kw):
        started["called"] = True
        return {"ok": True}

    class _NoJobs:
        @staticmethod
        def engine_job_running():
            return ""

        @staticmethod
        def self_update_restarting():
            return False

    slate.components, slate.switch_model = _NoJobs(), boom
    try:
        def run():
            return slate.load_model(p, confirm=True)
        res = with_engine_support(False, run)
    finally:
        slate.components, slate.switch_model = saved_components, saved_switch
    assert res["ok"] is False, res
    assert not started["called"], "движок запускался для несовместимого файла"
    assert "PQ2_0" in res["error"], res


def test_engine_log_tail_explains_ggml_type():
    msg = slate.explain_engine_failure(
        "0.00.632.121 E gguf_init_from_reader: tensor 'output.weight' has invalid "
        "ggml type 142. should be in [0, 44)")
    assert "PQ2_0" in msg and "142" in msg, msg


def test_engine_log_tail_explains_failed_load_and_vram():
    load_msg = slate.explain_engine_failure(
        "E llama_model_load: error loading model: failed to load model from C:\\m\\x.gguf")
    assert "загрузить" in load_msg.lower() or "не загрузилась" in load_msg.lower(), load_msg
    vram = slate.explain_engine_failure(
        "E ggml_backend_cuda_buffer_type_alloc_buffer: allocating 7000 MiB: cudaMalloc failed: out of memory")
    assert "VRAM" in vram or "видеопамят" in vram.lower(), vram
    assert slate.explain_engine_failure("all good, server is listening") == ""


def make_state(known=None):
    conf = dict(slate.CONF)
    conf["state_file"] = str(WORK / "slate.state.json")
    Path(conf["state_file"]).write_text("{}", encoding="utf-8")
    slate.APP["conf"] = conf          # display_name читает conf через APP (router_models_list)
    st = slate.State(conf, None, None, None)
    st.known = known or {}
    st.reachable = False
    return st


def with_selected(path_value, fn):
    saved = slate.bat_values
    slate.bat_values = lambda: ({"model": path_value} if path_value else {})
    try:
        return fn()
    finally:
        slate.bat_values = saved


def test_header_shows_selected_model_not_stale_state():
    """Шапка: выбранная в поле «Модель» модель, а не имя из прошлого запуска."""
    selected = write_gguf(WORK / "Ternary-Bonsai-2.5-27B-PQ2_0.gguf", 142)
    stale = str(WORK / "Qwen4-35B-A3B-UD-IQ3_XXS.gguf")
    st = make_state({"name": "Qwen4-35B-A3B-UD-IQ3_XXS", "path": stale})
    got = with_selected(selected, st.display_name)
    assert got == "Ternary-Bonsai-2.5-27B-PQ2_0", got


def test_header_drops_deleted_model_name():
    st = make_state({"name": "Qwen4-35B-A3B-UD-IQ3_XXS", "path": str(WORK / "gone.gguf")})
    got = with_selected("", st.display_name)
    assert got == "", got


def test_header_keeps_loaded_engine_model():
    st = make_state({"name": "old", "path": str(WORK / "old.gguf")})
    st.reachable = True
    st.props = {"model_path": str(WORK / "Loaded.gguf")}
    assert with_selected(str(WORK / "Selected.gguf"), st.display_name) == "Loaded"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
