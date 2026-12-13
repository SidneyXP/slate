"""smoke.py - быстрая проверка Slate: запрос через прокси + снимок состояния во время генерации."""
import json
import threading
import time
import urllib.request

UI = "http://127.0.0.1:8080"


def get(path):
    with urllib.request.urlopen(UI + path, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def post(path, obj, stream=True):
    body = json.dumps(obj).encode()
    req = urllib.request.Request(UI + path, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        if not stream:
            return json.loads(r.read().decode())
        out, stamps = [], []
        for line in r:
            line = line.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                out.append(line[5:].strip())
                stamps.append(time.time())
        if out:
            span = stamps[-1] - stamps[0]
            print("   SSE: чанков %d, первый->последний %.1f с, разброс по времени: %s"
                  % (len(out), span, [round(s - stamps[0], 1) for s in stamps[1:6]]))
        return out


PROMPT = ("Придумай короткий рассказ про вулканический щит: 300 слов, без списков, только проза. " * 3)

print("1) не-стрим")
r = post("/v1/chat/completions", {"messages": [{"role": "user", "content": PROMPT[:400]}], "max_tokens": 80}, stream=False)
print("   tokens", r.get("usage"), "timings", (r.get("timings") or {}).get("predicted_per_second"))

print("2) стрим + параллельный снимок")
stop = threading.Event()
shots = []


def watcher():
    while not stop.is_set():
        s = get("/api/state")
        shots.append((s["live"]["state"], s["live"]["tok_s"], s["live"]["prefill_tok_s_mean"],
                      len([x for x in s["history"]["tok_s"] if x]), s["live"]["slots"]["active"]))
        time.sleep(0.4)


threading.Thread(target=watcher, daemon=True).start()
chunks = post("/v1/chat/completions", {"messages": [{"role": "user", "content": PROMPT}], "max_tokens": 250})
stop.set()
print("   чанков SSE:", len(chunks), "| хвост:", chunks[-1][:160] if chunks else None)
for row in shots[:6] + shots[-3:]:
    print("   live:", row)

s = get("/api/state")
print("3) snapshot")
print("   requests:", json.dumps(s["requests"], ensure_ascii=False)[:600])
print("   best:", json.dumps(s["best"]))
print("   totals:", s["totals"])
print("   engine:", {k: (round(v / 1024 ** 3, 2) if isinstance(v, float) and v > 1e6 else v)
                     for k, v in s["engine"].items()})
print("   ram_parts:", s["hardware"].get("ram_parts"), "disk", s["hardware"].get("disk_read_mb"))
print("   vram_parts:", s["hardware"]["gpus"][0].get("vram_parts"))
print("   slot0:", json.dumps(s["slots"][0], ensure_ascii=False)[:300])
print("   history dec tail:", s["history"]["tok_s"][-12:])
print("   logs:", len(get("/api/logs")["lines"]), "строк")

print("4) SSE /api/state/stream")
req = urllib.request.Request(UI + "/api/state/stream")
with urllib.request.urlopen(req, timeout=30) as r:
    n = 0
    first = None
    for line in r:
        s = line.decode("utf-8", "replace").strip()
        if s.startswith("data:"):
            d = json.loads(s[5:])
            if first is None:
                first = d
                print("   snapshot1:", d["live"]["state"], "dec", d["live"]["tok_s"], "requests", len(d["requests"]))
            n += 1
            if n >= 2:
                break
print("5) /api/monitor")
m = get("/api/monitor")
print("   записей:", len(m["requests"]), "| ёмкость", m["capacity"], "| в работе", m["in_flight"])
if m["requests"]:
    rid = m["requests"][-1]["id"]
    d = get("/api/monitor?id=" + rid)
    print("   ", d["id"], "| state", d["state"], "| http", d["http_status"], "| stream", d["stream"],
          "| model", d["model"])
    print("   ответ:", (d["output"] or "")[:90].replace("\n", " "))
    print("   thinking:", (d["reasoning"] or "")[:80].replace("\n", " "))
    print("   input:", (d["input"] or "")[:90].replace("\n", " "))
    print("   usage:", d["usage"], "| rate:", (d["timings"] or {}).get("predicted_per_second"))
    print("   tools:", [t["name"] for t in (d["tools"] or [])][:8], "| params у первого:",
          (d["tools"][0]["params"][:3] if d["tools"] else None))

