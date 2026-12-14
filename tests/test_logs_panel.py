# tests/test_logs_panel.py
"""Панель логов на главной Slate: поток страницы, своя прокрутка, без дублей.

Регрессия со скриншота: панель с вкладкой «Журналы» перекрывала страницу и
футер, а прокрутка страницы не доходила до конца. Теперь дашборд — обычный
поток (body height:auto/min-height:100vh, main не сжимается, .panel в потоке,
.tail не sticky), а #log скроллится внутри панели.

Отдельно проверяем хвост лога: недописанная строка не должна дублироваться
на следующем опросе файла (раньше offset откатывался на её начало и строка
читалась/добавлялась повторно).
"""
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "monitor" / "web"


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def _norm(s: str) -> str:
    return " ".join(s.split())


def _rules(css: str):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        sels = tuple(s.strip() for s in m.group(1).split(","))
        out.append((sels, _norm(m.group(2))))
    return out


def _body(rules, selector: str):
    for sels, body in rules:
        if selector in sels:
            return body
    return None


class _LogsHTML(HTMLParser):
    VOID = {"meta", "link", "br", "img", "input", "hr", "source", "area",
            "base", "col", "embed", "param", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.logs = []      # (ancestors, parent)
        self.logs_ids = []

    def _node(self, tag, attrs):
        a = dict(attrs)
        return {"tag": tag, "id": a.get("id") or "", "class": a.get("class") or ""}

    def _open(self, node, push):
        parent = self.stack[-1] if self.stack else None
        if node["id"] in ("log", "p-logs"):
            self.logs.append((node, [dict(n) for n in self.stack], dict(parent) if parent else None))
        if node["id"]:
            self.logs_ids.append(node["id"])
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


def test_logs_structure_single_container_in_panel():
    p = _LogsHTML()
    p.feed(_read("index.html"))
    p.close()
    log = [x for x in p.logs if x[0]["id"] == "log"]
    pane = [x for x in p.logs if x[0]["id"] == "p-logs"]
    assert len(log) == 1, f"ожидается один #log, найдено {len(log)}"
    assert len(pane) == 1, f"ожидается одна #p-logs, найдено {len(pane)}"
    assert log[0][2] and log[0][2]["id"] == "p-logs", f"#log должен лежать в #p-logs: {log[0][2]}"
    anc = [(n["tag"], n["class"]) for n in pane[0][1]]
    assert any("panel" in cls.split() for _, cls in anc), f"#p-logs не внутри .panel: {anc}"
    assert any("body" in cls.split() for _, cls in anc), f"#p-logs не внутри .body: {anc}"


def test_logs_panel_in_flow_and_page_scrolls():
    dashes = _rules(_read("slate-dash.css"))
    # стили дашборда подключаются после app.css/slate-ui.css, иначе @media перебьёт
    html = _read("index.html")
    order = [html.index("web/app.css"), html.index("web/slate-ui.css"), html.index("web/slate-dash.css")]
    assert order == sorted(order), "slate-dash.css должен идти после app.css и slate-ui.css"

    body = _body(dashes, "body")
    assert body and "height: auto" in body and "min-height: 100vh" in body, body
    main = _body(dashes, "main")
    assert main and "flex: 1 0 auto" in main, main
    panel = _body(dashes, ".panel")
    assert panel, "нет правила .panel в slate-dash.css"
    assert not re.search(r"position:\s*(fixed|absolute)", panel), f".panel не должен быть оверлеем: {panel}"
    assert "min-height: 320px" in panel and "overflow: hidden" in panel, panel
    tail = _body(dashes, ".tail")
    assert tail and "position: static" in tail, f"футер не должен быть sticky/overlay: {tail}"
    assert "sticky" not in tail and "fixed" not in tail, tail


def test_log_scrolls_inside_panel():
    css = _rules(_read("app.css"))
    pane = _body(css, ".pane.logs")
    assert pane, "нет правила .pane.logs"
    assert "display: flex" in pane and "flex-direction: column" in pane, pane
    assert "overflow: hidden" in pane and not re.search(r"position:\s*fixed", pane), pane
    log = _body(css, "#log")
    assert log, "нет правила #log"
    assert "overflow: auto" in log and "min-height: 0" in log and "flex: 1" in log, log


def test_logs_js_single_stream_and_bounded_rows():
    js = _read("app.js")
    assert js.count("const connectLogs = stream(") == 1, "источник логов должен подключаться один раз"
    m = re.search(r"function append\(lines\)\s*\{.*?\n\}", js, flags=re.S)
    assert m, "нет функции append в app.js"
    body = m.group(0)
    assert "logEl.append(" in body, "новые строки должны добавляться в конец"
    assert "childElementCount > MAXLOG" in body, "старые строки должны обрезаться по MAXLOG"
    assert "logEl.scrollTop = logEl.scrollHeight" in body, "хвост должен докручиваться вниз"
    assert "draw()" not in body, "append не должен делать полную перерисовку дашборда на каждой пачке логов"
    assert "refreshLogTab()" in body, "счётчик вкладки обновляется точечно"


def test_logs_tail_partial_line_not_duplicated():
    import sys
    sys.path.insert(0, str(ROOT / "monitor"))
    import slate

    with tempfile.TemporaryDirectory(prefix="slate-logs-tail-") as tmp:
        path = Path(tmp) / "server.log"
        path.write_bytes("slot one\nчастичная ".encode("utf-8"))
        logs = slate.Logs(str(path))
        logs.tail(first=True)
        got = [x["msg"] for x in logs.since(0)["lines"]]
        assert got == ["slot one"], got
        assert logs.partial == "частичная ".encode("utf-8"), logs.partial

        # без новых данных тот же хвост не читается и не дублируется
        logs.tail()
        assert [x["msg"] for x in logs.since(0)["lines"]] == ["slot one"]

        with path.open("ab") as fh:
            fh.write("строка\nslot two\n".encode("utf-8"))
        logs.tail()
        got = [x["msg"] for x in logs.since(0)["lines"]]
        assert got == ["slot one", "частичная строка", "slot two"], got
        logs.tail()
        assert len(logs.since(0)["lines"]) == 3, "повторный опрос не должен добавлять дубли"


if __name__ == "__main__":
    test_logs_structure_single_container_in_panel()
    test_logs_panel_in_flow_and_page_scrolls()
    test_log_scrolls_inside_panel()
    test_logs_js_single_stream_and_bounded_rows()
    test_logs_tail_partial_line_not_duplicated()
    print("logs panel ok")
