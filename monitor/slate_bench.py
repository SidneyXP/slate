#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slate_bench.py - замер кандидатов на этой машине ДО рекомендации (используется установщиком).

Поток:
  1. кандидаты: эталон (текущий start-engine.bat) + планы установщика (например balanced и speed);
  2. каждый кандидат запускается на отдельном порту (BENCH_PORT), ждём готовности, короткий замер:
     прогрев, 3 запроса decode (по 160 токенов), один длинный prefill (~2k токенов), пик VRAM;
  3. выбор по правилу select(): проходят те, кто жив, без ошибок, не выходит за VRAM-лимит и
     не медленнее эталона (decode >= 95%, prefill >= 90%); среди них берём самый быстрый decode;
     если никто не проходит - рекомендуем эталон (текущую конфигурацию), а не новую;
  4. результат пишется в setup-selection.json; bat НЕ переписывается (это делает --write отдельно).

Прод (PROD_PORT: LLAMA_ENGINE_PORT или 8082) не трогаем без явного stop_engine=True: VRAM одна на всех, и замер при
работающем движке врёт. Если движок был запущен и мы его остановили - поднимаем обратно тем же bat.
"""
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import slate_settings as S       # noqa: E402

EXE = r"C:\llama\bin\llama-server.exe"
BAT = r"C:\llama\start-engine.bat"
# Прод-порт: LLAMA_ENGINE_PORT (выставляет установщик при сдвиге порта), иначе 8082.
PROD_PORT = S.configured_upstream_port()
ENGINE_DEFAULT_PORT = 8082   # дефолт самого llama-server без --port (не наш конфиг)
BENCH_PORT = 8092
LAUNCHER = os.path.join(HERE, "engine-start.pyw")
SELECTION = os.path.join(HERE, "setup-selection.json")
LOG = os.path.join(HERE, "setup-bench-engine.log")
GIB = 1024.0 ** 3
# Лимит пика VRAM считается от объёма карты: вся память минус запас на драйвер, браузер и DWM.
# На 8 ГиБ карте это даёт прежние 7.2 ГиБ; VRAM_LIMIT_GIB остаётся запасным значением на случай,
# когда NVML недоступен (нет драйвера, CPU-режим).
VRAM_RESERVE_GIB = 0.8
VRAM_LIMIT_GIB = 7.2
# Пик VRAM - мгновенная выборка по всей карте (в неё входят чужие окна), поэтому кандидат,
# вставший ровно на линию, не должен отбрасываться из-за одного отсчёта.
VRAM_LIMIT_TOLERANCE_GIB = 0.1


def pythonw_path():
    """pythonw рядом с текущим интерпретатором, затем PATH (заглушка WindowsApps пропускается)."""
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.isfile(cand):
        return cand
    for folder in (os.environ.get("PATH") or "").split(os.pathsep):
        if not folder or "WindowsApps" in folder:
            continue
        cand = os.path.join(folder, "pythonw.exe")
        if os.path.isfile(cand):
            return cand
    return sys.executable


PYTHONW = pythonw_path()


def vram_total_gib():
    """Полный объём VRAM первой карты, 0.0 если NVML недоступен."""
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import pynvml as nv
            nv.nvmlInit()
        return nv.nvmlDeviceGetMemoryInfo(nv.nvmlDeviceGetHandleByIndex(0)).total / GIB
    except Exception:
        return 0.0


def vram_limit_gib():
    """Лимит пика VRAM для этой карты: объём минус VRAM_RESERVE_GIB.

    LLAMA_VRAM_LIMIT_GIB переопределяет расчёт (машина без NVML, нестандартный запас).
    """
    forced = os.environ.get("LLAMA_VRAM_LIMIT_GIB")
    if forced:
        try:
            return float(forced)
        except ValueError:
            pass
    total = vram_total_gib()
    return round(total - VRAM_RESERVE_GIB, 2) if total else VRAM_LIMIT_GIB
DROP = {"api_key_file", "log_file", "port", "host"}

_LONG = ("Кальдера и пирокласт взаимодействуют с базальтом, поэтому измерения меняются. ")


def say(msg, log=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if log:
        log(line)


def _http(port, path, body=None, timeout=600):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def healthy(port):
    try:
        return _http(port, "/health", timeout=3).get("status") == "ok"
    except Exception:
        return False


def engine_pids(port):
    """PID llama-server, который слушает указанный порт (по аргументу --port в командной строке)."""
    import psutil
    out = []
    for p in psutil.process_iter(["name", "cmdline"]):
        if (p.info["name"] or "").lower().startswith("llama-server"):
            cmd = p.info["cmdline"] or []
            if ("--port" in cmd and str(port) == cmd[cmd.index("--port") + 1]) or \
               ("--port=%d" % port) in cmd:
                out.append(p.pid)
            elif port == ENGINE_DEFAULT_PORT and "--port" not in cmd:
                # без --port llama-server слушает свой дефолт (8082), а не сдвинутый PROD_PORT
                out.append(p.pid)
    return out


def vram_used_gib():
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import pynvml as nv
            nv.nvmlInit()
        return nv.nvmlDeviceGetMemoryInfo(nv.nvmlDeviceGetHandleByIndex(0)).used / GIB
    except Exception:
        return 0.0


def args_for(values, port=BENCH_PORT):
    v = {k: x for k, x in values.items() if k not in DROP}
    toks = []
    for chunk in S.build_chunks(v):
        toks += chunk.split(" ")
    return [EXE] + toks + ["--host", "127.0.0.1", "--port", str(port), "--log-file", LOG]


def workload(port):
    """Короткий, но честный замер. Возвращает метрики; ошибки - в поле errors."""
    res = {"decode": [], "prefill": None, "errors": []}
    # прогрев: кэш экспертов MoE наполняется по мере новых запросов. Короткий прогрев даёт
    # холодные первые замеры (проверено: 7 -> 12 -> 11 tok/s от запуска к запуску). Поэтому два
    # длинных прогрева и пять измеряемых запусков; в медиану идут последние четыре.
    try:
        for k in range(2):
            _http(port, "/v1/chat/completions", {
                "messages": [{"role": "user", "content": "Опиши архитектуру CPU (%d). " % k * 20}],
                "max_tokens": 256}, timeout=600)
    except Exception as exc:
        res["errors"].append("прогрев: %s" % exc)
        return res
    prompts = ["Опиши архитектуру CPU с гибридными ядрами (%d). " % i * 6 for i in range(5)]
    for p in prompts:
        try:
            r = _http(port, "/v1/chat/completions", {
                "messages": [{"role": "user", "content": p}], "max_tokens": 160}, timeout=600)
            t = r.get("timings") or {}
            if t.get("predicted_per_second"):
                res["decode"].append(float(t["predicted_per_second"]))
        except Exception as exc:
            res["errors"].append("decode: %s" % exc)
    try:
        r = _http(port, "/v1/chat/completions", {
            "messages": [{"role": "user", "content": _LONG * 220 + "Ответь: ок."}],
            "max_tokens": 1}, timeout=900)
        t = r.get("timings") or {}
        if t.get("prompt_per_second"):
            res["prefill"] = float(t["prompt_per_second"])
    except Exception as exc:
        res["errors"].append("prefill: %s" % exc)
    res["vram_peak_gib"] = round(vram_used_gib(), 2)
    warm = res["decode"][1:]                       # первый замер после прогрева ещё холодный
    res["decode_med"] = round(statistics.median(warm), 1) if warm else None
    return res


def run_candidate(name, values, log=None):
    """Запуск одного кандидата на BENCH_PORT, замер, остановка. Никаких чужих процессов не трогаем."""
    import psutil
    say("кандидат %s: запуск" % name, log)
    for pid in engine_pids(BENCH_PORT):
        psutil.Process(pid).kill()
    args = args_for(values)
    t0 = time.time()
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    row = {"name": name, "ready": False, "errors": [], "decode_med": None, "prefill": None,
           "vram_peak_gib": None, "alive": False, "plan": {k: values.get(k) for k in
                                                        ("ngl", "n_cpu_moe", "moe_cache_mib", "ctx_size",
                                                         "cache_type_k", "fit")}}
    try:
        t_ready = time.time() + 300
        while time.time() < t_ready:
            if proc.poll() is not None:
                row["errors"].append("процесс завершился при загрузке (код %s)" % proc.returncode)
                break
            if healthy(BENCH_PORT):
                row["ready"] = True
                break
            time.sleep(2)
        if row["ready"]:
            m = workload(BENCH_PORT)
            row.update({k: m.get(k) for k in ("decode_med", "prefill", "vram_peak_gib")})
            row["decode_runs"] = m["decode"]
            row["errors"] += m["errors"]
            time.sleep(1)
            row["alive"] = proc.poll() is None and not m["errors"]
        else:
            row["errors"].append("не поднялся за 300 с")
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
    row["seconds"] = round(time.time() - t0)
    say("кандидат %s: decode %s, prefill %s, VRAM %s ГиБ, жив %s, ошибки %s"
        % (name, row["decode_med"], row["prefill"], row["vram_peak_gib"], row["alive"], row["errors"] or "нет"), log)
    return row


def select(results, reference="эталон", limit=None):
    """Чистое правило выбора (тестируется отдельно).

    Проходит: жив, без ошибок, пик VRAM < лимита карты (vram_limit_gib(): объём минус 0.8 ГиБ,
    с допуском VRAM_LIMIT_TOLERANCE_GIB), decode >= 95% эталона и prefill >= 90% эталона
    (если эталон есть и измерен). Побеждает самый быстрый decode среди прошедших.
    Если прошедших нет - возвращаем эталон: новую модель рекомендуем только при явном выигрыше.
    """
    if limit is None:
        limit = vram_limit_gib()
    ref = next((r for r in results if r["name"] == reference), None)
    ok = []
    for r in results:
        if r["name"] == reference:
            continue
        if not r.get("alive") or r.get("errors") or r.get("decode_med") is None:
            continue
        if (r.get("vram_peak_gib") or 0) >= limit + VRAM_LIMIT_TOLERANCE_GIB:
            continue
        if ref and ref.get("decode_med") and r["decode_med"] < 0.95 * ref["decode_med"]:
            continue
        if ref and ref.get("prefill") and r.get("prefill") and r["prefill"] < 0.90 * ref["prefill"]:
            continue
        ok.append(r)
    if not ok:
        return {"chosen": reference, "reason": "ни один кандидат не прошёл критерии относительно эталона; "
                                                 "текущая конфигурация остаётся"}
    best = max(ok, key=lambda r: r["decode_med"])
    return {"chosen": best["name"], "reason": "прошёл все критерии и самый быстрый decode (%s tok/s)"
            % best["decode_med"]}


def bat_values():
    text, _ = S.read_bat_text(BAT)
    vals, _ = S.parse_bat(text)
    return vals


def stop_production(log=None):
    import psutil
    pids = engine_pids(PROD_PORT)
    for pid in pids:
        psutil.Process(pid).terminate()
    gone = time.time() + 15
    while time.time() < gone and any(psutil.pid_exists(p) for p in pids):
        time.sleep(1)
    for pid in pids:
        if psutil.pid_exists(pid):
            psutil.Process(pid).kill()
    say("прод (порт %d) остановлен на время замера" % PROD_PORT, log)
    return bool(pids)


def restore_production(log=None):
    try:
        subprocess.Popen([PYTHONW, LAUNCHER, BAT], creationflags=0x08000000, cwd=r"C:\llama")
    except Exception as exc:
        say("прод НЕ восстановлен: %s" % exc, log)
        return False
    for _ in range(120):
        time.sleep(3)
        if healthy(PROD_PORT):
            say("прод восстановлен тем же bat", log)
            return True
    say("прод НЕ ответил после восстановления", log)
    return False


def run_bench(candidates, stop_engine=False, log=None):
    """candidates: [(name, values)], первым должен идти эталон 'эталон'. Возвращает отчёт."""
    was_running = bool(engine_pids(PROD_PORT))
    if was_running and not stop_engine:
        return {"ok": False, "error": "движок запущен на %d: замер при работающем движке не точен. "
                                      "Остановите его или подтвердите остановку (stop_engine)." % PROD_PORT}
    stopped = stop_production(log) if was_running else False
    results = []
    restored = None
    try:
        for name, values in candidates:
            results.append(run_candidate(name, values, log))
    finally:
        if stopped:
            restored = restore_production(log)
    sel = select(results)
    report = {"ok": True, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "results": results, **sel,
              "stopped_engine": stopped, "restored": restored}
    with open(SELECTION, "w", encoding="utf-8") as fh:
        json.dump({**report, "values": {n: v for n, v in candidates}}, fh, ensure_ascii=False,
                  indent=1, default=str)
    return report
