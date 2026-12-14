# tests/test_dash_layout.py
"""Раскладка строки выбора модели на главной Slate (Task 16).

Регрессия со скриншота: `.dash-model` был position:absolute (якорь `.dash-loadcol`,
top: calc(100% + 6px)), а место под него резервировал padding-bottom:44px у
`.dash-actions`. Когда «Выгрузить модель» переносилась на вторую строку
(ширины ~900-1400 px или длинные подписи кнопок), абсолютная строка селектора
накрывала кнопку выгрузки: на экране селект перекрывал «Выгрузить модель».

Теперь `.dash-model` - обычный поток, всегда своей строкой под кнопками на всех
ширинах. Проверяем: CSS (static + flex-basis 100%, без absolute-якоря и без
резерва padding-bottom) и HTML (`.dash-model` - прямой потомок `#dash-actions`
после слота выгрузки, а не внутри `.dash-loadcol`).
"""
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "monitor" / "web"


def _css() -> str:
    return (WEB / "slate-dash.css").read_text(encoding="utf-8")


def _html() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


def _norm(s: str) -> str:
    return " ".join(s.split())


def _rules(css: str):
    """Пары (кортеж селекторов, нормализованное тело) для всех правил, включая @media."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        sels = tuple(s.strip() for s in m.group(1).split(","))
        out.append((sels, _norm(m.group(2))))
    return out


class _DashHTML(HTMLParser):
    """Собирает родителя/предков .dash-model и прямых детей #dash-actions."""

    VOID = {"meta", "link", "br", "img", "input", "hr", "source", "area",
            "base", "col", "embed", "param", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.ids = set()
        self.dash_model_parents = []
        self.dash_model_ancestors = []
        self.actions_children = []
        self.loadcol_children = []

    def _node(self, tag, attrs):
        a = dict(attrs)
        return {"tag": tag, "id": a.get("id") or "", "class": a.get("class") or ""}

    def _open(self, node, push):
        classes = node["class"].split()
        parent = self.stack[-1] if self.stack else None
        if "dash-model" in classes:
            self.dash_model_parents.append(dict(parent) if parent else None)
            self.dash_model_ancestors.append([dict(n) for n in self.stack])
        if parent and parent["id"] == "dash-actions":
            self.actions_children.append(dict(node))
        if parent and "dash-loadcol" in parent["class"].split():
            self.loadcol_children.append(dict(node))
        if node["id"]:
            self.ids.add(node["id"])
        if push:
            self.stack.append(node)

    def handle_starttag(self, tag, attrs):
        self._open(self._node(tag, attrs), tag not in self.VOID)

    def handle_startendtag(self, tag, attrs):
        self._open(self._node(tag, attrs), False)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                return


def _parse():
    p = _DashHTML()
    p.feed(_html())
    p.close()
    return p


def test_dash_model_static_rule():
    rules = _rules(_css())
    base = [body for sels, body in rules if sels == (".dash-model",)]
    assert base, "нет базового правила .dash-model"
    body = base[0]
    assert "position: static" in body, f".dash-model не в обычном потоке: {body}"
    assert "flex: 1 1 100%" in body, f".dash-model не занимает свою строку: {body}"
    assert "display: flex" in body and "flex-wrap: wrap" in body, body
    assert "min-width: 0" in body, body
    # абсолютный якорь не должен остаться ни в одном правиле для .dash-model
    for sels, body in rules:
        if any("dash-model" in s for s in sels):
            assert "position: absolute" not in body, f"absolute остался: {sels} -> {body}"


def test_no_absolute_anchor_or_padding_reserve():
    css = _norm(re.sub(r"/\*.*?\*/", "", _css(), flags=re.S))
    assert "top: calc(100% + 6px)" not in css, "остался top-якорь под .dash-loadcol"
    assert "right: calc(100% + 6px)" not in css, "осталось absolute-позиционирование примечания"
    for sels, body in _rules(_css()):
        if sels == (".dash-actions",):
            assert "padding-bottom" not in body, f"резерв места под absolute остался: {body}"
        if sels == (".dash-loadcol",):
            assert "position: relative" not in body, f"якорь .dash-loadcol больше не нужен: {body}"


def test_note_static_after_select():
    rules = _rules(_css())
    note = [body for sels, body in rules
            if any("#dash-model-note" in s for s in sels)
            and any("dash-model" in s for s in sels)]
    assert note, "нет правила .dash-model #dash-model-note"
    body = note[0]
    assert "text-align: left" in body, body
    assert "flex: 1 1 240px" in body, body
    assert "min-width: 0" in body and "max-width: none" in body, body
    assert "-webkit-line-clamp: 2" in body, body
    assert "transform:" not in body and "order:" not in body, body


def test_dash_model_direct_child_of_actions():
    p = _parse()
    assert p.dash_model_parents, "в index.html нет .dash-model"
    assert len(p.dash_model_parents) == 1, "несколько .dash-model"
    parent = p.dash_model_parents[0]
    assert parent and parent["tag"] == "div" and parent["id"] == "dash-actions", \
        f".dash-model должен быть прямым ребёнком #dash-actions: {parent}"
    # .dash-model больше не живёт внутри .dash-loadcol
    for anc in p.dash_model_ancestors[0]:
        assert "dash-model" not in anc["class"].split()
        assert "dash-loadcol" not in anc["class"].split(), \
            ".dash-model остался внутри .dash-loadcol"
    model_in_loadcol = [c for c in p.loadcol_children if "dash-model" in c["class"].split()]
    assert not model_in_loadcol, f".dash-model остался внутри .dash-loadcol: {model_in_loadcol}"


def test_actions_children_order():
    p = _parse()
    classes = [c["class"] for c in p.actions_children]
    ids = [c["id"] for c in p.actions_children]
    model_i = next(i for i, c in enumerate(classes) if "dash-model" in c.split())
    unload_i = ids.index("dash-unload-slot")
    assert model_i > unload_i, \
        f".dash-model должен идти после слота выгрузки: {ids}"
    assert "dash-warm-slot" in p.ids and "dash-unload-slot" in ids, ids
    for need in ("dash-model-sel", "dash-model-note"):
        assert need in p.ids, f"нет #{need}"


def test_no_long_already_loaded_note():
    """Строка «Модель уже загружена (C:\\...gguf)» справа от селектора убрана."""
    js = (WEB / "slate-dash.js").read_text(encoding="utf-8")
    for bad in ("Модель уже загружена", "Выбранная модель загружена",
                "Загружено: ${loaded}", "loaded = j.id"):
        assert bad not in js, f"в slate-dash.js осталась строка с моделью: {bad}"
    # успешная загрузка очищает примечание, ошибки/предложения движка остаются
    assert 'if (noteEl) noteEl.textContent = "";' in js, "успешная загрузка должна очищать строку модели"
    assert 'noteEl.innerHTML = offerHtml(offer, msg);' in js, "предложение движка должно остаться"
    i18n = (WEB / "i18n.js").read_text(encoding="utf-8")
    assert '"Модель уже загружена."' not in i18n, "мёртвый i18n-ключ остался"
    # элемент примечания нужен для ошибок и предложений движка
    assert 'id="dash-model-note"' in _html()


if __name__ == "__main__":
    test_dash_model_static_rule()
    test_no_absolute_anchor_or_padding_reserve()
    test_note_static_after_select()
    test_dash_model_direct_child_of_actions()
    test_actions_children_order()
    test_no_long_already_loaded_note()
    print("dash layout ok")