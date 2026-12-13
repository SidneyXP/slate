import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_settings as s  # noqa: E402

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

# Боевой bat есть только на машине с установленным стеком; для остальных
# собираем эквивалентную синтетику, чтобы проверять парсер, а не чужой диск.
bat_path = ROOT / "start-engine.bat"
if not bat_path.is_file():
    tmpdir = Path(tempfile.mkdtemp(prefix="slate-settings-"))
    bat_path = tmpdir / "start-engine.bat"
    with open(bat_path, "w", encoding="utf-8", newline="") as fh:
        fh.write('@echo off\r\n'
                 'rem synthetic start-engine\r\n'
                 '"C:\\tools\\llama-server.exe" --model "C:\\data\\m.gguf" '
                 '--ctx-size 8192 --ngl 99 --host 127.0.0.1 --port 8082\r\n')
bat = open(bat_path, encoding="utf-8").read()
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

res = s.apply_bat(str(bat_path), vals, confirm=False)
print("--- diff preview (first 40 lines) ---")
print("\n".join(res["diff"].splitlines()[:40]))
print("changed:", res["changed"])
# preset merge smoke
merged = dict(vals)
for pid, v in s.PRESETS[0]["values"].items():
    merged[pid] = v
e3, w3 = s.validate(merged)
print("balanced preset errs:", e3, "warns:", w3)

# Task 3: build_argv/build_launch - единый источник запуска из сохранённых настроек.
base = Path(tempfile.mkdtemp(prefix="slate-settings-paths-"))
model = str(base / "models" / "m" / "model.gguf")
key = str(base / "api.key")
exe = str(base / "bin" / "llama-server.exe")
values = {
    "model": model,
    "ctx_size": "32768",
    "parallel": "1",
    "ngl": "99",
    "host": "127.0.0.1",
    "port": "8082",
    "api_key_file": key,
}
argv = s.build_argv(values, exe=exe)
assert argv[0].lower().endswith("llama-server.exe")
assert "--model" in argv and model in argv
assert "--ctx-size" in argv and "32768" in argv
assert "--port" in argv and "8082" in argv
assert "--api-key-file" in argv and key in argv
# порядок: exe первый, затем флаги/значения парами
mi = argv.index("--model")
assert argv[mi + 1] == model
# hf_repo перекрывает model (как и в command_text)
argv_hf = s.build_argv({"model": "x.gguf", "hf_repo": "org/repo:Q4_K_M"}, exe="llama-server")
assert "--hf-repo" in argv_hf
assert "x.gguf" not in argv_hf
# build_launch возвращает argv + command
launch = s.build_launch(values, exe=exe)
assert launch["argv"] == argv
assert launch["command"].startswith(exe)
assert "--ctx-size 32768" in launch["command"]
print("build_argv OK")
print("OK")