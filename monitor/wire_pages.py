"""wire_pages.py - подключение наших файлов к страницам интерфейса.

Апстрим (app.css, app.js, monitor.js) не правим совсем - всё наше подключается
отсюда, поэтому `git pull` апстрима не конфликтует:

  web/slate-ui.css      - оформление того, что добавили мы (кнопка темы, подписи
                          осей, строка «почему медленно»), и геометрия hero. Всегда.
  web/slate-palette.css - обе спокойные палитры (calm / steel), выбираются
                          атрибутом data-theme. Тоже подключается всегда: без
                          атрибута не действует ни одна, остаётся неон апстрима.
  web/slate.js          - переключатель тем + дорисовка hero.
  кнопка aA             - в шапке, перед блоком статуса.

Скрипт идемпотентен и мигрирует старые подключения (отдельные ссылки на slate.css
и slate-steel.css, включавшиеся через link.disabled) на одну - отключённый
stylesheet браузер не грузит, из-за чего тема приезжала на кадр позже.
"""
import io
import os
import re

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

APP_CSS = '<link rel="stylesheet" href="web/app.css">'
UI_CSS = '<link rel="stylesheet" href="web/slate-ui.css">'
PALETTE_CSS = '<link rel="stylesheet" href="web/slate-palette.css">'
JS = '<script defer src="web/slate.js"></script>'
STORAGE_JS = '<script defer src="web/slate-storage.js"></script>'
I18N_JS = '<script defer src="web/i18n.js"></script>'
BTN = '<button type="button" class="theme" id="theme" title="Палитра">aA</button>\n  '
OLD_LINK = re.compile(r'<link rel="stylesheet" href="web/slate(?:-steel)?\.css"[^>]*>\n?')


def patch(path, js_anchor):
    text = io.open(path, encoding="utf-8-sig").read()
    before = text

    # инлайн-<style> кнопки из самых первых версий бутстрапа - переехали в slate-ui.css
    text = re.sub(r"<style>\s*/\* кнопка темы.*?</style>\s*", "", text, flags=re.S)

    # 1. базовые наши файлы - сразу после app.css, порядок важен
    if "web/slate-ui.css" not in text:
        text = text.replace(APP_CSS, APP_CSS + "\n" + UI_CSS, 1)
    # 2. палитра: убираем старые отдельные ссылки, ставим одну
    text = OLD_LINK.sub("", text)
    if PALETTE_CSS not in text:
        text = text.replace(UI_CSS, UI_CSS + "\n" + PALETTE_CSS, 1)
    # 2б. хранилище ключей/вкладки - до скрипта страницы
    if "web/slate-storage.js" not in text:
        text = text.replace(js_anchor, STORAGE_JS + "\n" + js_anchor, 1)
    # 3. наш скрипт - после апстримового js, чтобы heatAt/draw уже существовали
    if "web/slate.js" not in text:
        text = text.replace(js_anchor, js_anchor + "\n" + JS, 1)
    # 3б. переводчик RU/EN - первым, чтобы MutationObserver стоял до рендеров
    if "web/i18n.js" not in text:
        text = text.replace(js_anchor, I18N_JS + "\n" + js_anchor, 1)
    # 4. кнопка темы в шапке
    if 'class="theme"' not in text:
        for anchor in ('<span class="sp">', '<a class="unload link" href="/">'):
            if anchor in text:
                text = text.replace(anchor, BTN + anchor, 1)
                break

    io.open(path, "w", encoding="utf-8").write(text)
    print("%-13s изменён=%-5s ui=%s palette=%s js=%s кнопка=%s старых ссылок=%d"
          % (os.path.basename(path), text != before, "web/slate-ui.css" in text,
             PALETTE_CSS in text, "web/slate.js" in text, 'class="theme"' in text,
             len(OLD_LINK.findall(text))))


def main():
    patch(os.path.join(WEB, "index.html"), '<script defer src="web/app.js"></script>')
    patch(os.path.join(WEB, "monitor.html"), '<script defer src="web/monitor.js"></script>')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
