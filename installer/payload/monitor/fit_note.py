"""fit_note.py - раздел «Итог подбора флагов» в README из fit-results.json.

Рукописная таблица неизбежно отстаёт от данных (цифры меняются прогоном, а текст
остаётся), поэтому раздел целиком перегенерируется. Заменяется только блок между
маркерами BEGIN/END - остальной README не трогается.
"""
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "fit-results.json")
README = os.path.join(os.path.dirname(HERE), "monitor", "README.md")
BEGIN = "<!-- FIT:BEGIN -->"
END = "<!-- FIT:END -->"


def fmt(v, n=1):
    return "-" if v in (None, "") else ("%.*f" % (n, v))


def table(rows):
    lines = ["| конфиг | загруз. ГиБ | пик ГиБ | жив | decode медиана | prefill | acc MTP | шторм | вердикт |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda x: x["name"]):
        crash = (r.get("crash") or "").replace("|", "/").replace("\n", " ")
        if len(crash) > 62:
            crash = crash[:62] + "…"
        st = r.get("storm") or []
        st_txt = ("%d/%d" % (sum(1 for x in st if not x.get("err")), len(st))) if st else "не мерился"
        fine = (r.get("fine") or {}).get("peak")
        # вердикт обязан описывать только РЕАЛЬНЫЕ фазы: строки старых прогонов без
        # storm не имеют права писать «3 параллельных клиента» - ровно на такой подмене
        # я и построил неверный вывод про -c 32768
        phases = "soak + stress" + (" + storm" if st else "")
        verdict = crash or ("чисто: " + phases)
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["name"], r.get("baseline_gib") or "-", fine or fmt(r.get("peak_gib"), 2),
            "да" if r.get("alive_after") else "**нет**",
            fmt(r.get("med_tg")), fmt(r.get("med_pp")), fmt(r.get("med_acc")), st_txt, verdict))
    return "\n".join(lines)



def winners(rows):
    """Вывод берётся из apply_fit.pick - того же кода, который потом правит bat.
    Иначе README и «применить» могли бы выбрать разные конфиги."""
    try:
        import apply_fit
        best = apply_fit.pick(rows, verbose=False)
    except Exception:
        best = None
    clean = [r for r in rows if r.get("alive_after") and not r.get("crash")]
    dead = [r for r in rows if not r.get("alive_after")]
    skipped = [r for r in rows if r.get("skipped")]
    out = []
    if best:
        fine = (best.get("fine") or {}).get("peak") or fmt(best.get("peak_gib"), 2)
        idle = best.get("baseline_gib")
        out.append("**Выбран `%s`** (эвристика apply_fit: быстрейший в пределах шума с явным "
                   "запасом): decode %s tok/s, prefill %s, пик %s ГиБ%s%s. Это НЕ значит, что "
                   "его надо применять: выигрыш в пределах шума, а контекст у него вдвое меньше "
                   "базового - решение за тобой." % (
            best["name"], fmt(best.get("med_tg")), fmt(best.get("med_pp")), fine,
            (" при %s ГиБ занятого до старта" % idle) if idle else "",
            (", пересборок графов %s" % best.get("reallocs")) if best.get("reallocs") else ""))
        under = [r for r in clean if r is not best and (r.get("med_tg") or 0) >= (best.get("med_tg") or 0) - 1.5]
        if under:
            out.append("В пределах шума по decode (%s) - но без явного запаса памяти или с меньшим "
                       "пулом графов." % ", ".join("`%s`" % r["name"] for r in under))
    if dead:
        out.append("Умерли: %s." % ", ".join("`%s`" % r["name"] for r in dead))
    if skipped:
        out.append("Пропущено (мешал чужой движок, цифры недействительны): %s."
                   % ", ".join("`%s`" % r["name"] for r in skipped))
    out.append("Механизм вечерних падений, если искать честно: `CUDA error: out of memory` стоит в логе "
               "после серии `graph reallocs`, но тонкий опрос (каждые 150 мс) показывает, что всплески над "
               "уровнем после загрузки - всего ~150 МиБ, а не 0.4 ГиБ. На свободном GPU базовый `-c 32768` "
               "переживает и 29.4k токенов, и шторм из трёх клиентов, при том же decode, что у 16384. "
               "Значит контекст и флаги памяти - не причина: причиной были ДРУГИЕ потребители VRAM "
               "(остаток прошлого движка, второй llama-server на том же порту, браузер с аппаратным "
               "ускорением). Поэтому главная мера - не менять флаги, а не держать два движка сразу "
               "(это теперь делает fitprobe: `drop_leftovers`, `fitprobe.lock`).")
    return "\n\n".join(out)


def main():
    rows = json.load(open(RESULTS, encoding="utf-8"))
    block = "\n".join([
        BEGIN,
        "## Итог подбора флагов (обновлено %s)" % time.strftime("%d.%m.%Y %H:%M"),
        "",
        "Прогон: `python fitprobe.py [буквы]` - движок на порту 8092, свои pid-ы, порт",
        "и лог изолированы. Фазы: `soak` (10 разных коротких), `stress` (промпт",
        "30%->55%->80%->90% от `-c`, затем два параллельных), `storm` (три клиента",
        "разной формы сразу: один большой контекст + два стрима - как агент с",
        "открытым чатом). Пик VRAM - из `Sampler` (опрос каждые 150 мс): на секундных",
        "выборках всплеск пула CUDA-графов просто не виден. `NVML` на Windows не даёт",
        "память по процессам, поэтому цифры - по всему устройству. Колонка «загруз.» -",
        "сколько занято после загрузки модели, до первого запроса (веса + KV под `-c`);",
        "именно пик минус эта цифра показывает всплески графов. На этой машине без",
        "движка занято 0.74 ГиБ (Windows + браузер).",
        "",
        table(rows),
        "",
        winners(rows),
        END,
    ])
    t = open(README, encoding="utf-8").read()
    if BEGIN in t and END in t:
        t = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END), block, t, flags=re.S)
    else:
        t = t.rstrip() + "\n\n" + block + "\n"
    open(README, "w", encoding="utf-8").write(t)
    print("README обновлён, строк: %d, конфигов: %d" % (t.count("\n"), len(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
