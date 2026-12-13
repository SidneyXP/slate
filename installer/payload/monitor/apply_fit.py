"""apply-fit.py - применить результат подбора флагов к C:\\llama\\start-engine.bat.

Выбирает победителя из fit-results.json: только те кандидаты, где движок дожил до
конца soak+stress и в логе не было CUDA OOM; из них - с лучшей медианой decode.
Перед правкой делает backup start-engine.bat.<timestamp>, печатает что менялось, и
просит подтверждение (--yes для автоматики).

Команда движка в bat'е пересобирается так: берутся все текущие аргументы, из них
выбрасываются те, которые candidate задаёт сам (-ngl, -ncmoe, --moe-cache-mib, -c,
--spec-type, -fit...), добавляются его, и вычищаются заведомо мёртвые пары
(DEAD_PAIRS, напр. -ot per_layer_token_embd=CPU - таких тензоров в модели нет).
Так не теряются --model, -a, --metrics, --log-file и прочие хозяйственные флаги.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

BAT = r"C:\llama\start-engine.bat"
RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fit-results.json")

# флаги, которые кандидат переопределяет в bat
SWITCHES = ["-ngl", "--n-gpu-layers", "-ncmoe", "--n-cpu-moe", "-cmoe", "--cpu-moe",
            "-ncffn", "--n-cpu-ffn", "--moe-cache-mib", "-c", "--ctx-size",
            "--spec-type", "--spec-draft-n-max", "-fit", "--fit", "-fitt", "--fit-target",
            "-fitc", "--fit-ctx", "--load-mode", "--cache-type-k", "--cache-type-v"]


def load():
    with open(RESULTS, encoding="utf-8") as fh:
        return json.load(fh)


def has_reserve(r):
    """Есть ли у конфига ЯВНЫЙ запас под графы/KV - то, что отличает механическую
    защиту от «повезло не умереть». В прогоне 1 B (16384 без запаса) умер с
    CUDA OOM на 103-й пересборке CUDA-графа, а C (-fit on -fitt 512) пережил 127.
    Разница в медиане decode между ними при этом в пределах шума (±3 tok/s)."""
    over, env = r.get("over") or {}, r.get("env") or {}
    if any(k.lstrip("-").startswith("fit") for k in over):
        return True
    if any("GRAPH" in k or "GRAPHS" in k for k in env):
        return True
    return bool(over.get("--moe-cache-mib") or over.get("-mcm"))
    # -c сам по себе запасом не считаем: иначе «B = просто меньший контекст»
    # выглядел бы защищённым, а умерал именно он


def pick(rows, verbose=True):
    ok = [r for r in rows if r.get("alive_after") and not r.get("crash") and r.get("ready", True)]
    if not ok:
        ok = [r for r in rows if r.get("alive_after")]
    if not ok:
        return None
    top = max(r.get("med_tg") or 0 for r in ok)
    near = [r for r in ok if (r.get("med_tg") or 0) >= top - 1.5]   # в пределах шума
    safe = [r for r in near if has_reserve(r)] or near
    best = max(safe, key=lambda r: (r.get("med_tg") or 0, -(r.get("peak_gib") or 99)))
    if not best.get("storm"):
        print("   внимание: %s прогонялся без фазы storm (3 параллельных клиента) - "
              "устойчивость под смесью форм не подтверждена" % best["name"])
    if verbose:
        print("кандидатов с полным прогоном: %d, в пределах шума по decode: %d, "
              "с явным запасом: %d" % (len(ok), len(near), len([r for r in ok if has_reserve(r)])))
        for r in sorted(ok, key=lambda x: -(x.get("med_tg") or 0)):
            print("   %-40s tg %5s  pp %6s  пик %5s ГиБ  %s%s"
                  % (r["name"], r.get("med_tg"), r.get("med_pp"), r.get("peak_gib"),
                     ("крах: " + r["crash"][:52]) if r.get("crash") else "чисто",
                     "  [запас]" if has_reserve(r) else ""))
        if best not in [max(ok, key=lambda r: r.get("med_tg") or 0)]:
            print("   беру %s: быстрее других он не значимо, но у него явный запас"
                  % best["name"])
    return best



def split_cmd(text):
    """Строки bat'а, склеенные через ^, в один список токенов."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.lower().endswith(".exe") or "llama-server.exe" in s:
            joined = s
            j = i
            while joined.endswith("^"):
                j += 1
                joined = joined[:-1].strip() + " " + lines[j].strip()
            return lines, i, joined
    raise SystemExit("в %s не нашлась строка запуска llama-server" % BAT)


BARE = {"-cmoe", "--cpu-moe"}          # флаги без значения

# Флаги, которые в bat остались от прошлой жизни и не делают ничего. Проверяется
# парой «флаг + значение»: убирать -ot целиком нельзя, при другой модели он нужен.
#   -ot per_layer_token_embd=CPU - запись вида <имя>=CPU применима только к
#   тензорам с таким именем (per_layer_token_embd.* / ple_key / ple_value у
#   гибридных архитектур); если таких тензоров в модели нет, правило не
#   матчит ничего (видно по логу init: ни одной строки "offloaded by name").
DEAD_PAIRS = [("-ot", "per_layer_token_embd=CPU")]


def drop_dead(toks):
    kept, dropped = [], []
    i = 0
    while i < len(toks):
        flag = toks[i].strip('"')
        nxt = toks[i + 1].strip('"') if i + 1 < len(toks) else None
        hit = next(((f, v) for f, v in DEAD_PAIRS if f == flag and v == nxt), None)
        if hit:
            dropped.append(" ".join(hit))
            i += 2
            continue
        kept.append(toks[i])
        i += 1
    return kept, dropped


def over_args(over):
    """Список ['-c', '16384', '-cmoe', ...] из словаря подмен.

    Значение: строка - флаг с значением; None - голый флаг; False - флаг только убрать
    (например -ncmoe не нужен, когда включён -cmoe).
    """
    out = []
    for k, v in (over or {}).items():
        if v is False:
            continue
        out.append(k)
        if v is not None:
            out.append(str(v))
    return out


def best_args(best):
    """Кандидат из fit-results.json: новая схема хранит over/env, старая - готовую строку."""
    if best.get("over") is not None:
        return over_args(best["over"]), best.get("env") or {}
    return best.get("extra", "").split(), best.get("env") or {}


def rebuild(joined, extra):
    """Аргументы bat'а как есть, но те ручки, которые задаёт кандидат, заменяются.

    Важно: убираем только то, что кандидат реально переопределяет - иначе из bat
    пропадали нужные вещи (--load-mode, -ot и т.п.).
    """
    given = {t.split("=")[0] for t in extra if t.startswith("-") and not t.startswith('"')}
    toks = re.findall(r'"[^"]*"|\S+', joined)
    kept, skip_next = [], False
    for t in toks:
        if skip_next:
            skip_next = False
            continue
        bare = t.strip('"')
        if bare in given:
            skip_next = bare not in BARE
            continue
        kept.append(t)
    kept, dropped = drop_dead(kept)
    for d in dropped:
        print("   убираю мёртвый флаг: %s" % d)
    return " ".join(kept + list(extra))


def groups(joined):
    """Собираем флаги в группы «флаг + его значение», чтобы перенос не рвал -ngl 99."""
    toks, out, cur = joined.split(), [], ""
    i = 0
    while i < len(toks):
        t = toks[i]
        piece = (cur + " " + t).strip() if cur else t
        if t.startswith("-") and t not in BARE and i + 1 < len(toks) and not toks[i + 1].startswith("-"):
            cur = piece + " " + toks[i + 1]
            i += 2
        else:
            cur = piece
            i += 1
        if len(cur) > 84 or (i < len(toks) and len(cur) + len(toks[i]) > 96):
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def wrap(joined, indent):
    """Перенос длинной команды через ^ группами «флаг + значение», чтобы перенос не
    разрывал -ngl 99 пополам."""
    lines, cur = [], ""
    for g in groups(joined):
        piece = (cur + " " + g).strip()
        if cur and len(piece) > 92:
            lines.append(indent + cur + " ^")
            cur = g
        else:
            cur = piece
    lines.append(indent + cur)
    return "\n".join(lines)


def main(argv):
    yes = "--yes" in argv
    rows = load()
    best = pick(rows)
    if not best:
        print("применять нечего: ни один кандидат не дожил до конца")
        return 1
    extra, env = best_args(best)
    print("\nвыбран: %s\n   подмена: %s\n   env: %s" % (best["name"], " ".join(extra), env or {}))
    text = open(BAT, encoding="utf-8").read()
    lines, idx, joined = split_cmd(text)
    end = idx
    while lines[end].rstrip().endswith("^") and end + 1 < len(lines):
        end += 1
    new_joined = rebuild(joined, extra)
    indent = lines[idx][:len(lines[idx]) - len(lines[idx].lstrip())]
    envset = "".join("set %s=%s\n" % kv for kv in sorted((best.get("env") or {}).items()))
    body = wrap(new_joined, indent)
    new_text = "\n".join(lines[:idx] + ([""] if envset else []) +
                         [l.rstrip() for l in (envset + body).splitlines()] + lines[end + 1:]) + "\n"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = BAT + "." + stamp
    print("--- было:\n" + "\n".join(lines[idx:end + 1]).rstrip())
    print("--- станет:\n" + (envset or "") + body)
    print("--- backup: %s" % bak)
    if not yes:
        if input("применить? [y/N] ").strip().lower() not in ("y", "д"):
            print("отменено")
            return 0
    shutil.copy2(BAT, bak)
    open(BAT, "w", encoding="utf-8").write(new_text)
    print("записано %s" % BAT)
    print("перезапусти движок: powershell -File C:\\llama\\stack-up.ps1")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
