"""fix_mojibake.py - находит (и по флагу чинит) двойное кодирование UTF-8 -> cp1251.

Как появилось: апстримный разделитель «·» (U+00B7) в index.html лежал как «В·».
В UTF-8 это байты C2 B7. Прочитанные как cp1251, они дают «В» + «·» (в cp1251
диапазон A0..BF совпадает с Unicode); после записи обратно в UTF-8 могибейка
закрепляется.

Почему список пар, а не «чиним всё подряд»: правка «В·» -> «·» тождественна по
второму символу, а любые другие пары (например «Г»» -> «û») неотличимы от живого
русского текста с кавычками-ёлочками - мой же докстринг на первой версии скрипта
и попал под такую «починку». Поэтому здесь только доказанные пары, а всё остальное
скрипт лишь показывает как подозрение.

    python fix_mojibake.py            # только отчёт
    python fix_mojibake.py --apply    # починить доказанные пары
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
# доказанные пары: что было -> чем надо стать
KNOWN = {u"\u0412\u00b7": u"\u00b7",      # 'В·'  -> '·'
         u"\u0412\u00bb": u"\u00bb",      # 'В»'  -> '»'
         u"\u0412\u00ab": u"\u00ab"}      # 'В«'  -> '«'
SUSPECT = re.compile(u"[\u0412\u0413\u0420\u0441][\u00a0-\u00bf\u2013\u2014]")


def scan(text):
    hits = {}
    for pair, good in KNOWN.items():
        n = text.count(pair)
        if n:
            hits[pair] = (n, good)
    other = [m.group(0) for m in SUSPECT.finditer(text) if m.group(0) not in KNOWN]
    return hits, other


def main():
    apply = "--apply" in os.sys.argv
    done = 0
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for name in files:
            if not name.endswith((".html", ".css", ".js", ".md", ".py")) or name == os.path.basename(__file__):
                continue
            path = os.path.join(base, name)
            vital = name.endswith((".html", ".css", ".js"))
            # .py/.md только сканируем: там «В·» может стоять в тексте ПРО могибейку
            # (enc_check.py так и делает) - правим лишь витальные файлы
            try:
                text = io.open(path, encoding="utf-8").read()
            except Exception:
                continue
            hits, other = scan(text)
            if not hits and not other:
                continue
            rel = os.path.relpath(path, ROOT)
            if hits:
                print("%-30s %s" % (rel, ", ".join("%r x%d -> %r" % (p, n, g) for p, (n, g) in hits.items())))
                if apply and vital:
                    for p, (n, g) in hits.items():
                        text = text.replace(p, g)
                    io.open(path, "w", encoding="utf-8").write(text)
                    done += 1
            if other:
                uniq = sorted(set(other))
                print("%-30s подозрение (не трогаю, проверь сам): %s" % (rel, ", ".join(repr(u) for u in uniq[:8])))
    print("применено к файлам: %d%s" % (done, "" if apply else "  (это отчёт: --apply для правки)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
