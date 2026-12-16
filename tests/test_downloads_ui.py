# tests/test_downloads_ui.py
"""Карточка «Загрузки» на /models: жизненный цикл строк (регрессия со скриншота).

Было: pollDownloads() рендерил ВСЕ последние задачи из /api/catalog/downloads,
включая done и cancelled, с полупустым прогресс-баром. Отменённая загрузка
оставалась в карточке навсегда («отменено», бар на 55%) - читается как «модель
всё ещё качается». Сервер и трей не меняются: очередь живёт своей жизнью.

Стало: в карточке только активные задачи (queued/running, с «Отменить») и
ошибки (status "error", с «Скрыть»). done/cancelled не рендерятся совсем:
готовую модель показывает локальный список (loadLocal), отменённая исчезает.

Тест статический, как test_cuda_ui.py/test_dash_layout.py: JS в репозитории
нет DOM-харнесса, поэтому проверяем исходник models.js структурно.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "monitor" / "web"


def _js() -> str:
    return (WEB / "models.js").read_text(encoding="utf-8")


def _fn(js: str, name: str) -> str:
    """Тело функции верхнего уровня: от сигнатуры до закрывающей скобки в колонке 0."""
    m = re.search(r"^(?:async\s+)?function %s\([^)]*\)\s*\{\n(.*?)\n\}" % re.escape(name), js,
                  re.M | re.S)
    assert m, "нет функции %s в models.js" % name
    return m.group(1)


def test_download_card_filters_finished_jobs():
    body = _fn(_js(), "renderDownloads")
    # done и cancelled в карточку не попадают вообще
    assert '"done"' not in body, "готовые задачи не должны рендериться в карточке загрузок"
    assert '"cancelled"' not in body, "отменённые задачи не должны рендериться в карточке загрузок"
    # активные задачи - как раньше: прогресс и кнопка отмены
    assert "isActiveJob(j)" in body, "активные задачи рендерятся по isActiveJob"
    assert 'data-cancel="' in body, "у активной задачи должна быть кнопка «Отменить»"
    # ошибки остаются до подтверждения и скрываются кнопкой
    assert '"error"' in body and "dismissedJobs.has(j.id)" in body, \
        "ошибки показываются, пока их не скрыли"
    assert 'data-dismiss="' in body and ">Скрыть<" in body, "у ошибки должна быть кнопка «Скрыть»"
    # пустая карточка прячется целиком
    assert '$("#dl-card").hidden = !jobs.length' in body, "карточка скрывается без строк"


def test_poll_downloads_reuses_renderer_and_keeps_timer():
    poll = _fn(_js(), "pollDownloads")
    assert "renderDownloads()" in poll, "опрос должен рендерить через renderDownloads()"
    assert "dlJobs = jobs" in poll, "рендер работает по текущему dlJobs"
    assert 'if (active) { dlTimer = setTimeout(pollDownloads, 1000); return; }' in poll, poll
    assert 'jobs.some(j => j.status === "done")' in poll and "loadLocal()" in poll, \
        "завершённая загрузка по-прежнему обновляет локальный список"


def test_dismiss_button_clears_error_row():
    js = _js()
    assert "const dismissedJobs = new Set();" in js, "нужен модульный Set скрытых задач"
    m = re.search(r'\$\("#dl-list"\)\.addEventListener\("click",\s*async e => \{(.*?)\n\}\);',
                  js, re.S)
    assert m, "нет обработчика клика по списку загрузок"
    handler = m.group(1)
    assert 'e.target.closest("[data-dismiss]")' in handler, "клик по «Скрыть» должен ловиться"
    assert "dismissedJobs.add(dis.dataset.dismiss)" in handler, "id ошибки запоминается"
    assert "renderDownloads()" in handler, "после скрытия карточка перерисовывается"
    assert 'closest("[data-cancel]")' in handler, "отмена загрузки должна остаться"


def test_server_job_history_not_touched():
    # Сервер отдаёт историю как раньше: в slate.py список задач не фильтруется.
    slate_py = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    assert '"/api/catalog/downloads":' in slate_py
    assert 'return self._json({"jobs": APP["downloads"].list()})' in slate_py, \
        "серверный список задач не меняем - фильтрация только в UI"


def test_i18n_has_hide_label():
    i18n = (WEB / "i18n.js").read_text(encoding="utf-8")
    assert '"Скрыть": "Hide"' in i18n, "кнопка «Скрыть» должна переводиться"


def test_models_page_has_no_hf_catalog_tab_markup():
    """Страница Models - только локальный список и мониторинг загрузок мастера:
    вкладки и раздела Hugging Face в разметке нет, скачивание - в мастере «Установка»."""
    html = (WEB / "models.html").read_text(encoding="utf-8")
    for token in ('tabs-seg', 'data-tab="remote"', 'pane-remote', 'id="q"',
                  'id="sort"', 'id="pipeline"', 'id="gguf-only"',
                  'id="remote-status"', 'id="remote-list"', 'id="more"'):
        assert token not in html, "HF-вкладка не должна оставаться в models.html: " + token
    for token in ('id="pane-local"', 'id="local-q"', 'id="local-list"',
                  'id="dl-card"', 'id="dl-list"'):
        assert token in html, "локальный список/мониторинг загрузок должен остаться: " + token


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("DOWNLOADS UI TESTS OK")
