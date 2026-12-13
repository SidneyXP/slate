"""recommend(): локальная GGUF-мета, если она есть, иначе синтетическая плотная."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_settings as s  # noqa: E402
import slate as S  # noqa: E402

local_model = (ROOT / "models" / "turintech__Nemotron-3.5-Bolt-E4B-Artemis-GGUF"
               / "Nemotron-3.5-Bolt-E4B-Artemis-Q8_K_XL.gguf")
if local_model.is_file():
    meta = S.model_meta_local(str(local_model))
    print("meta source: local GGUF")
else:
    # Публичный checkout без models/: recommend() проверяется на синтетике.
    g = 1024 ** 3
    meta = {"size": 6 * g, "expert_bytes": 0, "dense_bytes": 6 * g,
            "emb_bytes": 0, "n_layer": 40, "moe_layers": 0,
            "kv_per_token_q8": 180000, "ctx_max": 131072, "is_moe": False,
            "arch": "llama", "name": "synthetic/Llama-3.1-8B",
            "quant": "Q4_K_M", "has_mtp": False, "reasoning_template": False}
    print("meta source: synthetic (no local models)")
print("meta:", {k: meta[k] for k in ("size", "expert_bytes", "dense_bytes", "emb_bytes", "n_layer", "moe_layers", "is_moe", "arch", "has_mtp", "reasoning_template")})
print("kv/token q8_0:", meta["kv_per_token_q8"] / 1024, "KiB")

prof8 = {"vram_max": 8 * 1024**3, "ram_bytes": 32 * 1024**3, "logical_cpus": 16, "gpu_count": 1}
for mode in ("balanced", "speed", "quality"):
    r = s.recommend(meta, prof8, mode)
    print("\n== %s ==" % mode)
    print(" values:", r["values"])
    print(" est:", r["estimates"])
    for n in r["notes"]:
        print("  -", n)
    errs, warns = s.validate(r["values"], gpu_count=1)
    print(" validate:", errs, warns)
    assert not errs

# Синтетическая MoE-мета (по плотной): проверяем MoE-ветку recommend()
# и MTP по метаданным, без привязки к конкретной модели/файлу.
moe_meta = dict(meta)
moe_meta.update({"is_moe": True, "expert_bytes": int(meta["size"] * 0.85),
                 "dense_bytes": int(meta["size"] * 0.15), "moe_layers": meta["n_layer"],
                 "has_mtp": True, "reasoning_template": True})

big = {"vram_max": 48 * 1024**3, "ram_bytes": 128 * 1024**3, "logical_cpus": 32, "gpu_count": 1}
r = s.recommend(moe_meta, big, "balanced")
print("\n48GB GPU balanced ngl/ncmoe:", r["values"].get("ngl"), r["values"].get("n_cpu_moe"), "| notes0:", r["notes"][2][:110])
assert not r["values"].get("n_cpu_moe")
assert r["values"].get("spec_type") == "draft-mtp", r["values"]

cpu = {"vram_max": 0, "ram_bytes": 32 * 1024**3, "logical_cpus": 10, "gpu_count": 0}
r = s.recommend(moe_meta, cpu, "balanced")
print("\ncpu-only:", r["values"])
assert r["values"]["ngl"] == "0" and r["values"]["threads"] == "10"

dense = {"size": 5 * 1024**3, "expert_bytes": 0, "dense_bytes": 5 * 1024**3, "emb_bytes": 0,
         "n_layer": 40, "moe_layers": 0, "kv_per_token_q8": 20000, "ctx_max": 131072,
         "is_moe": False, "arch": "llama", "name": "Llama-3.1-8B", "quant": "Q4_K_M"}
r = s.recommend(dense, prof8, "quality")
print("\ndense 8B quality:", r["values"])
assert r["values"]["cache_type_k"] == "f16" and int(r["values"]["ngl"]) >= 20, r["values"]

remote = {"size": 20 * 1024**3, "expert_bytes": 0, "dense_bytes": 0, "emb_bytes": 0,
          "n_layer": 0, "moe_layers": 0, "kv_per_token_q8": 0, "ctx_max": 262144,
          "is_moe": True, "arch": "examplemoe", "name": "org/model", "quant": "Q4_K_M"}
r = s.recommend(remote, prof8, "speed")
print("\nremote moe speed:", r["values"])
assert r["values"].get("cpu_moe") == "on" and int(r["values"].get("moe_cache_mib") or 0) > 0

errs, _ = s.validate({"main_gpu": "9", "tensor_split": "1,1"}, gpu_count=1)
print("\ngpu validate errs:", errs)
assert any("main-gpu" in e for e in errs)
print("OK")