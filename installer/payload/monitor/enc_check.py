"""проверка кодировки апстримных страниц: не намешал ли PowerShell cp1251 в UTF-8.

Признак двойного кодирования: вместо «·» (U+00B7) в файле лежат «В·» - то есть
байты 0xC2 0xB7 были прочитаны как cp1251 и записаны заново в UTF-8.
"""
import collections
import io
import os
import re

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MOJI = re.compile(u"[\u00c0-\u00ff][\u0080-\u00bf\u0410-\u044f]")

for name in ("index.html", "monitor.html", "app.css", "app.js", "monitor.js", "logs.js"):
    path = os.path.join(WEB, name)
    raw = open(path, "rb").read()
    bom = raw[:3] == b"\xef\xbb\xbf"
    text = raw.decode("utf-8", "replace")
    weird = collections.Counter(ch for ch in text if ord(ch) > 127)
    print("%-13s BOM=%-5s не-ASCII: %s" % (name, bom,
          ", ".join("U+%04X %r x%d" % (ord(c), c, n) for c, n in weird.most_common(8))))
    hits = [m.group(0) for m in MOJI.finditer(text)]
    if hits:
        print("        подозрение на двойную кодировку: %r" % hits[:6])
