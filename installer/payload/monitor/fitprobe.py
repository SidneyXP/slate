"""fitprobe.py - подбор флагов llama-server под 8 ГиБ VRAM (RTX 3070 Laptop).

Две фазы на каждый кандидат:

  soak   - 14 разных запросов (~600 токенов), каждый со своим填充-текстом. Смысл:
           при --load-mode none веса и CUDA-графы наползают в VRAM по мере того,
           как запросы трогают разные эксперты. Именно так и умерал движок в
           длинной сессии агента (VRAM 7.89 из 8.0), а не от одного большого
           промпта - одиночный стресс до 15.5k токенов базовый конфиг пережил
           с пиком 4.73 ГиБ.
  stress - растущий контекст: 30%, 55%, 80%, 95% от -c, плюс два параллельных
           запроса, как когда агент и второй клиент сидят на одном слоте.

Пишет peak VRAM, жив ли движок, decode/prefill tok/s по фазам. Порт 8082 перед
каждым кандидатом освобождается: на Windows два процесса могут слушать один порт,
и тогда замеры показывают чужой движок.
"""
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import apply_fit                      # split_cmd/rebuild/BAT - тот же разбор, что при применении

PORT = 8092                # пробирка живёт на своём порту: рабочий движок остаётся на 8082
OWNED = []                 # PID движков, которые запустили мы - только их и убиваем
FORCE = "--force" in sys.argv   # с этим флагом пробирка сама гасит чужие движки
BIN = r"C:\llama\bin\llama-server.exe"
LOG = os.path.join(os.path.dirname(apply_fit.BAT), "logs", "fitprobe.log")
OUT = os.path.join(HERE, "fit-results.json")
MD = os.path.join(HERE, "fit-results.md")
HIST = os.path.join(HERE, "fit-history.jsonl")
LOCK = os.path.join(HERE, "fitprobe.lock")


def take_lock():
    """Один прогон за раз. Два процесса писали в fit-results.json одновременно,
    и строка A (единственная с настоящим CUDA OOM) оказалась затёрта строкой
    более позднего пропуска - то есть самый важный факт терялся молча."""
    try:
        if os.path.exists(LOCK):
            pid = int(open(LOCK, encoding="utf-8").read().strip() or 0)
            alive = pid and pid != os.getpid() and subprocess.run(
                ["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True,
                timeout=30).stdout.decode("utf-8", "replace").strip()
            if alive and str(pid) in alive:
                return False
        with open(LOCK, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
        return True
    except Exception:
        return True


def record(row):
    """История прогонов append-only: fit-results.json всегда «последнее слово по
    имени», а fit-history.jsonl помнит, что A умирал и когда именно."""
    try:
        with open(HIST, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(row, ts=time.strftime("%Y-%m-%d %H:%M:%S")),
                                ensure_ascii=False) + "\n")
    except Exception:
        pass


# Кандидаты варьируют только ручки памяти; всё остальное (модель, -a, --metrics,
# --log-file, sampling) берётся из реального запуска. Базой должен быть именно он:
# в start-engine.bat, например, стоит -c 32768, и «базовый» прогон на 16384 мерил
# бы не то, что у тебя фактически падает.
def bat_tokens():
    try:
        _, _, joined = apply_fit.split_cmd(open(apply_fit.BAT, encoding="utf-8").read())
    except SystemExit:
        joined = ""
    toks = [t.strip('"') for t in re.findall(r'"[^"]*"|\S+', joined)]
    return toks[1:]                              # без пути к exe; кавычки уже сняты


def _without_api_key(toks):
    """Тестовый движок на 8092 слушает только localhost, а harness ключа не шлёт:
    --api-key-file из bat дал бы 401 на каждый запрос."""
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        if t in ("--api-key-file", "--api-key"):
            skip = True
            continue
        out.append(t)
    return out


BASE = _without_api_key(bat_tokens())

# что кандидат умеет подменять в bat
MEMORY = ["-ngl", "-ncmoe", "-cmoe", "-ncffn", "--moe-cache-mib", "-c",
          "--spec-type", "--spec-draft-n-max", "-fit", "-fitt", "-fitc", "--load-mode",
          "--cache-type-k", "--cache-type-v", "-fa", "--parallel"]

try:
    import pynvml as nv
    nv.nvmlInit()
    HANDLE = nv.nvmlDeviceGetHandleByIndex(0)
except Exception:
    nv, HANDLE = None, None


def vram_used():
    if not HANDLE:
        return 0.0
    try:
        return nv.nvmlDeviceGetMemoryInfo(HANDLE).used
    except Exception:
        return 0.0


def vram_total():
    if not HANDLE:
        return 0.0
    try:
        return nv.nvmlDeviceGetMemoryInfo(HANDLE).total
    except Exception:
        return 0.0


def gib(x):
    return round((x or 0) / 1024 ** 3, 2)


def vram_text():
    return "VRAM %s / %s ГиБ" % (gib(vram_used()), gib(vram_total()))


class Sampler:
    """Тонкий опрос VRAM в отдельном потоке.

    Зачем: пик по секундным выборкам врёт. Пересборка CUDA-графа и докачка весов
    делают всплеск в сотни MiB и отпускают его за десятки миллисекунд - ровно между
    обычными выборками, а OOM случается внутри такого всплеска. Плюс на Windows NVML
    не отдаёт usedGpuMemory по процессам (там None), поэтому измеряем всё устройство и
    честно вычитаем холостой остаток (baseline).
    """

    def __init__(self, dt=0.15):
        self.dt, self.vals, self._stop = dt, [], threading.Event()
        self.th = None

    def _loop(self):
        while not self._stop.is_set():
            self.vals.append(vram_used())
            self._stop.wait(self.dt)

    def start(self):
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()
        return self

    def stop(self):
        if self.th:
            self._stop.set()
            self.th.join(timeout=5)
        v = sorted(self.vals)
        if not v:
            return {}
        return {"peak": gib(v[-1]), "p95": gib(v[int(0.95 * (len(v) - 1))]),
                "median": gib(v[len(v) // 2]), "n": len(v)}


def baseline_used():
    """Сколько GPU занято ДО старта движка: Windows + браузер + прочий графический
    шум. Без этой цифры «пик 5.63» выглядит запасом там, где его нет."""
    return gib(vram_used())



# ------------------------------------------------------------- процессы и порт

def port_owner(port=PORT):
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, timeout=20).stdout
        out = out.decode("utf-8", "replace") if isinstance(out, bytes) else out
    except Exception:
        return None
    for ln in out.splitlines():
        m = re.search(r"TCP\s+\S+:%d\s+\S+\s+LISTENING\s+(\d+)" % port, ln)
        if m:
            return int(m.group(1))
    return None


def engine_pids(mine=()):
    """Все llama-server.exe. Свои (те, что запустила пробирка) исключаем - они в mine."""
    try:
        raw = subprocess.run(["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, timeout=30).stdout
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    except Exception:
        return []
    return [int(m.group(1)) for m in re.finditer(r'"llama-server\.exe","(\d+)"', text)
            if int(m.group(1)) not in set(mine)]


def kill_engines(mine=(), secs=90):
    """Трогаем ТОЛЬКО процессы, которые запустили сами.

    Раньше было taskkill по owner'у порта: на Windows два процесса могут слушать один
    порт, из-за чего пробирка валила чужой движок (рабочий агент на Slate/роутере),
    а собственные прогоны потом падали с CUDA OOM уже на init.
    """
    for pid in list(mine):
        subprocess.run(["taskkill", "/F", "/PID", str(pid), "/T"], capture_output=True, timeout=60)
    t0 = time.time()
    while time.time() - t0 < secs:
        if not engine_pids(mine) and port_owner() is None:
            return True
        time.sleep(1.5)
    return not engine_pids(mine)


def engine_cmds():
    """pid + командная строка всех llama-server (нужно, чтобы отличить свой
    остаток от прошлого прогона от рабочего движокa агента)."""
    try:
        raw = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='llama-server.exe'\" | "
             "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, timeout=90).stdout
        txt = raw.decode("utf-8", "replace").strip()
        if not txt:
            return []
        data = json.loads(txt)
        return [d] if isinstance(data, dict) else list(data or [])
    except Exception:
        return []


def probe_leftovers():
    """Движки ПРЕДЫДУЩИХ прогонов пробирки.

    Отличаем по --log-file: наш лог = наш процесс. Раньше такой остаток считался
    «чужим движком», и весь прогон молча пропускался по всем кейсам - при том что
    убить его было безопасно.
    """
    tag = os.path.basename(LOG)
    out = []
    for d in engine_cmds():
        try:
            pid = int(d.get("ProcessId") or 0)
        except Exception:
            continue
        if pid and pid not in OWNED and tag in (d.get("CommandLine") or ""):
            out.append(pid)
    return out


def drop_leftovers(secs=40):
    left = probe_leftovers()
    if not left:
        return []
    say("снимаю остаток прошлых прогонов пробирки: %s" % ", ".join(map(str, left)))
    for pid in left:
        subprocess.run(["taskkill", "/F", "/PID", str(pid), "/T"], capture_output=True, timeout=60)
    t0 = time.time()
    while time.time() - t0 < secs and port_owner(PORT) is not None:
        time.sleep(1.0)
    return left


def foreign_engine():
    """Есть ли чужой движок - с ним замеры VRAM бессмысленны (память одна на всех).
    Остаток собственных прогонов сюда не входит: его снимает drop_leftovers()."""
    left = set(probe_leftovers())
    ps = [p for p in engine_pids(mine=OWNED) if p not in left]
    return ps[0] if ps else None



def server(args, env=None):
    """Запуск пробирочного движка на 8092.

    Ничего чужого не убиваем: рабочий движок на 8082 (агент через Slate,
    team7-скрипты) остаётся в покое, мы закрываем только свои прошлые прогоны.
    """
    kill_engines(mine=OWNED)
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.Popen([BIN] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=e)
    OWNED.append(p.pid)
    for _ in range(40):                       # должен пережить старт и именно он занять порт
        time.sleep(0.5)
        if p.poll() is not None:
            return p
        if port_owner() == p.pid:
            return p
    return p


def wait_ready(secs=300):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % PORT, timeout=5) as r:
                if json.loads(r.read())["status"] == "ok":
                    return True
        except Exception:
            pass
        if port_owner() is None:
            return False                     # процесс умер, ждать нечего
        time.sleep(2)
    return False


# -------------------------------------------------------------------- запросы

TOPIC = ("базальт", "тефра", "пирокласт", "лапилли", "газ", "шлак", "подушка", "дайк", "силл", "кальдера",
         "фумарола", "сейсмика", "термометр", "дрон", "пепел", "сернистый", "андезит", "риолит", "мулл", "обсидиан")


def prompt_text(units, salt):
    """Разный текст при одном объёме: иначе префикс-кэш съедает работу и эксперты не грузятся."""
    rnd = random.Random(salt)
    chunks = []
    for i in range(units):
        a, b, c = rnd.sample(TOPIC, 3)
        chunks.append("%s взаимодействует с %s, поэтому %s влияет на измерения %d. " % (a, b, c, salt * 7 + i))
    return "".join(chunks) + "\nОтветь одним словом: ок."


def send(units, max_tokens, salt=1, stream=False):
    # stream_options обязателен: без include_usage llama.cpp в стриме просто НЕ
    # присылает чанк с usage (timings при этом есть). Без этого параллельные
    # запросы выглядели «оборванными», хотя отрабатывали целиком - я сам же и
    # поймал это на втором прогоне.
    req_body = {"messages": [{"role": "user", "content": prompt_text(units, salt)}],
                "max_tokens": max_tokens, "stream": stream}
    if stream:
        req_body["stream_options"] = {"include_usage": True, "include_timings": True}
    body = json.dumps(req_body).encode()
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % PORT, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            if stream:
                # usage/timings могут прийти в любом чанке (и часто не в последнем),
                # поэтому собираем по всем, а не "последняя строка"
                acc, last = {}, ""
                for line in r:
                    s = line.decode("utf-8", "replace").strip()
                    if not s.startswith("data:"):
                        continue
                    payload = s[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        obj = json.loads(payload)
                    except Exception:
                        continue
                    last = payload
                    for key in ("usage", "timings", "timing"):
                        if obj.get(key):
                            acc[key if key != "timing" else "timings"] = obj[key]
                    for ch in obj.get("choices") or []:
                        if ch.get("finish_reason"):
                            acc["finish_reason"] = ch["finish_reason"]
                obj = json.loads(last) if last.startswith("{") else {}
                tim = acc.get("timings") or obj.get("timings") or {}
                res = dict(obj)
                res["usage"] = acc.get("usage") or obj.get("usage")
                if not res["usage"]:
                    res["stream_incomplete"] = True
                res["finish"] = acc.get("finish_reason")
                return tim, time.time() - t0, res
            obj = json.loads(r.read())
            return obj.get("timings") or {}, time.time() - t0, obj
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:180]
        except Exception:
            pass
        return {}, time.time() - t0, {"http_error": exc.code, "body": detail}
    except Exception as exc:
        return {}, time.time() - t0, {"conn_error": "%s: %s" % (exc.__class__.__name__, exc)}


def one_row(tim, res, wall, target):
    usage = res.get("usage") or {}
    row = {"target": target, "prompt": usage.get("prompt_tokens") or tim.get("prompt_n"),
           "cache": (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or tim.get("cache_n") or 0,
           "pp": round(tim.get("prompt_per_second") or 0, 1),
           "tg": round(tim.get("predicted_per_second") or 0, 1),
           "acc": round(100.0 * (tim.get("draft_n_accepted") or 0) / tim["draft_n"], 1) if tim.get("draft_n") else None,
           "vram": gib(vram_used()), "wall": round(wall, 1)}
    if "http_error" in res:
        row["err"] = "HTTP %s %s" % (res["http_error"], res["body"][:110])
    elif res.get("stream_incomplete"):
        row["err"] = "стрим без usage: сервер закрыл ответ раньше времени"
    if "conn_error" in res:
        row["err"] = res["conn_error"][:140]
    return row


def soak(steps=10, units=26, on=None):
    """Разные промпты подряд: сколько VRAM успеет наползти и жив ли движок."""
    log, peak = [], 0.0
    for i in range(steps):
        tim, wall, res = send(units, 120, salt=i * 13 + 5)
        row = one_row(tim, res, wall, units)
        log.append(row)
        peak = max(peak, vram_used())
        if on:
            on(row)
        if "err" in row:
            return log, peak, row["err"]
    return log, peak, None


def tokens_per_chunk(rows, units=26):
    """Сколько токенов даёт одна опора текста - по замеру, а не по моей оценке «~12».
    Без этого верхний шаг стресса вылезал за -c и llama.cpp честно отвечал 400."""
    got = [r["prompt"] / units for r in rows if r.get("prompt")]
    got.sort()
    return got[len(got) // 2] if got else 23.0


def stress(ctx_n, tpu, on=None):
    """Растущий контекст: доли от -c; генерация вписана так, чтобы запрос не вылезал
    за контекст (шаблон чата съедает ~350 токенов сверху)."""
    log, peak = [], 0.0
    for f, mt in ((0.30, 120), (0.55, 160), (0.80, 200), (0.90, 240)):
        target = int(ctx_n * f)
        mt = max(40, min(mt, ctx_n - target - 450))
        units = max(1, int(round(target / tpu)))
        tim, wall, res = send(units, mt, salt=991 + int(f * 100))
        row = one_row(tim, res, wall, target)
        log.append(row)
        peak = max(peak, vram_used())
        if on:
            on(row)
        if "err" in row:
            return log, peak, row["err"]
    # два параллельных клиента на одном слоте
    bad = []

    def second(k):
        t2, w2, r2 = send(int(round(ctx_n * 0.35 / tpu)), 120, salt=4242 + k, stream=True)
        row = one_row(t2, r2, w2, int(ctx_n * 0.35))
        log.append(row)
        if on:
            on(row)
        if row.get("err"):
            bad.append(row["err"])

    th = [threading.Thread(target=second, args=(k,)) for k in range(2)]
    for t in th:
        t.start()
    for t in th:
        t.join(900)
    return log, peak, bad[0] if bad else None


# ------------------------------------------------------------------ лог движка

def storm(ctx_n, tpu, on=None, clients=3):
    """Вечерний режим агента: один длинный контекст уже занят, и одновременно
    прилетают короткий запрос + стриминг. Именно на такой смеси движок и падал,
    поодиночке он держит всё.

    Отличие от stress: здесь не один размер, а разные формы батча - под каждую
    llama.cpp пересобирает CUDA-граф (в логе это graph reallocs), и пул графов
    растёт вверх скачками, которые выборка раз в секунду не видит.
    """
    log, peak, bad = [], vram_used(), []
    shapes = [(0.45, 200), (0.02, 60), (0.02, 400)][:clients]

    def client(i, f, mt):
        target = int(ctx_n * f)
        mt = max(40, min(mt, ctx_n - target - 450))
        tim, wall, res = send(max(1, int(round(target / tpu))), mt, salt=777 + i * 31, stream=True)
        row = one_row(tim, res, wall, target)
        row["client"] = i
        log.append(row)
        if on:
            on(row)
        if row.get("err"):
            bad.append("клиент %d: %s" % (i, row["err"]))

    th = [threading.Thread(target=client, args=(i, f, mt)) for i, (f, mt) in enumerate(shapes)]
    for t in th:
        t.start()
    for t in th:
        t.join(900)
    log.sort(key=lambda r: r.get("client", 0))
    return log, max([peak, vram_used()] + [r["vram"] * 1024 ** 3 for r in log if r.get("vram")]), (bad[0] if bad else None)


def last_reallocs():
    """Сколько раз движок пересобрал CUDA-графы за прогон - прямая метрика роста
    пула. В прогоне 20:xx у умершего B было 103, у живых 127-128: значит сам по себе
    рост не опасен, опасна память, которая под него не осталась."""
    try:
        text = re.sub(r"\x1b\[[0-9;]*m", "", open(LOG, encoding="utf-8", errors="replace").read())
    except Exception:
        return None
    vals = [int(m.group(1)) for m in re.finditer(r"graph reallocs\s*=\s*(\d+)", text)]
    return max(vals) if vals else None


def important_lines():
    try:
        text = open(LOG, encoding="utf-8", errors="replace").read()
    except Exception:
        return ""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    keep = [l for l in text.splitlines()
            if re.search(r"CUDA error|out of memory|adjusted|fit|KV buffer|offload|n_ctx|initializing", l, re.I)]
    return " || ".join(k[:170] for k in keep[-4:])


# ------------------------------------------------------------------- прогоны

def say(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def step_text(row):
    return ("prompt %s, pp %s, tg %s, VRAM %s, %.1f с%s"
            % (row.get("prompt"), row.get("pp"), row.get("tg"), row.get("vram"), row.get("wall") or 0,
               ("  ! " + row["err"][:150]) if row.get("err") else ""))


def save_log(tag):
    """Копия лога движка по кейсу - чтобы разобрать, на чём именно оборвалось."""
    dst = os.path.join(os.path.dirname(OUT), "fit-%s.log" % tag)
    try:
        with open(LOG, encoding="utf-8", errors="replace") as fh:
            text = re.sub(r"\x1b\[[0-9;]*m", "", fh.read())
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(text)
        return dst
    except Exception:
        return ""


def variant(over):
    """BASE, у которого подменены только перечисленные ручки памяти.

    Значение в over: строка - положить флаг с этим значением; None - голый флаг
    (-cmoe); False - флаг вообще убрать (-ncmoe 40 в вариантах с -cmoe уже не нужен).
    Порт и лог всегда свои (8092 и fitprobe.log), чтобы не толкаться с рабочим
    движком на 8082 и не перетирать server.log.
    """
    drop = set(over or {}) | {"--log-file", "--port"}
    out, skip = [], False
    for t in BASE:
        if skip:
            skip = False
            continue
        if t in drop:
            skip = t not in apply_fit.BARE
            continue
        out.append(t)
    out += ["--log-file", LOG, "--port", str(PORT), "--host", "127.0.0.1"]
    for k, v in (over or {}).items():
        if v is False:
            continue
        out.append(k)
        if v is not None:
            out.append(str(v))
    return out


def run_case(name, over=None, env=None):
    args = variant(over)
    drop_leftovers()                 # остаток прошлого прогона - не причина пропускать
    foreign = foreign_engine()
    if foreign and not FORCE:
        # VRAM одна на всех: рабочий движок держит ~5 ГиБ, и пробирочному их не
        # остаётся - прогоны кончаются CUDA OOM на init, и флаги тут ни при чём.
        say("пропуск: работает чужой llama-server (pid %s). На время подбора его нужно "
            "остановить (агент через Slate в эти минуты будет без модели), либо запустить "
            "пробирку с --force - тогда она погасит его сама." % foreign)
        return {"name": name, "over": over or {}, "env": env or {}, "skipped": "чужой движок pid %s" % foreign,
                "ready": False, "alive_after": False, "ctx": 0, "soak": [], "stress": [],
                "peak_gib": None, "crash": None, "log": "", "med_tg": None, "med_pp": None, "med_acc": None}
    if foreign:
        say("гашу чужой движок (pid %s) по --force" % foreign)
        subprocess.run(["taskkill", "/F", "/PID", str(foreign), "/T"], capture_output=True, timeout=60)
        kill_engines(mine=OWNED + [foreign])
    ctx_n = next((int(args[i + 1]) for i, a in enumerate(args) if a in ("-c", "--ctx-size")
                  and i + 1 < len(args)), 8192)
    if os.path.exists(LOG):
        try:
            os.remove(LOG)
        except Exception:
            pass
    out = {"name": name, "over": over or {}, "env": env or {}, "ctx": ctx_n, "ready": False,
           "soak": [], "stress": [], "storm": [], "fine": {}, "baseline_gib": None,
           "peak_gib": None, "crash": None, "log": "", "alive_after": False}
    say("старт: %s | подменено: %s | env: %s" % (name, over or "нет", env or {}))
    say("       команда: %s" % " ".join(args))
    proc = server(args, env)
    if proc is None:
        out["crash"] = "порт 8082 не освободился"
        return out
    try:
        out["ready"] = wait_ready()
        if not out["ready"]:
            out["crash"] = out["crash"] or "не поднялся за 300 с"
            out["log"] = important_lines()
            out["log_file"] = save_log(name.split()[0])
            return out
        say("готов, soak %s" % vram_text())
        # baseline - сколько GPU занято ВСЕГО, когда наш движок уже поднялся, но
        # запросов ещё не было: это веса + выделенный под контекст KV, а не «Windows».
        out["baseline_gib"] = gib(vram_used())
        say("       после загрузки, до запросов: %s ГиБ занято" % out["baseline_gib"])
        samp = Sampler().start()
        sl, spk, serr = soak(on=lambda r: say("  soak  %s" % step_text(r)))
        out["soak"] = sl
        out["tok_per_chunk"] = round(tokens_per_chunk(sl), 2)
        if serr:
            out["crash"] = "soak: " + serr
        st, stk, sterr = stress(ctx_n, out["tok_per_chunk"], on=lambda r: say("  step  %s" % step_text(r)))
        out["stress"] = st
        if sterr and not out["crash"]:
            out["crash"] = "stress: " + sterr
        sm_rows, sm_pk, smerr = storm(ctx_n, out["tok_per_chunk"], on=lambda r: say("  storm %s" % step_text(r)))
        out["storm"] = sm_rows
        if smerr and not out["crash"]:
            out["crash"] = "storm: " + smerr
        fine = samp.stop()
        out["fine"] = fine
        if fine.get("peak"):
            say("       тонко: пик %s ГиБ, p95 %s, выборок %s" % (fine["peak"], fine["p95"], fine["n"]))
        out["peak_gib"] = gib(max(spk, stk, sm_pk, fine.get("peak") or 0))
        time.sleep(2)
        out["alive_after"] = proc.poll() is None
        out["log"] = important_lines()
        out["reallocs"] = last_reallocs()
        out["fit_lines"] = [l for l in (out["log"].split(" || ") if out["log"] else [])
                            if re.search(r"fit|adjust", l, re.I)][:3]
        # движок мог умереть уже после того, как мы прочитали poll(): смотрим и на лог
        if "CUDA error" in (out["log"] or "") or "out of memory" in (out["log"] or "").lower():
            out["crash"] = (out["crash"] or "") + " | CUDA OOM в логе движка"
            out["alive_after"] = False
        out["log_file"] = save_log(name.split()[0])
        tg = [r["tg"] for r in sl + st if r.get("tg")]
        pp = [r["pp"] for r in st if r.get("pp")]
        acc = [r["acc"] for r in sl + st if r.get("acc")]
        out["best_tg"] = max(tg) if tg else None
        out["med_tg"] = sorted(tg)[len(tg) // 2] if tg else None
        out["med_pp"] = sorted(pp)[len(pp) // 2] if pp else None
        out["med_acc"] = sorted(acc)[len(acc) // 2] if acc else None
        say("итог: пик %s ГиБ, жив %s, tg %s, крах: %s"
            % (out["peak_gib"], out["alive_after"], out["med_tg"], out["crash"]))
        return out
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=20)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        kill_engines()


# третий элемент - переменные окружения: пул CUDA-графов живёт в env-флагах,
# в CLI их нет (в логе crash-сессии было "graph reallocs = 118" - это он и растит VRAM)
CANDS = [
    ("A как в bat (текущий)", {}, {}),
    ("B ctx 16384", {"-c": "16384"}, {}),
    ("C ctx 16384 + fit, запас 512MiB", {"-c": "16384", "-fit": "on", "-fitt": "512"}, {}),
    ("D ctx 12288 + кэш экспертов 256", {"-c": "12288", "--moe-cache-mib": "256"}, {}),
    ("E ctx 16384, все эксперты на CPU", {"-c": "16384", "-cmoe": None, "-ncmoe": False}, {}),
    ("F ctx 12288, mmap вместо none", {"-c": "12288", "--load-mode": "mmap"}, {}),
    ("G ctx 16384 без CUDA-графов", {"-c": "16384"}, {"GGML_CUDA_DISABLE_GRAPHS": "1"}),
    ("H ctx 16384, chunk пула графов 64MiB", {"-c": "16384"}, {"GGML_CUDA_GRAPH_CHUNK_SIZE": "64"}),
    ("I ctx 8192, без спекуляций", {"-c": "8192", "--spec-type": "none", "--spec-draft-n-max": False}, {}),
]


def report(rows):
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    lines = ["| кандидат | холост. ГиБ | пик ГиБ (тонко) | жив | decode медиана | prefill | acc MTP | шторм 3 клиента | крах |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        env = ", ".join("%s=%s" % kv for kv in sorted((r.get("env") or {}).items()))
        label = r["name"] + (" [%s]" % env if env else "")
        if r.get("skipped"):
            lines.append("| %s | - | - | пропущен | - | - | - | - | %s |" % (label, r["skipped"]))
            continue
        st = r.get("storm") or []
        st_txt = ("%d/%d ок" % (sum(1 for x in st if not x.get("err")), len(st))) if st else "-"
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            label, r.get("baseline_gib"), (r.get("fine") or {}).get("peak", r.get("peak_gib")),
            "да" if r["alive_after"] else "**НЕТ**",
            r.get("med_tg"), r.get("med_pp"), r.get("med_acc"), st_txt,
            (r.get("crash") or "")[:90].replace("|", "/")))
    lines.append("")
    for r in rows:
        envs = ", ".join("%s=%s" % kv for kv in sorted((r.get("env") or {}).items()))
        lines.append("**%s** — подменено: `%s`%s" % (
            r["name"], " ".join("%s=%s" % kv for kv in sorted((r.get("over") or {}).items())) or "нет",
            (" | env: " + envs) if envs else ""))
        for phase in ("soak", "stress", "storm"):
            for row in r.get(phase) or []:
                lines.append("  - %s: prompt %s, cache %s, pp %s, tg %s, acc %s, VRAM %s, %.1f с%s"
                             % (phase, row.get("prompt"), row.get("cache"), row.get("pp"), row.get("tg"),
                                row.get("acc"), row.get("vram"), row.get("wall"),
                                ("  ⚠ " + row["err"]) if row.get("err") else ""))
        if r.get("log"):
            lines.append("  - лог: " + r["log"][:400])
        lines.append("")
    with open(MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines[:len(rows) + 3]), flush=True)


def merge_rows(new_rows):
    """Свежие прогоны замещают такие же по имени, остальные остаются: иначе выборочный
    перепуск (B C H) стирал бы полную таблицу из девяти конфигов.

    Пропуск (чужой движок) НЕ затирать результат: в прошлый раз строка A с настоящим
    CUDA OOM исчезла из fit-results.json именно из-за записи «пропущен», и таблица
    начала врать, что про A ничего не известно.
    """
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        old = []
    by_name = {r["name"]: r for r in old}
    for r in new_rows:
        if r.get("skipped") and by_name.get(r["name"], {}).get("ready"):
            say("%s: пропуск этого раза перекрывает прошлый результат - оставляю старый" % r["name"])
            continue
        by_name[r["name"]] = r
    order = [n for n, _, _ in CANDS if n in by_name]
    return [by_name[n] for n in order]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = [a.lower() for a in args] or None      # можно несколько букв: B C H
    if not take_lock():
        print("пробирка уже запущена другим процессом (fitprobe.lock) - второй прогон "
              "затрёт результаты первого; дождись окончания или удали lock вручную")
        return 2
    try:
        drop_leftovers()
        if FORCE:
            say("режим --force: пробирка будет гасить любые llama-server, кроме своих")
        rows = []
        for name, over, env in CANDS:
            if only and not any(name.lower().startswith(o) for o in only):
                continue
            print("=== %s ===" % name, flush=True)
            r = run_case(name, over, env)
            rows.append(r)
            record(r)                                   # история: fit-history.jsonl
            print(json.dumps({k: r.get(k) for k in ("ready", "peak_gib", "alive_after", "crash",
                                                    "med_tg", "med_pp", "med_acc")},
                             ensure_ascii=False), flush=True)
            report(merge_rows(rows))
        return 0
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
