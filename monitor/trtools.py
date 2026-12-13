"""trtools.py - проверка, что transcript корректно разбирает tools и tool_calls."""
import json
import urllib.request

UI = "http://127.0.0.1:8080"


def post(path, obj):
    req = urllib.request.Request(UI + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=300).read()


def get(path):
    return json.loads(urllib.request.urlopen(UI + path, timeout=60).read())


body = {"messages": [{"role": "user", "content": "Погода в Москве? Используй инструмент weather."}],
        "max_tokens": 120,
        "tools": [{"type": "function", "function": {
            "name": "weather", "description": "Погода в городе",
            "parameters": {"type": "object", "properties": {
                "city": {"type": "string", "description": "город"},
                "days": {"type": "integer", "description": "сколько дней"}},
                "required": ["city"]}}}],
        "tool_choice": "auto"}

for stream in (False, True):
    b = dict(body)
    b["stream"] = stream
    post("/v1/chat/completions", b)

m = get("/api/monitor")
print("записей:", len(m["requests"]))
for r in m["requests"]:
    d = get("/api/monitor?id=" + r["id"])
    print("---", d["id"], "stream", d["stream"], "| state", d["state"], "| http", d["http_status"],
          "| first tok", None if d["first_token_s"] is None else round(d["first_token_s"], 2),
          "| wall", round(d["wallclock_s"], 2))
    print("    model:", d["model"], "| format:", d["response_format"])
    print("    tools:", json.dumps(d["tools"], ensure_ascii=False))
    print("    tool_calls:", json.dumps(d["tool_calls"], ensure_ascii=False)[:300])
    print("    reasoning:", (d["reasoning"] or "")[:110].replace("\n", " "))
    print("    output:", (d["output"] or "")[:110].replace("\n", " "))
    print("    usage:", d["usage"])
    print("    response записан:", bool(d["response"]), "| truncated:", d.get("response_truncated"))
