"""authcheck.py - проверка, что ключ доступа действительно работает.

Ничего не печатает из ключа: только коды ответов.
"""
import json
import urllib.request
import urllib.error

KEY = open(r"C:\llama\api.key", encoding="utf-8").read().strip()


def call(url, method="GET", body=None, headers=None, timeout=60):
    h = dict(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, raw[:120]
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:120]
    except Exception as e:
        return "%s: %s" % (e.__class__.__name__, e), b""


CHAT = {"messages": [{"role": "user", "content": "Reply with one word: ok"}], "max_tokens": 8}
checks = [
    ("напрямую 8082, без ключа  (ждём 401)", lambda: call("http://127.0.0.1:8082/v1/models")),
    ("напрямую 8082, с ключом    (ждём 200)", lambda: call("http://127.0.0.1:8082/v1/models", headers={"Authorization": "Bearer " + KEY})),
    ("напрямую 8082, неверный ключ (ждём 401)", lambda: call("http://127.0.0.1:8082/v1/models", headers={"Authorization": "Bearer nope"})),
    ("через Slate 8080, без ключа (ждём 200 - Slate подставит)", lambda: call("http://127.0.0.1:8080/v1/models")),
    ("через Slate 8080, неверный ключ (ждём 401 - не перетираем)", lambda: call("http://127.0.0.1:8080/v1/models", headers={"Authorization": "Bearer nope"})),
    ("через Slate 8080, чат без ключа (ждём 200)", lambda: call("http://127.0.0.1:8080/v1/chat/completions", "POST", CHAT)),
    ("Slate /api/state (его fetch с ключом, ждём 200)", lambda: call("http://127.0.0.1:8080/api/state")),
    ("Slate POST, чужой Origin (ждём 403)", lambda: call("http://127.0.0.1:8080/v1/chat/completions", "POST", CHAT,
                                                        {"Origin": "https://evil.example"})),
    ("Slate POST, свой Origin (ждём 200)", lambda: call("http://127.0.0.1:8080/v1/chat/completions", "POST", CHAT,
                                                       {"Origin": "http://127.0.0.1:8080"})),
]
for name, fn in checks:
    code, preview = fn()
    print("%-58s -> %s" % (name, code))
