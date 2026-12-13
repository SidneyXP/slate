"""cdpshot.py - снимки страницы Slate через CDP headless Edge (реальный тайминг, SSE успевает)."""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

import websocket

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 9333
TMP = os.path.join(os.environ["TEMP"], "opencode")
UDD = os.path.join(TMP, "edge-cdp")


def targets():
    with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT, timeout=5) as r:
        return [t for t in json.loads(r.read().decode()) if t.get("type") == "page"]


def call(ws, mid, method, params=None):
    ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == mid:
            if "error" in msg:
                raise RuntimeError("%s: %s" % (method, msg["error"]))
            return msg.get("result", {})


def main(urls, secs=9):
    os.makedirs(UDD, exist_ok=True)
    proc = subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
                             "--remote-debugging-port=%d" % PORT, "--remote-allow-origins=*",
                             "--window-size=1680,1000", "--user-data-dir=" + UDD, "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out = []
    try:
        for _ in range(40):
            try:
                if targets():
                    break
            except Exception:
                time.sleep(0.7)
        t = targets()[0]
        ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=30,
                                         origin="http://127.0.0.1")
        mid = 0

        def nxt():
            nonlocal mid
            mid += 1
            return mid

        call(ws, nxt(), "Page.enable")
        call(ws, nxt(), "Emulation.setDeviceMetricsOverride",
             {"width": 1680, "height": 1000, "deviceScaleFactor": 1, "mobile": False})
        for i, url in enumerate(urls, 1):
            call(ws, nxt(), "Page.navigate", {"url": url})
            time.sleep(secs)
            tag = (re.search(r"#tab=(\w+)", url) or [None, "main"])[1]
            name = os.path.join(TMP, "slate-%d-%s.png" % (i, tag))
            img = call(ws, nxt(), "Page.captureScreenshot", {"format": "png"})
            with open(name, "wb") as fh:
                fh.write(base64.b64decode(img["data"]))
            probe = call(ws, nxt(), "Runtime.evaluate",
                         {"expression": "JSON.stringify({state: document.querySelector('#state')"
                                        ".textContent, dec: document.querySelector('#dec-v').textContent,"
                                        " totals: document.querySelector('#totals').textContent,"
                                        " rows: document.querySelectorAll('#p-req tbody tr').length,"
                                        " hw: document.querySelector('#p-hw').textContent.replace(/\\s+/g,' ').slice(0,220)})",
                          "returnByValue": True})
            raw = ((probe.get("result") or {}).get("value")) or "{}"
            out.append((url, name, os.path.getsize(name), json.loads(raw)))
        ws.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    for url, name, size, probe in out:
        print("->", name, size, "байт")
        print("   ", json.dumps(probe, ensure_ascii=False)[:300])
    return 0


if __name__ == "__main__":
    args = sys.argv[1:] or ["http://127.0.0.1:8080/"]
    sys.exit(main(args))
