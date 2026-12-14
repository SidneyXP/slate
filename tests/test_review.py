import sys, os, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_settings as s
import slate as S

# 1. ngl off-by-one: output layer must be offloaded too (синтетическая MoE-мета:
#    41 слой + output = 42; MoE-эксперты при этом могут жить в RAM/CPU-offload)
meta = {"size": 20 * 1024**3, "expert_bytes": 17 * 1024**3, "dense_bytes": 3 * 1024**3, "emb_bytes": 0,
        "n_layer": 41, "moe_layers": 40, "kv_per_token_q8": 180000, "ctx_max": 262144,
        "is_moe": True, "arch": "examplemoe", "name": "org/example-moe", "quant": "Q4_K_M",
        "has_mtp": True, "reasoning_template": True}
prof = {"vram_max": 8 * 1024**3, "ram_bytes": 32 * 1024**3, "logical_cpus": 16, "gpu_count": 1}
for mode in ("balanced", "speed", "quality"):
    r = s.recommend(meta, prof, mode)
    assert r["values"]["ngl"] == "42", (mode, r["values"]["ngl"])
print("1 OK: ngl = n_layer+1 = 42 во всех режимах (output-слой на GPU)")

# 2. redaction of inline secrets
toks = ["llama-server.exe", "--model", "m.gguf", "--api-key", "SUPERSECRET", "--hf-token=hf_ABC", "-a", "model1"]
safe = s.redact_tokens(toks)
assert "SUPERSECRET" not in " ".join(safe) and "hf_ABC" not in " ".join(safe), safe
vals, unk = s.parse_argv(safe[1:])
assert "SUPERSECRET" not in str(unk) and "hf_ABC" not in str(unk)
assert vals.get("model") == "m.gguf" and vals.get("alias") == "model1"
print("2 OK: секреты замаскированы, обычные флаги не тронуты:", safe)

# 3. ANSI bat + CRLF preserved on apply.
# ANSI-кодовая страница зависит от локали машины: cp1251 на русской, cp1252 на
# en-US CI-раннере. Комментарий берём представимый в mbcs этой системы, иначе
# тест проверял бы конкретную кодовую страницу, а не сохранность ANSI-байтов.
def _ansi_ok(value):
    try:
        value.encode("mbcs")
        return True
    except UnicodeEncodeError:
        return False


ANSI_COMMENT = next(p for p in ("русский комментарий", "Grüße für ANSI",
                                "ASCII comment") if _ansi_ok(p))
tmp = tempfile.mkdtemp(prefix="slate-review-")
bat = os.path.join(tmp, "start.bat")
orig = "@echo off\r\nrem " + ANSI_COMMENT + "\r\nC:\\tools\\llama-server.exe ^\r\n  -c 4096\r\n"
open(bat, "wb").write(orig.encode("mbcs"))
text, codec = s.read_bat_text(bat)
assert codec == "mbcs" and ANSI_COMMENT in text, (codec, text)
vals, _ = s.parse_bat(text)
vals["ctx_size"] = "8192"
res = s.apply_bat(bat, vals, confirm=True)
raw = open(bat, "rb").read()
assert b"\r\n" in raw, "CRLF потерян"
assert ANSI_COMMENT.encode("mbcs") in raw, "ANSI-комментарий испорчен"
assert b"--ctx-size 8192" in raw
print("3 OK: ANSI + CRLF сохранены при записи, значение применено")

# 4. remote quant matching (offline: catalog.detail подменён, сети нет)
def fake_detail(repo):
    return {
        "groups": [
            {"series": "ggml-org/gpt-oss-20b-GGUF-BF16.gguf", "quant": "BF16", "total_size": 40 * 1024**3},
            {"series": "ggml-org/gpt-oss-20b-GGUF-MXFP4.gguf", "quant": "MXFP4", "total_size": 12 * 1024**3},
        ],
        "tags": ["gguf", "moe"], "arch": "gpt-oss",
        "context_length": 131072, "gguf_total": 40 * 1024**3,
    }

orig_detail = S.catalog.detail
S.catalog.detail = fake_detail
try:
    m, d = S.model_meta_remote("ggml-org/gpt-oss-20b-GGUF", "", "MXFP4")
    assert m["quant"] == "MXFP4" and "mtp" not in m["series"].lower(), m
    m2, _ = S.model_meta_remote("ggml-org/gpt-oss-20b-GGUF", "", "")
    assert m2["series"]  # fallback max
finally:
    S.catalog.detail = orig_detail
print("4 OK: квант из --hf-repo выбирает свою серию, не самую большую:", m["series"])

# 5. disk guard
import slate_catalog as c
dl = c.Downloads(tmp)
try:
    dl.start("a/b", [{"name": "x.gguf", "size": 10**15}])
    print("5 FAIL: гигантская загрузка принята")
except ValueError as e:
    print("5 OK: защита диска:", e)

# 6. worker exit race: queue empty -> worker None under lock
dl2 = c.Downloads(tmp)
j = dl2.start("a/b", [{"name": "tiny.gguf", "size": 0}])
import time
for _ in range(30):
    if dl2.worker is None or not dl2.worker.is_alive():
        break
    time.sleep(0.3)
assert dl2.worker is None or not dl2.worker.is_alive(), "воркер не вышел после пустой очереди"
j2 = dl2.start("a/b", [{"name": "tiny2.gguf", "size": 0}])
for _ in range(30):
    st0 = {x["id"]: x["status"] for x in dl2.list()}
    if st0[j2["id"]] in ("done", "error"):
        break
    time.sleep(0.3)
st = {x["id"]: x["status"] for x in dl2.list()}
assert st[j2["id"]] in ("done", "error"), st
print("6 OK: задание после выхода воркера не зависает в queued:", st[j2["id"]])
print("REVIEW FIX TESTS OK")
