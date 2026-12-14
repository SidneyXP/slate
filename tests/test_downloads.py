import sys, os, time, threading, tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_catalog as c

PAYLOAD = os.urandom(3 * 1024 * 1024 + 12345)
print("payload bytes:", len(PAYLOAD))

class H(BaseHTTPRequestHandler):
    ranges_seen = []
    paths_seen = []
    def do_GET(self):
        H.paths_seen.append(self.path)
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            H.ranges_seen.append(start)
            body = PAYLOAD[start:]
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(PAYLOAD) - 1, len(PAYLOAD)))
        else:
            body = PAYLOAD
            self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
c.HF_WEB = "http://127.0.0.1:%d" % port

tmp = tempfile.mkdtemp(prefix="slate-dl-test-")
dl = c.Downloads(tmp)
job = dl.start("test-org/tiny-model", [{"name": "tiny-Q4_K_M.gguf", "size": len(PAYLOAD)}])
print("job:", job["id"], job["status"], job["dest_dir"])

deadline = time.time() + 20
final = None
while time.time() < deadline:
    jobs = {j["id"]: j for j in dl.list()}
    j = jobs[job["id"]]
    if j["status"] in ("done", "error", "cancelled"):
        final = j
        break
    time.sleep(0.2)
print("final:", final["status"], "done bytes:", final["done"], "err:", final["error"])
dest = os.path.join(final["dest_dir"], "tiny-Q4_K_M.gguf")
assert final["status"] == "done", final
assert os.path.isfile(dest) and os.path.getsize(dest) == len(PAYLOAD), dest
assert open(dest, "rb").read() == PAYLOAD
assert not os.path.exists(dest + ".part-slate")
print("file verified OK:", dest)

# файл в подпапке репозитория (HF отдаёт rfilename как "DFlash2/name.gguf")
job_sub = dl.start("test-org/tiny-model", [{"name": "DFlash2/tiny-Q4_K_M.gguf", "size": len(PAYLOAD)}])
deadline = time.time() + 20
final_sub = None
while time.time() < deadline:
    j = {x["id"]: x for x in dl.list()}[job_sub["id"]]
    if j["status"] in ("done", "error", "cancelled"):
        final_sub = j
        break
    time.sleep(0.2)
dest_sub = os.path.join(final_sub["dest_dir"], "DFlash2", "tiny-Q4_K_M.gguf")
print("subdir:", final_sub["status"], final_sub["error"], dest_sub)
assert final_sub["status"] == "done" and os.path.isfile(dest_sub)
assert open(dest_sub, "rb").read() == PAYLOAD
assert not os.path.exists(dest_sub + ".part-slate")
assert any("/test-org/tiny-model/resolve/main/DFlash2/tiny-Q4_K_M.gguf" in p
           for p in H.paths_seen), H.paths_seen
print("subdir file verified OK:", dest_sub)

# resume: заранее кладу половину .part-slate — загрузка должна дозакачать с Range
rsv = 100000
dest_dir = c._dest_dir(tmp, "test-org/tiny-model")
os.makedirs(dest_dir, exist_ok=True)
part = os.path.join(dest_dir, "resume-Q4_K_M.gguf.part-slate")
with open(part, "wb") as fh:
    fh.write(PAYLOAD[:rsv])
job_r = dl.start("test-org/tiny-model", [{"name": "resume-Q4_K_M.gguf", "size": len(PAYLOAD)}])
deadline = time.time() + 20
final_r = None
while time.time() < deadline:
    j = {x["id"]: x for x in dl.list()}[job_r["id"]]
    if j["status"] in ("done", "error", "cancelled"):
        final_r = j
        break
    time.sleep(0.2)
dest_r = os.path.join(dest_dir, "resume-Q4_K_M.gguf")
print("resume:", final_r["status"], final_r["error"], "ranges:", H.ranges_seen, "done:", final_r["done"])
assert final_r["status"] == "done", final_r
assert open(dest_r, "rb").read() == PAYLOAD
assert rsv in H.ranges_seen
assert final_r["done"] == len(PAYLOAD)
print("resume verified OK")

# опасные имена отбиваются до сети
for bad in ("../x.gguf", "a/../../x.gguf", "C:/x.gguf", "x.gguf:ads", ""):
    try:
        dl.start("test-org/tiny-model", [{"name": bad, "size": 1}])
    except ValueError:
        pass
    else:
        raise AssertionError("принято недопустимое имя: %r" % (bad,))
print("bad names rejected OK")

# size mismatch -> error, no final file
job2 = dl.start("test-org/tiny-model", [{"name": "bad-Q8_0.gguf", "size": len(PAYLOAD) + 999}])
deadline = time.time() + 20
final2 = None
while time.time() < deadline:
    j = {x["id"]: x for x in dl.list()}[job2["id"]]
    if j["status"] in ("done", "error", "cancelled"):
        final2 = j
        break
    time.sleep(0.2)
print("mismatch job:", final2["status"], final2["error"][:120])
assert final2["status"] == "error"
assert not os.path.exists(os.path.join(final2["dest_dir"], "bad-Q8_0.gguf"))
print("mismatch rejected OK (.part остался для разбора)")

# cancel queued job: occupy worker with slow-ish job then queue+cancel second
job3 = dl.start("test-org/tiny-model", [{"name": "tiny-Q4_K_M.gguf", "size": len(PAYLOAD)}])
job4 = dl.start("test-org/tiny-model", [{"name": "later-Q4_K_M.gguf", "size": len(PAYLOAD)}])
ok = dl.cancel(job4["id"])
j4 = {x["id"]: x for x in dl.list()}[job4["id"]]
print("cancel queued:", ok, j4["status"])
assert ok and j4["status"] == "cancelled"
print("ALL DOWNLOAD TESTS OK")
srv.shutdown()
