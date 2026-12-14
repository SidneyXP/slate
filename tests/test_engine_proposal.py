# tests/test_engine_proposal.py
"""Шаг 5: предложение движка при загрузке модели — pre-flight по заголовку GGUF.

Проверяем главный путь (разбор заголовка GGUF существующим парсером Weights и
сверка с таблицей «квант -> движок» из реестра slate_engines), fallback по
тексту ошибки живого движка и то, что совместимая модель не получает лишних
предложений. Сеть и C:\\llama не нужны: заголовки GGUF собираются в tests/
(см. tests/gguf_headers.py), реестр на время теста подменяется мини-реестром
с тем же интерфейсом.

Запуск: python tests\\test_engine_proposal.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
sys.path.insert(0, str(ROOT / "tests"))
import slate  # noqa: E402
import slate_catalog as catalog  # noqa: E402
import gguf_headers  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WORK = Path(tempfile.mkdtemp(prefix="slate-proposal-"))
BONSAI = "prism-ml/Ternary-Bonsai-2.5-27B-GGUF"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeRegistry(object):
    """Мини-реестр с интерфейсом slate_engines (тесты не зависят от диска)."""

    def __init__(self, engines, serve_id, installed_ids=()):
        self.ENGINES = list(engines)
        self._by = {e["id"]: e for e in self.ENGINES}
        self._serve = serve_id
        self._installed = set(installed_ids)

    def get(self, engine_id):
        return self._by.get(str(engine_id or ""))

    def ids(self):
        return [e["id"] for e in self.ENGINES]

    def serve_engine(self):
        return self._by.get(self._serve) or {}

    def installed(self, engine, home=None):
        return str((engine or {}).get("id") or "") in self._installed

    def repo(self, engine):
        return str((engine or {}).get("repo") or "")

    def engine_for_ggml_types(self, types):
        want = {int(t) for t in (types or ())}
        if not want:
            return ""
        for eng in self.ENGINES:
            known = {int(t) for t in (eng.get("ggml_types") or ())}
            if known and want <= known:
                return eng["id"]
        return ""


def registry(serve_id="upstream", installed_ids=()):
    """Реестр как в slate_engines: PrismML читает PQ2_0, upstream — нет."""
    return FakeRegistry([
        {"id": "prism", "title": "llama.cpp · PrismML", "repo": "PrismML-Eng/llama.cpp",
         "ggml_types": (142, 143, 145), "quants": ("PQ2_0", "PTQ1_0", "PQ2_0M")},
        {"id": "upstream", "title": "llama.cpp · upstream", "repo": "ggml-org/llama.cpp",
         "ggml_types": (), "quants": ()},
        {"id": "ik_llama", "title": "ik_llama.cpp", "repo": "ikawrakow/ik_llama.cpp",
         "ggml_types": (200,), "quants": ("IQ2_K",)},
    ], serve_id=serve_id, installed_ids=installed_ids)


def with_build(reads, fn):
    """Проба сборки рабочего слота: True/False/None без чтения bin/."""
    saved = slate.serve_build_reads
    slate.serve_build_reads = lambda types, bin_dir="": reads
    try:
        return fn()
    finally:
        slate.serve_build_reads = saved


def proposal(path, reg):
    return slate.model_engine_proposal(path, registry=reg)


# ------------------------------------------------------------ заголовок GGUF

def test_pq2_0_header_gets_message_and_offer_before_start():
    """PQ2_0 на upstream: сообщение и предложение появляются ДО запуска движка."""
    path = gguf_headers.write_gguf(WORK / "pq2.gguf", tensor_types=(142,))
    reg = registry(serve_id="upstream")
    got = with_build(False, lambda: proposal(path, reg))
    assert got, "нет предложения для PQ2_0"
    assert got["engine"] == "prism", got
    assert got["action"] == "download", got          # сборки PrismML на диске нет
    assert got["installed"] is False, got
    assert got["quants"] == ["PQ2_0"] and got["types"] == [142], got
    assert "PQ2_0" in got["message"] and "142" in got["message"], got["message"]
    assert "PrismML" in got["message"], got["message"]
    assert got["href"].startswith("setup.html?engine=prism"), got


def test_installed_engine_is_offered_as_switch_not_download():
    """Подходящий движок уже установлен — предлагаем переключить, не скачать."""
    path = gguf_headers.write_gguf(WORK / "pq2-installed.gguf", tensor_types=(142,))
    reg = registry(serve_id="upstream", installed_ids=("prism",))
    got = with_build(False, lambda: proposal(path, reg))
    assert got and got["action"] == "switch", got
    assert got["installed"] is True, got
    assert "переключите" in got["message"].lower(), got["message"]


def test_compatible_model_gets_no_offer():
    """Совместимый файл (обычный ggml-тип) не получает ни сообщения, ни предложения."""
    path = gguf_headers.write_gguf(WORK / "q4.gguf", tensor_types=(12, 0),
                                   name="gpt-oss-20b-Q4_K_M")
    for reads in (True, False, None):
        got = with_build(reads, lambda: proposal(path, registry(serve_id="upstream")))
        assert got is None, got
        assert with_build(reads, lambda: slate.unsupported_quant_problem(
            path, slate.model_engine_proposal(path, registry=registry(serve_id="upstream")))) == ""


def test_serve_slot_build_reads_type_is_not_offered():
    """Рабочий слот сам читает тип (сборка PrismML в bin/) — предложения нет."""
    path = gguf_headers.write_gguf(WORK / "pq2-ok.gguf", tensor_types=(142,))
    got = with_build(True, lambda: proposal(path, registry(serve_id="prism")))
    assert got is None, got


def test_unknown_type_is_not_offered():
    """Тип, которого нет ни у одного движка реестра, не выдумывает совет."""
    path = gguf_headers.write_gguf(WORK / "weird.gguf", tensor_types=(199,))
    got = with_build(False, lambda: proposal(path, registry(serve_id="upstream")))
    assert got is None, got


def test_several_engines_choose_registry_order():
    """Подходят несколько движков — берём первый по порядку реестра."""
    engines = [
        {"id": "ik_llama", "title": "ik_llama.cpp", "ggml_types": (200,), "quants": ("IQ2_K",)},
        {"id": "prism", "title": "llama.cpp · PrismML", "ggml_types": (142, 200),
         "quants": ("PQ2_0", "IQ2_K")},
    ]
    path = gguf_headers.write_gguf(WORK / "iq2.gguf", tensor_types=(200,))
    reg = FakeRegistry(engines, serve_id="upstream")
    got = with_build(False, lambda: proposal(path, reg))
    assert got and got["engine"] == "ik_llama", got
    assert got["quants"] == ["IQ2_K"], got


def test_tensor_types_come_from_header_not_from_name():
    """Расширение/имя файла не решают: тип берётся из заголовка GGUF."""
    path = gguf_headers.write_gguf(WORK / "looks-like-q4-Q4_K_M.gguf", tensor_types=(142,))
    got = with_build(False, lambda: proposal(path, registry(serve_id="upstream")))
    assert got and got["quants"] == ["PQ2_0"], got


# ------------------------------------------------------- fallback по ошибке

def test_error_text_fallback_names_engine_from_registry():
    """Ошибка от уже запущенного движка: тип из текста, движок из реестра."""
    saved_reg = slate.engine_registry
    slate.engine_registry = registry(serve_id="upstream")
    try:
        msg = with_build(False, lambda: slate.explain_engine_failure(
            "0.00.632.121 E gguf_init_from_reader: tensor 'output.weight' has invalid "
            "ggml type 142. should be in [0, 44)"))
    finally:
        slate.engine_registry = saved_reg
    assert "PQ2_0" in msg and "142" in msg, msg
    assert "PrismML" in msg, msg
    assert "«Компонентах»" in msg, msg
    assert with_build(False, lambda: slate.explain_engine_failure(
        "all good, server is listening")) == ""


# ------------------------------------------- метаданные HF: fallback по тегам

def test_hf_fixture_sends_ternary_bonsai_to_prismml():
    """Фикстура ответа HF (Ternary-Bonsai): PQ2_0 -> PrismML, а не upstream."""
    card = _fixture("hf_ternary_bonsai_search.json")[0]
    hint = catalog.engine_hint(card)
    assert hint == ("llama", "metadata"), (hint, card.get("id"))
    assert card["id"] == BONSAI, card["id"]

    saved = catalog._get_json
    catalog._get_json = lambda url, timeout=20: ([card], {})
    try:
        got = catalog.search(q="bonsai", engine="llama")
        other = catalog.search(q="bonsai", engine="llama-upstream")
    finally:
        catalog._get_json = saved
    assert [x["id"] for x in got["items"]] == [BONSAI], got["items"]
    assert other["items"] == [], other["items"]


def test_hf_fixture_detail_marks_each_quant_engine():
    """Деталь по той же фикстуре: PQ2_0/PTQ1_0 — PrismML, Q2_0 — upstream."""
    detail = _fixture("hf_ternary_bonsai_detail.json")
    saved = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (detail, {})
    try:
        row = catalog.detail(BONSAI)
    finally:
        catalog._get_json = saved
    by_quant = {g.get("quant"): g.get("engine_hint") for g in row["groups"]}
    assert by_quant.get("PQ2_0") == "llama", by_quant
    assert by_quant.get("PTQ1_0") == "llama", by_quant
    assert by_quant.get("Q2_0") == "llama-upstream", by_quant
    assert row["engine_hint"] == "llama", row


def test_ui_marks_metadata_engine_hint():
    """UI помечает «по метаданным»: точный движок есть только у Strata-паков."""
    detail = _fixture("hf_ternary_bonsai_detail.json")
    saved = catalog._get_json
    catalog._get_json = lambda url, timeout=20: (detail, {})
    try:
        row = catalog.detail(BONSAI)
    finally:
        catalog._get_json = saved
    assert row["engine_basis"] == "metadata", row
    assert row["groups"] and all(g["engine_basis"] == "metadata" for g in row["groups"]), row["groups"]
    js = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    assert "engineMetaMark" in js and "по метаданным" in js, "нет пометки «по метаданным»"
    assert "engine_basis" in js, "пометка не привязана к основанию движка"
    i18n = (ROOT / "monitor" / "web" / "i18n.js").read_text(encoding="utf-8")
    assert '"по метаданным":' in i18n, "нет перевода пометки"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINE PROPOSAL TESTS OK")
