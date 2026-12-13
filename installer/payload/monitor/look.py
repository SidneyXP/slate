"""look.py - проверка, какая палитра реально применилась: посчитанные стили + кадры.

Страница рисуется и без движка, поэтому стили можно сверить в любой момент;
кадры с данными снимаем, когда движок жив.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

import websocket

PORT = 9334
TMP = os.path.join(os.environ["TEMP"], "opencode")
UDD = os.path.join(TMP, "edge-look")
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

EXPR = r"""
(() => {
  const q = (s) => document.querySelector(s);
  const rect = (s) => { const e = q(s); return e ? Math.round(e.getBoundingClientRect().height) : null; };
  const cs = getComputedStyle(document.documentElement);
  const dec = q('#dec-v'), exp = q('#exp-map'), cell = exp && exp.querySelector('polygon');
  return JSON.stringify({
    theme: document.documentElement.dataset.theme || '(не задан)',
    title: document.title,
    palette: q('link[href="web/slate-palette.css"]') ? 'подключена' : 'НЕТ',
    bg: cs.getPropertyValue('--bg').trim(), fg: cs.getPropertyValue('--fg').trim(),
    accent: cs.getPropertyValue('--accent').trim(), warn: cs.getPropertyValue('--warn').trim(),
    bodyBg: getComputedStyle(document.body).backgroundColor,
    bodyFg: getComputedStyle(document.body).color,
    heroH: rect('.hero'), panelH: rect('.panel'),
    decSize: dec ? getComputedStyle(dec).fontSize : null,
    decColor: dec ? getComputedStyle(dec).color : null,
    cells: exp ? exp.querySelectorAll('polygon').length : 0,
    btn: q('#theme') ? getComputedStyle(q('#theme')).color : null,
    axis: [].slice.call(document.querySelectorAll('.ch .axis span')).map(e => e.textContent),
    whyShown: q('#why') ? !q('#why').hidden : null,
    whyText: q('#why') ? q('#why').textContent : null,
    tabs: q('#tabs') ? q('#tabs').textContent.replace(/\s+/g,' ').trim() : null,
    totals: q('#totals') ? q('#totals').textContent : null
  });
})()
"""


def main(urls=None, secs=9):
    urls = urls or ["http://127.0.0.1:8080/"]
    os.makedirs(UDD, exist_ok=True)
    proc = subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
                             "--remote-debugging-port=%d" % PORT, "--remote-allow-origins=*",
                             "--window-size=1680,1000", "--user-data-dir=" + UDD, "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        target = None
        for _ in range(40):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % PORT, timeout=4) as r:
                    pages = [t for t in json.loads(r.read().decode()) if t.get("type") == "page"]
                if pages:
                    target = pages[0]
                    break
            except Exception:
                pass
            time.sleep(0.7)
        if not target:
            print("edge не поднялся")
            return 1
        ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=40, origin="http://127.0.0.1")
        n = [0]

        def call(method, params=None):
            n[0] += 1
            ws.send_text(json.dumps({"id": n[0], "method": method, "params": params or {}}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == n[0]:
                    if "error" in msg:
                        raise RuntimeError("%s: %s" % (method, msg["error"]))
                    return msg.get("result", {})

        call("Page.enable")
        call("Emulation.setDeviceMetricsOverride", {"width": 1680, "height": 1000, "deviceScaleFactor": 1, "mobile": False})
        for i, url in enumerate(urls, 1):
            call("Page.navigate", {"url": url})
            time.sleep(secs)
            got = call("Runtime.evaluate", {"expression": EXPR, "returnByValue": True})
            print(json.dumps(json.loads(got.get("result", {}).get("value") or "{}"), ensure_ascii=False, indent=1))
            img = call("Page.captureScreenshot", {"format": "png"})
            name = os.path.join(TMP, "look-%d.png" % i)
            with open(name, "wb") as fh:
                fh.write(base64.b64decode(img["data"]))
            print("   кадр:", name)
            # переключение темы кнопкой
            if i == 1:
                call("Runtime.evaluate", {"expression": "document.getElementById('theme').click()", "returnByValue": True})
                time.sleep(3)
                got = call("Runtime.evaluate", {"expression": EXPR, "returnByValue": True})
                d = json.loads(got.get("result", {}).get("value") or "{}")
                print("   после клика по aA:", d.get("theme"), "accent", d.get("accent"), "палитра:", d.get("palette"))
                call("Runtime.evaluate", {"expression": "document.getElementById('theme').click()", "returnByValue": True})
        ws.close()
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
