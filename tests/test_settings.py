import sys
sys.path.insert(0, r"C:\llama\monitor")
import slate_settings as s

print("groups", [(g["id"], len(g["params"])) for g in s.GROUPS])
print("total params", len(s.PARAMS))
# duplicate flags / ids check
seen = {}
for g in s.GROUPS:
    for p in g["params"]:
        assert p["id"] not in seen, p["id"]
        seen[p["id"]] = p["flag"]
        for a in [p["flag"]] + (p.get("aliases") or []) + ([p["neg"]] if p.get("neg") else []):
            assert a not in s.ALIASES or s.ALIASES[a] == p["id"], (a, p["id"], s.ALIASES.get(a))

bat = open(r"C:\llama\start-engine.bat", encoding="utf-8").read()
vals, unk = s.parse_bat(bat)
print("bat parsed:", vals)
print("bat unknown:", unk)
cur = s.current_from_process()
print("proc pid:", cur["pid"] if cur else None)
if cur:
    print("proc vals:", cur["values"])
    print("symdiff bat/proc:", sorted(set(vals) ^ set(cur["values"])))
    for k in sorted(set(vals) & set(cur["values"])):
        if vals[k] != cur["values"][k]:
            print("  DIFF", k, vals[k], "!=", cur["values"][k])

# roundtrip: command from bat values parses back to superset
cmd = s.command_text(vals)
print("command:", cmd[:300], "...")
toks_text = cmd[len(s.EXE_DEFAULT):].strip()
vals2, unk2 = s.parse_argv(s.tokenize(toks_text))
print("roundtrip unknown:", unk2)
for k, v in vals.items():
    if vals2.get(k) != v:
        print("  RT DIFF", k, repr(v), "->", repr(vals2.get(k)))

errs, warns = s.validate(vals)
print("validate bat errs:", errs)
print("validate bat warns:", warns)
errs2, warns2 = s.validate({"model": "x.gguf", "hf_repo": "a/b", "port": "9999", "temp": "9", "zzz": "1"})
print("validate bad errs:", errs2)
print("validate bad warns:", warns2)

res = s.apply_bat(r"C:\llama\start-engine.bat", vals, confirm=False)
print("--- diff preview (first 40 lines) ---")
print("\n".join(res["diff"].splitlines()[:40]))
print("changed:", res["changed"])
# preset merge smoke
merged = dict(vals)
for pid, v in s.PRESETS[0]["values"].items():
    merged[pid] = v
e3, w3 = s.validate(merged)
print("balanced preset errs:", e3, "warns:", w3)
print("OK")
