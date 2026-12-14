"""Компаньоны каталога: воркер, confirm-гейт API /api/catalog/download.

Запуск: python tests\\test_companion_downloads.py

Сеть не нужна: HF_WEB указывает на локальный stub-сервер, detail() подменён.
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_catalog as catalog  # noqa: E402

PAYLOAD = os.urandom(256 * 1024 + 7)


class H(BaseHTTPRequestHandler):
    paths_seen = []

    def do_GET(self):
        H.paths_seen.append(self.path)
        if "slow" in self.path:
            time.sleep(1.0)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
catalog.HF_WEB = "http://127.0.0.1:%d" % srv.server_address[1]


def _wait(dl, job_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = {x["id"]: x for x in dl.list()}.get(job_id)
        if job and job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError("job не завершился: %r" % (job_id,))


# ---------------------------------------------------------------- воркер

def test_worker_downloads_companion_in_subdir():
    with tempfile.TemporaryDirectory() as tmp:
        dl = catalog.Downloads(tmp)
        job = dl.start("acme/Model-GGUF",
                       [{"name": "tokenizer/tokenizer.json", "size": len(PAYLOAD)}],
                       allow_companions=True)
        assert job["companions"] == ["tokenizer/tokenizer.json"], job
        final = _wait(dl, job["id"])
        assert final["status"] == "done", final
        dest = os.path.join(final["dest_dir"], "tokenizer", "tokenizer.json")
        assert os.path.isfile(dest), dest
        assert os.path.getsize(dest) == len(PAYLOAD)
        assert open(dest, "rb").read() == PAYLOAD
        assert not os.path.exists(dest + ".part-slate")
        assert final["done"] == len(PAYLOAD)
        assert any("/acme/Model-GGUF/resolve/main/tokenizer/tokenizer.json" in p
                   for p in H.paths_seen), H.paths_seen
    print("companion subdir download ok")


def test_worker_companion_size_mismatch_is_error():
    with tempfile.TemporaryDirectory() as tmp:
        dl = catalog.Downloads(tmp)
        job = dl.start("acme/Model-GGUF",
                       [{"name": "tokenizer/bad.json", "size": len(PAYLOAD) + 5}],
                       allow_companions=True)
        final = _wait(dl, job["id"])
        assert final["status"] == "error", final
        assert "ожидалось" in final["error"], final
        dest = os.path.join(final["dest_dir"], "tokenizer", "bad.json")
        assert not os.path.exists(dest), dest
        assert os.path.isfile(dest + ".part-slate"), dest + ".part-slate"
    print("companion size check ok")


def test_worker_companion_cancel_queued_job():
    with tempfile.TemporaryDirectory() as tmp:
        dl = catalog.Downloads(tmp)
        blocker = dl.start("acme/Model-GGUF",
                           [{"name": "slow-Q4_K_M.gguf", "size": len(PAYLOAD)}])
        second = dl.start("acme/Model-GGUF",
                          [{"name": "tokenizer/tokenizer.json", "size": len(PAYLOAD)}],
                          allow_companions=True)
        before = {x["id"]: x for x in dl.list()}[second["id"]]
        assert before["status"] == "queued", before
        ok = dl.cancel(second["id"])
        after = {x["id"]: x for x in dl.list()}[second["id"]]
        assert ok and after["status"] == "cancelled", (ok, after)
        assert _wait(dl, blocker["id"])["status"] == "done"
    print("companion cancel ok")


# ---------------------------------------------------------------- API

import slate  # noqa: E402   (тем же процессом, сервер не поднимается)

DETAIL = {
    "id": "acme/Model-GGUF",
    "siblings": [
        {"rfilename": "Model-Q4_K_M.gguf", "size": 4_000_000_000},
        {"rfilename": "tokenizer/tokenizer.json", "size": len(PAYLOAD)},
        {"rfilename": "Model-PLE-Q4.gguf", "size": len(PAYLOAD)},
        {"rfilename": "README.md", "size": 42},
    ],
    # развёрнутый ответ catalog.detail() (его отдаёт /api/catalog/model)
    "other_files": [
        {"name": "tokenizer/tokenizer.json", "size": len(PAYLOAD)},
        {"name": "README.md", "size": 42},
    ],
    "companions": [{"name": "Model-PLE-Q4.gguf", "size": len(PAYLOAD)}],
    "mmproj_files": [],
    "draft_files": [],
    "gguf": {"architecture": "qwen3moe"},
}


class FakeHandler:
    _body_json = staticmethod(slate.Handler._body_json)

    def _json(self, obj, status=200):
        return status, obj


def _post(payload):
    return slate.Handler.api_catalog_download(FakeHandler(), json.dumps(payload).encode("utf-8"))


def _api_env(tmp):
    dl = catalog.Downloads(tmp)
    slate.APP["downloads"] = dl
    return dl


def test_api_companion_requires_confirm():
    orig = catalog.detail
    catalog.detail = lambda repo: DETAIL
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            # explicit companions без confirm
            st, res = _post({"repo": "acme/Model-GGUF", "companions": True,
                             "files": [{"name": "tokenizer/tokenizer.json", "size": 1}]})
            assert st == 400 and "подтверждение" in res["error"]["message"], (st, res)
            # имя из other_files без companions, но без confirm - тоже 400
            st, res = _post({"repo": "acme/Model-GGUF",
                             "files": [{"name": "tokenizer/tokenizer.json", "size": 1}]})
            assert st == 400 and "подтверждение" in res["error"]["message"], (st, res)
            assert dl.list() == []
        # модель без confirm работает как раньше
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "acme/Model-GGUF",
                             "files": [{"name": "Model-Q4_K_M.gguf", "size": len(PAYLOAD)}]})
            assert st == 201, (st, res)
            assert res["companions"] == [], res
            assert _wait(dl, res["id"])["status"] == "done"
    finally:
        catalog.detail = orig
    print("api confirm gate ok")


def test_api_companion_download_with_flag_and_confirm():
    called = []
    orig = catalog.detail
    catalog.detail = lambda repo: called.append(repo) or DETAIL
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "acme/Model-GGUF", "companions": True, "confirm": True,
                             "files": [{"name": "Model-Q4_K_M.gguf", "size": len(PAYLOAD)},
                                       {"name": "Model-PLE-Q4.gguf", "size": len(PAYLOAD)}]})
            assert st == 201, (st, res)
            assert res["files"] == ["Model-Q4_K_M.gguf", "Model-PLE-Q4.gguf"], res
            assert res["companions"] == ["Model-PLE-Q4.gguf"], res
            assert called == [], "явный companions не должен ходить в detail()"
            final = _wait(dl, res["id"])
            assert final["status"] == "done", final
            assert os.path.isfile(os.path.join(final["dest_dir"], "Model-PLE-Q4.gguf"))
    finally:
        catalog.detail = orig
    print("api explicit companions ok")


def test_api_listed_companion_is_inferred_but_needs_confirm():
    orig = catalog.detail
    catalog.detail = lambda repo: DETAIL
    try:
        # только известный каталогу компаньон: allow выводится из detail, confirm нужен
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "acme/Model-GGUF", "confirm": True,
                             "files": [{"name": "tokenizer/tokenizer.json", "size": len(PAYLOAD)}]})
            assert st == 201, (st, res)
            assert res["companions"] == ["tokenizer/tokenizer.json"], res
            assert _wait(dl, res["id"])["status"] == "done"
        # смесь модель+компаньон без явного companions: не выводим, отказ
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "acme/Model-GGUF", "confirm": True,
                             "files": [{"name": "Model-Q4_K_M.gguf", "size": 1},
                                       {"name": "tokenizer/tokenizer.json", "size": 1}]})
            assert st == 400 and "разрешения" in res["error"]["message"], (st, res)
            assert dl.list() == []
        # неизвестное имя без companions: не выводим, отказ
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "acme/Model-GGUF", "confirm": True,
                             "files": [{"name": "secret/unknown.bin", "size": 1}]})
            assert st == 400 and "разрешения" in res["error"]["message"], (st, res)
            assert dl.list() == []
    finally:
        catalog.detail = orig
    print("api listed companions ok")


def test_api_download_keeps_existing_gates():
    orig = catalog.detail
    catalog.detail = lambda repo: DETAIL
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dl = _api_env(tmp)
            st, res = _post({"repo": "../evil", "files": ["x.gguf"]})
            assert st == 400 and "Неверный id репозитория" in res["error"]["message"], (st, res)
            st, res = _post({"repo": "acme/Model-GGUF", "companions": True, "confirm": True,
                             "files": [{"name": "../tokenizer.json", "size": 1}]})
            assert st == 400 and "Недопустимое имя файла" in res["error"]["message"], (st, res)
            st, res = _post({"repo": "acme/Model-GGUF", "files": []})
            assert st == 400 and "Не выбран ни одного файла" in res["error"]["message"], (st, res)
            st, res = slate.Handler.api_catalog_download(FakeHandler(), b"{not json")
            assert st == 400, (st, res)
            assert dl.list() == []
    finally:
        catalog.detail = orig
    print("api existing gates ok")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("COMPANION DOWNLOAD TESTS OK")
    srv.shutdown()