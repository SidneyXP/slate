# tests/test_engine_offer.py
"""Загрузка модели с чужим квантом: pre-flight предложение движка, а не таймаут.

Запуск: python tests\\test_engine_offer.py
"""
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="slate-offer-"))


def write_gguf(path, tensor_type=142, name="Ternary-Bonsai-2.5-27B-PQ2_0"):
    def s(text):
        b = text.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    kv = s("general.name") + struct.pack("<I", 8) + s(name)
    tensors = (s("output.weight") + struct.pack("<I", 2) + struct.pack("<QQ", 5120, 248320)
               + struct.pack("<I", tensor_type) + struct.pack("<Q", 0))
    Path(path).write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + kv + tensors + b"\0" * 64)
    return str(path)


def with_engine_support(value, fn):
    """Проба сборки слота: True/False/None без чтения bin/.

    Отказ до старта идёт через serve_build_reads (типы из заголовка GGUF против
    таблицы реестра), поэтому подменяем обе точки входа пробы.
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


class _NoJobs:
    @staticmethod
    def engine_job_running():
        return ""

    @staticmethod
    def self_update_restarting():
        return False


def _load(path, current, switch_result=None):
    """load_model без реального движка: подменяем switch_model/components."""
    saved = (slate.components, slate.switch_model)
    calls = {"n": 0}

    def switch(_target):
        calls["n"] += 1
        return switch_result or {"ok": True}

    slate.components, slate.switch_model = _NoJobs(), switch
    if not slate.APP.get("conf"):
        conf = dict(slate.CONF)
        conf["state_file"] = str(WORK / "slate.state.json")
        slate.APP["conf"] = conf
    try:
        return with_engine_support(current, lambda: slate.load_model(path, confirm=True)), calls
    finally:
        slate.components, slate.switch_model = saved


def test_prism_quant_refuses_and_offers_prismml():
    path = write_gguf(WORK / "pq2.gguf", 142)
    res, calls = _load(path, False)
    assert res["ok"] is False and res.get("quant_unsupported") is True, res
    offer = res.get("engine_offer") or {}
    assert offer.get("engine") == "prism", offer
    assert "PrismML" in (offer.get("title") or ""), offer
    assert offer.get("installable") is True, offer
    assert offer.get("dir", "").endswith("bin"), offer
    assert calls["n"] == 0, "движок запускался для несовместимого файла"


def _with_state(state, fn):
    """Подмена состояния движка (пин/версия) без запуска --version."""
    saved = slate.components.engine_install_state
    slate.components.engine_install_state = lambda engine_id, home=None: dict(state)
    try:
        return fn()
    finally:
        slate.components.engine_install_state = saved


def test_installed_engine_is_offered_as_switch():
    state = {"installed": True, "version": "b12368", "pinned": "prism-b12368-cefef7c",
             "matches_pin": True, "ok": True, "exe": "bin/llama-server.exe", "dir": "bin"}
    offer = _with_state(state, lambda: slate.engine_offer("prism"))
    assert offer.get("installed") is True, offer
    assert offer.get("action") == "switch", offer
    assert offer.get("matches_pin") is True, offer


def test_wrong_build_in_bin_is_not_installed():
    """Чужой exe в каталоге движка: не «установлен», предлагается пин-скачивание."""
    state = {"installed": True, "version": "b13146", "pinned": "prism-b12368-cefef7c",
             "matches_pin": False, "ok": False, "exe": "bin/llama-server.exe", "dir": "bin"}
    offer = _with_state(state, lambda: slate.engine_offer("prism"))
    assert offer.get("installed") is False, offer
    assert offer.get("action") == "download", offer
    assert offer.get("version") == "b13146" and offer.get("pinned"), offer


def test_compatible_model_has_no_engine_offer():
    path = write_gguf(WORK / "q4.gguf", 42, "Qwen4-35B-A3B-UD-Q4_K_M")
    res, _calls = _load(path, False)
    assert res["ok"] is True, res
    assert not res.get("engine_offer"), res


def test_engine_offer_from_log_line():
    offer = slate.offer_from_engine_log(
        "0.00.632.121 E gguf_init_from_reader: tensor 'output.weight' has invalid "
        "ggml type 142. should be in [0, 44)")
    assert offer.get("engine") == "prism", offer
    assert slate.offer_from_engine_log("all good, server is listening") == {}


def test_offer_is_reachable_from_the_dashboard():
    js = (ROOT / "monitor" / "web" / "slate-dash.js").read_text(encoding="utf-8")
    assert "engine_offer" in js, "дашборд не показывает предложение движка"
    for token in ("api/components/install", "api/components/switch", "api/models/preflight"):
        assert token in js, token
    setup = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    for token in ("api/components/switch", "data-switch", "Переключить движок"):
        assert token in setup, token
    src = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    for token in ("def engine_proposal_for_types", "def quant_engine_offer",
                  "def engine_offer", "def offer_from_engine_log", "def switch_engine",
                  "api/components/switch"):
        assert token in src, token


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINE OFFER TESTS OK")
