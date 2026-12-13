"""streamcheck.py - проверка гипотезы про usage в стриме.

Повод: пробирка на B и C сообщала «стрим без usage: сервер закрыл ответ раньше
времени» для параллельных запросов. Подозрение - не оборванный ответ, а отсутствие
`stream_options.include_usage` в теле: llama.cpp без него чанк с usage не шлёт,
timings при этом присылает. Скрипт сравнивает оба варианта на живом движке.

    python streamcheck.py            # порт 8082 (прод)
    python streamcheck.py 8092       # порт пробирки
"""
import json
import sys
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8082


def run(stream, opts):
    body = {"messages": [{"role": "user", "content": "Одно слово: ок"}], "max_tokens": 8,
            "stream": stream}
    if opts:
        body["stream_options"] = {"include_usage": True, "include_timings": True}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        if not stream:
            obj = json.loads(r.read())
            return {"keys": sorted(k for k in obj if k != "choices"),
                    "usage": bool(obj.get("usage")), "timings": bool(obj.get("timings"))}
        chunks, usage_in, tim_in, done = 0, [], [], False
        for line in r:
            s = line.decode("utf-8", "replace").strip()
            if not s.startswith("data:"):
                continue
            payload = s[5:].strip()
            if payload == "[DONE]":
                done = True
                continue
            if not payload:
                continue
            chunks += 1
            obj = json.loads(payload)
            if obj.get("usage"):
                usage_in.append(chunks)
            if obj.get("timings"):
                tim_in.append(chunks)
        return {"chunks": chunks, "done": done, "usage_in_chunk": usage_in,
                "timings_in_chunk": tim_in}


def main():
    print("порт %d" % PORT)
    for stream, opts in ((False, False), (True, False), (True, True)):
        tag = "не-стрим" if not stream else ("стрим+stream_options" if opts else "стрим без stream_options")
        try:
            print("  %-24s %s" % (tag, json.dumps(run(stream, opts), ensure_ascii=False)))
        except Exception as exc:
            print("  %-24s ошибка: %s: %s" % (tag, exc.__class__.__name__, exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
