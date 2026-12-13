#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""smoke_pages.py - проверка разделов Slate: /models, /settings, главная.

Запуск: python smoke_pages.py [base_url]   (по умолчанию http://127.0.0.1:8090)
Проверяет страницы, API настроек (preview/apply без записи/dry-run рестарта)
и каталог. Ничего боевого не меняет: apply идёт confirm=false,
restart - dry_run, удаление - только проверка отказов.
"""
import hashlib
import json
import sys
import urllib.request
import urllib.error

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8090").rstrip("/")
fails = []


def req(path, method="GET", body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "json" in ctype else raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode("utf-8", "replace")


def check(name, cond, extra=""):
    print(("OK  " if cond else "FAIL"), name, extra if not cond else "")
    if not cond:
        fails.append(name)


bat_path = r"C:\llama\start-engine.bat"
def bat_hash():
    try:
        return hashlib.sha256(open(bat_path, "rb").read()).hexdigest()
    except OSError:
        return None

h0 = bat_hash()

for path, marker in [("/api", "API-ключ"), ("/models", "Модели"),
                     ("/settings", "Настройки движка"), ("/setup", "Мастер настройки"), ("/", "Slate"),
                     ("/web/i18n.js", "SlateI18n")]:
    code, body = req(path)
    check("страница %s" % path, code == 200 and marker in body, "code=%s" % code)

code, body = req("/llama-logs")
check("страница /llama-logs убрана", code == 404, "code=%s" % code)

code, d = req("/api/settings")
check("api/settings схема", code == 200 and len(d["schema"]["groups"]) >= 9
      and sum(len(g["params"]) for g in d["schema"]["groups"]) >= 125, "code=%s np=%s" % (code, sum(len(g["params"]) for g in d["schema"]["groups"])))
check("api/settings bat распарсен", bool(d["bat"]["values"].get("model")), str(d["bat"]["values"])[:120])
check("api/settings running процесс", bool(d.get("running") and d["running"].get("pid")))
bat_vals = d["bat"]["values"]

code, prev = req("/api/settings/preview", "POST", {"values": bat_vals})
check("preview без ошибок", code == 200 and not prev["errors"] and "--n-gpu-layers" in prev["command"], str(prev.get("errors")))
code, prevbad = req("/api/settings/preview", "POST", {"values": {"temp": "9", "bogus": "1"}})
check("preview ловит ошибки", any("temp" in e or "--temp" in e for e in prevbad["errors"])
      and any("bogus" in e for e in prevbad["errors"]), str(prevbad.get("errors")))

code, applied = req("/api/settings/apply", "POST", {"values": bat_vals, "confirm": False})
check("apply без confirm не пишет", code == 200 and bat_hash() == h0 and not applied.get("backup"))
code, plan = req("/api/settings/restart", "POST", {"dry_run": True})
check("restart dry-run", code == 200 and plan.get("dry_run") and plan.get("bat"), str(plan)[:120])
code, denied = req("/api/settings/restart", "POST", {})
check("restart без confirm отказывает", code == 400, "code=%s" % code)

code, loc = req("/api/catalog/local")
check("catalog local", code == 200 and len(loc["models"]) >= 1
      and any(m["active"] for m in loc["models"])
      and loc["machine"]["vram_bytes"] > 0, "code=%s" % code)
code, srch = req("/api/catalog/search?q=nemotron&pipeline=text-generation&limit=2")
check("catalog search HF", code == 200 and len(srch["items"]) >= 1 and bool(srch["next_cursor"]),
      "code=%s %s" % (code, str(srch)[:160]))
if code == 200 and srch["items"]:
    repo = srch["items"][0]["id"]
    code2, det = req("/api/catalog/model?repo=" + repo)
    check("catalog model детали", code2 == 200 and bool(det.get("groups"))
          and det["groups"][0].get("fit"), "code=%s" % code2)
code, bad = req("/api/catalog/download", "POST", {"repo": "../evil", "files": ["x.gguf"]})
check("download плохой repo отказывает", code == 400, "code=%s" % code)
code, bad2 = req("/api/catalog/delete-local", "POST", {"paths": [r"C:\llama\start-engine.bat"], "confirm": True})
check("delete-local вне models_dir отказывает", code == 400 and bat_hash() == h0, "code=%s" % code)

code, prof = req("/api/setup/profile")
check("setup profile", code == 200 and prof["profile"]["ram_bytes"] > 0
      and "mode_factors" in prof, "code=%s" % code)
recs = {}
for m in ("balanced", "speed", "quality"):
    code, r = req("/api/setup/recommend", "POST", {"mode": m, "model": {"kind": "current"}})
    recs[m] = r
    check("recommend %s" % m, code == 200 and not r["errors"] and r["values"].get("ctx_size")
          and "--ctx-size" in r["command"], "code=%s errs=%s" % (code, r.get("errors")))
check("recommend режимы различаются", recs["speed"]["values"]["ctx_size"] != recs["quality"]["values"].get("ctx_size", "")
      or recs["speed"]["values"].get("fit_target") != recs["quality"]["values"].get("fit_target"))
code, badrec = req("/api/setup/recommend", "POST", {"mode": "balanced", "model": {"kind": "remote", "repo": "../evil", "series": ""}})
check("recommend плохой repo отказывает", code == 400, "code=%s" % code)
code, badgpu = req("/api/settings/preview", "POST", {"values": {"main_gpu": "9"}})
check("preview ловит main-gpu вне машин", any("main-gpu" in e for e in badgpu.get("errors") or []), str(badgpu.get("errors")))

# кнопки главной: без confirm не останавливают, неизвестное действие отвергается
code, noc = req("/api/engine/control", "POST", {"action": "stop"})
check("engine/control без confirm отказывает", code == 400, "code=%s" % code)
code, badact = req("/api/engine/control", "POST", {"action": "nope"})
check("engine/control плохое действие отказывает", code == 400, "code=%s" % code)
code, dry = req("/api/engine/control", "POST", {"action": "stop", "confirm": True, "dry_run": True})
check("engine/control dry-run не трогает движок", code == 200 and dry.get("stopped") is False,
      "code=%s" % code)

check("bat не тронут", bat_hash() == h0)
print("\n%s" % ("ВСЁ ОК" if not fails else "ПРОВАЛЕНО: %s" % ", ".join(fails)))
sys.exit(1 if fails else 0)
