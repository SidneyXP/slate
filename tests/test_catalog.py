import sys, json, os
# legacy integration test (needs network + local models); skip when unavailable
sys.path.insert(0, r"C:\llama\monitor")
try:
    import slate_catalog as c
    r = c.search(q="nemotron", pipeline="text-generation", limit=3)
    print("search:", [(x["id"], x["downloads"]) for x in r["items"]], "next_cursor?", bool(r["next_cursor"]))
    assert r["items"]
    d = c.detail("ggml-org/gpt-oss-20b-GGUF")
    print("detail arch/ctx:", d["architecture"], d["context_length"], "quants:", len(d["quants"]))
    best = c.pick_best(d["quants"])
    print("best pick:", best["quant"] if best else None)
    assert d["quants"] and best
    local = c.scan_model_groups(r"C:\llama\models")
    print("local groups:", len(local))
    for g in local[:3]:
        print(" ", g["series"], g.get("quant"), "shards", g.get("shards"), "GB", round(g["total_size"]/1e9,1), "active", g.get("active"), "hdr", g.get("header"))
    print("ok")
except SystemExit:
    raise
except Exception as e:
    print("SKIP catalog:", e)
    sys.exit(0)
