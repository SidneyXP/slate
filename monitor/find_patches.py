"""ищем наши врезки в апстримных файлах: кириллица в коде = строчка, которую правили мы."""
import io
import os
import re

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
CYR = re.compile(u"[\u0410-\u044f\u0401\u0451]")

for name in sorted(os.listdir(WEB)):
    if not name.endswith((".js", ".css", ".html")):
        continue
    if name.startswith("slate"):
        continue
    path = os.path.join(WEB, name)
    try:
        lines = io.open(path, encoding="utf-8").read().splitlines()
    except Exception as exc:
        print("%-14s не читается: %s" % (name, exc))
        continue
    hits = [(i + 1, l.strip()) for i, l in enumerate(lines) if CYR.search(l)]
    print("%-14s %d строк с кириллицей" % (name, len(hits)))
    for n, l in hits[:12]:
        print("     %5d: %s" % (n, l[:130]))
