"""fitinit.py - что именно делает -fit, когда -c задан явно.

Повод: выбор `-c 16384 -fit on -fitt 512` выглядел победителем, но в --help у `-fit`
написано "adjust UNSET arguments to fit in device memory". Если `-c` задан руками,
флаг может быть noise - и тогда «запас 512 МиБ» это не механизм, а совпадение.

Скрипт стартует движок на порту пробирки (8092) только до конца init и вытаскивает
из лога строки про память/подстройку, для трёх вариантов:
    with-c      -c 16384 -fit on -fitt 512   (как в кандидате C)
    no-c        -fit on -fitt 512            (-c не задан вообще)
    plain       -c 16384                     (без -fit, для сравнения)

Запускать при ВЫКЛЮЧЕННОМ проде и незакрытой пробирке: делить 8 ГиБ нельзя.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import apply_fit                                    # split_cmd/BAT - база из реального запуска
import fitprobe as P                                # переиспользуем запуск/убийство/порт

LOG = os.path.join(os.path.dirname(apply_fit.BAT), "logs", "fitinit.log")
PORT = 8093                                        # не совпадает с пробиркой, чтобы не сталкиваться
WANT = re.compile(r"fit|adjust|reclaim|memory|n_ctx|KV|buffer size|models = used|compute buffer", re.I)


def base_args():
    _, _, joined = apply_fit.split_cmd(open(apply_fit.BAT, encoding="utf-8").read())
    toks = re.findall(r'"[^"]*"|\S+', joined)
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        b = t.strip('"')
        if b in ("-c", "--ctx-size", "-fit", "--fit", "-fitt", "--fit-target", "-fitc"):
            skip = b not in ("-fit",)               # -fit без значения у нас тоже голый
            if b == "-fit":
                continue
            continue
        if b in ("--port",):
            skip = True
            continue
        out.append(b)
    return out


def run(tag, extra):
    args = base_args() + extra + ["--port", str(PORT), "--log-file", LOG, "--metrics"]
    if os.path.exists(LOG):
        os.remove(LOG)
    if P.port_owner(PORT):
        print("%-8s порт %d занят - освободи, иначе замеры бессмысленны" % (tag, PORT))
        return None
    p = subprocess.Popen([P.BIN] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    P.OWNED.append(p.pid)
    ready, props, t0 = False, {}, time.time()
    while time.time() - t0 < 300:
        time.sleep(2)
        try:
            with P.urllib.request.urlopen("http://127.0.0.1:%d/props" % PORT, timeout=3) as r:
                props = json.loads(r.read())
            if props.get("n_ctx"):
                ready = True
                break
        except Exception:
            if p.poll() is not None:
                break
        time.sleep(1.0)
    ctx = props.get("n_ctx")
    text = ""
    try:
        text = re.sub(r"\x1b\[[0-9;]*m", "", open(LOG, encoding="utf-8", errors="replace").read())
    except Exception:
        pass
    hits = [l.strip()[:150] for l in text.splitlines() if WANT.search(l)]
    subprocess.run(["taskkill", "/F", "/PID", str(p.pid), "/T"], capture_output=True, timeout=60)
    time.sleep(2)
    print("=== %s: %s | n_ctx=%s | готов=%s" % (tag, " ".join(extra), ctx, ready))
    for h in hits[-8:]:
        print("     " + h)
    return hits


def main():
    print("база (из start-engine.bat): %d токенов" % len(base_args()))
    run("plain", ["-c", "16384"])
    run("with-c", ["-c", "16384", "-fit", "on", "-fitt", "512"])
    run("no-c", ["-fit", "on", "-fitt", "512"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
