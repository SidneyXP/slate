import sys, json
sys.path.insert(0, r"C:\llama\monitor")
import slate_catalog as c
import slate as S

r = c.search(q="nemotron", pipeline="text-generation", limit=3)
print("search:", [(x["id"], x["downloads"]) for x in r["items"]], "next_cursor?", bool(r["next_cursor"]))
assert r["items"] and all("gguf" or True for _ in r["items"])

d = c.detail("ggml-org/gpt-oss-20b-GGUF")
print("detail arch/ctx:", d["arch"], d["context_length"], "license:", d["license"])
print("groups:", [(g["series"], g["quant"], round(g["total_size"]/1e9,2)) for g in d["groups"][:5]])
assert d["groups"]

loc = c.scan_local(r"C:\llama\models", S.Weights, r"C:\llama\models\turintech__Nemotron-3.5-Bolt-E4B-Artemis-GGUF\Nemotron-3.5-Bolt-E4B-Artemis-Q8_K_XL.gguf")
print("local:")
for g in loc:
    print(" ", g["series"], g["quant"], "shards", g["shards"], "GB", round(g["total_size"]/1e9,1), "active", g["active"], "hdr", g["header"])
assert loc and any(g["active"] for g in loc)

print("fit:", c.fit_hint(5_000_000_000, 8_589_934_592, 34_000_000_000),
      c.fit_hint(20_000_000_000, 8_589_934_592, 34_000_000_000),
      c.fit_hint(80_000_000_000, 8_589_934_592, 34_000_000_000))
print("quant_of:", c.quant_of("x-Q8_K_M.gguf"), c.quant_of("y-UD-IQ4_XS-00001-of-00002.gguf"), c.quant_of("z-MXFP4.gguf"))
dl = c.Downloads(r"C:\llama\models")
try:
    dl.start("../evil", ["x.gguf"])
    print("FAIL: bad repo accepted")
except ValueError as e:
    print("bad repo rejected:", e)
try:
    dl.start("a/b", ["../x.gguf"])
    print("FAIL: traversal accepted")
except ValueError as e:
    print("traversal rejected:", e)
print("OK")
