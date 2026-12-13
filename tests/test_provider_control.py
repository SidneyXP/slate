"""Task 3: управление Strata через Provider (фейковый exe) + запрет switch."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "monitor"))
import slate  # noqa: E402
import slate_provider as provider  # noqa: E402

FAKE = r'''
import sys, json, os, threading, time, http.server, socketserver
a = sys.argv[1:]
if "--status" in a:
    port = os.environ.get("FAKE_PORT") or "18081"
    print(json.dumps({"running": True, "model": "Qwen4-35B-A3B-Strata", "port": int(port)}))
elif "--show-key" in a:
    print("sk-fake")
elif "--stop" in a:
    pidfile = os.environ.get("FAKE_PIDFILE")
    if pidfile and os.path.exists(pidfile):
        try:
            os.kill(int(open(pidfile).read().strip()), 15)
        except Exception:
            pass
    print("{}")
    sys.exit(0)
else:
    port = int(a[a.index("--port") + 1])
    pidfile = os.environ.get("FAKE_PIDFILE")
    if pidfile:
        with open(pidfile, "w") as fh:
            fh.write(str(os.getpid()))
    class H(http.server.BaseHTTPRequestHandler):
        def _r(self):
            b = json.dumps({"status": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        do_GET = _r
        do_POST = _r
        def log_message(self, *x):
            pass
    srv = socketserver.TCPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    while True:
        time.sleep(3600)
'''


def test_switch_rejected():
    slate.PROVIDER_CFG = {"provider": "strata", "strata_port": 18081, "strata_exe": ""}
    res = slate.strata_control("switch")
    assert "моделями управляет Strata" in res.get("error", ""), res


def test_warm_skipped():
    slate.PROVIDER_CFG = {"provider": "strata", "strata_port": 18081, "strata_exe": ""}
    res = slate.strata_control("warm")
    assert res.get("skipped") == "Strata прогревает модель сама", res


def test_fake_exe_start_stop():
    import socket
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        pidfile = os.path.join(d, "fake.pid")
        os.environ["FAKE_PORT"] = str(port)
        os.environ["FAKE_PIDFILE"] = pidfile
        fake = os.path.join(d, "fake_strata.py")
        with open(fake, "w", encoding="utf-8") as fh:
            fh.write(FAKE)
        prov = provider.Provider(exe=sys.executable, args_prefix=[fake],
                                  cfg={"strata_port": port, "strata_args": []})
        assert prov.health() is False
        assert prov.start() is True
        for _ in range(80):
            if prov.health():
                break
            time.sleep(0.25)
        assert prov.health() is True, "fake exe не поднял порт"
        st = prov.status()
        assert st.get("running") is True, st
        assert "Qwen4-35B-A3B-Strata" in st.get("model", ""), st
        assert st.get("port") == port, st
        prov.stop()
        for _ in range(80):
            if not prov.health():
                break
            time.sleep(0.25)
        assert prov.health() is False, "fake exe не остановился"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
