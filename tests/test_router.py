# -*- coding: utf-8 -*-
"""Router: preset + router-bat + unload->load последовательность (фейки)."""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "monitor"))
import slate, slate_settings as ss

tmp = tempfile.mkdtemp(prefix="slate-router-")
models = os.path.join(tmp, "models")
os.makedirs(os.path.join(models, "sub"))
def mk(p):
    with open(p, "wb") as f:
        f.write(b"GGUF" + b"\x00" * 1000)
a_path = os.path.join(models, "sub", "ModelA-Q4_K_M.gguf")
b_path = os.path.join(models, "ModelB-Q8_0.gguf")
mk(a_path); mk(b_path)
mk(os.path.join(models, "ModelA-DFlash2-draft.gguf"))
mk(os.path.join(models, "ModelA-vocab.gguf"))
bat = os.path.join(tmp, "start-engine.bat")
with open(bat, "w") as f:
    f.write('@echo off\r\n"C:\\llama\\bin\\llama-server.exe" --model "%s" --alias modela --threads 8\r\n' % a_path)
meta = os.path.join(tmp, "model-settings.json")
ss.put_model_profile(meta, a_path, {"ngl": "40", "ctx_size": "16384", "threads": "8"})
slate.APP["conf"] = {"start_bat": bat, "models_dir": models, "model_settings_file": meta,
    "models_preset_file": os.path.join(tmp, "models-preset.ini"),
    "router_bat": os.path.join(tmp, "router-engine.bat"),
    "upstream_host": "127.0.0.1", "upstream_port": 18082,
    "engine_exe": r"C:\llama\bin\llama-server.exe",
    "settings_file": os.path.join(tmp, "slate.settings.json")}
preset_path, mapping = slate.build_router_preset()
assert len(mapping) == 2, mapping
a_id = mapping[os.path.normpath(a_path).lower()]
b_id = mapping[os.path.normpath(b_path).lower()]
assert a_id == "modela", mapping
text = open(preset_path, encoding="utf-8").read()
assert "[modela]" in text and "n-gpu-layers = 40" in text, text
assert "DFlash2" not in text and "vocab" not in text, text
# чужой alias (не относится к модели из bat) НЕ становится id пресета
with open(bat, encoding="utf-8") as fh:
    _bt = fh.read().replace("modela", "zzz999")
with open(bat, "w", encoding="utf-8") as fh:
    fh.write(_bt)
_preset2, _map2 = slate.build_router_preset()
assert _map2[os.path.normpath(a_path).lower()] != "zzz999", _map2
assert "[zzz999]" not in open(_preset2, encoding="utf-8").read()
with open(bat, "w", encoding="utf-8") as fh:
    fh.write(_bt.replace("zzz999", "modela"))
plan = slate.start_router_engine(dry_run=True)
assert plan["bat"] and not plan.get("error"), plan
rbat = open(plan["bat"], encoding="utf-8", errors="replace").read()
assert "--models-preset" in rbat and "--no-models-autoload" in rbat, rbat
assert "--model " not in rbat.replace("--models-", ""), rbat
calls = []
state = {"loaded": [a_id], "available": [a_id], "restarts": []}
def fake_list(timeout=3.0):
    txt = open(preset_path, encoding="utf-8").read()
    out = []
    for m in state["available"]:
        sec, cur = [], None
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                cur = s[1:-1].strip(); continue
            if cur == m and s:
                sec.append(s)
        out.append({"id": m, "preset": "\n".join(sec),
                    "status": {"value": "loaded" if m in state["loaded"] else "unloaded"}})
    return out
def fake_post(host, port, path, obj, timeout=120.0):
    calls.append((path, obj.get("model")))
    if path.endswith("/reload"):
        if b_id not in state["available"]:
            state["available"].append(b_id)
        return 200, {}
    if path.endswith("/unload") and obj["model"] in state["loaded"]:
        state["loaded"].remove(obj["model"])
    if path.endswith("/load"):
        state["loaded"].append(obj["model"])
    return 200, {}
orig = (slate.fetch, slate.is_router_engine, slate.router_models_list, slate.post_json, slate.stop_engine)
slate.fetch = lambda *a, **k: (200, b"{}")
slate.is_router_engine = lambda: True
slate.router_models_list = fake_list
slate.post_json = fake_post
slate.stop_engine = lambda **k: (state["restarts"].append(1), {"stopped": True})[1]
try:
    res = slate.load_router_model(b_path)
finally:
    slate.fetch, slate.is_router_engine, slate.router_models_list, slate.post_json, slate.stop_engine = orig
assert res["ok"] and res["mode"] == "router", res
assert calls[0][0].endswith("/reload"), calls
assert calls[1][0].endswith("/unload") and calls[2][0].endswith("/load"), calls
assert calls[2][1] == b_id and not state["restarts"], calls
print("router preset + load sequence OK")