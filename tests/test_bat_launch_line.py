# tests/test_bat_launch_line.py
"""bat: строкой запуска считается только реальный вызов llama-server (Task 4, A5/C4).

Регрессии:
- parse_bat/render_bat брали ПЕРВУЮ логическую строку с "llama-server", включая
  rem/echo/set: bat с шапкой `rem llama-server launch` разбирался в {}, а
  render_bat заменял КОММЕНТАРИЙ новой командой, оставляя старую -> два запуска.
- exe с пробелами (C:\\Program Files\\...) выводился без кавычек и ломал bat.
Реальные движки не запускаются: только текст bat.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate_settings as s  # noqa: E402

EXE = r"C:\tools\llama-server.exe"
SPACED_EXE = r"C:\Program Files\llama\bin\llama-server.exe"


def launch_lines(text):
    """Логические строки, чей exe-токен (первый, без кавычек) - llama-server(.exe)."""
    out = []
    for _s, _e, line in s._logical_lines(text):
        toks = s.tokenize(line)
        if toks and toks[0].lstrip("@").lower().endswith(("llama-server", "llama-server.exe")):
            out.append(line)
    return out


# 1. rem-шапка с "llama-server": parse берёт РЕАЛЬНУЮ команду, render меняет её,
#    комментарий нетронут, команда запуска ровно одна.
bat1 = ("@echo off\r\n"
        "rem llama-server launch\r\n"
        + EXE + " ^\r\n"
        "  --model C:\\data\\models\\m.gguf ^\r\n"
        "  --ctx-size 8192\r\n")
vals, unk = s.parse_bat(bat1)
assert vals.get("ctx_size") == "8192", vals
assert vals.get("model") == r"C:\data\models\m.gguf", vals
new = s.render_bat({"model": r"C:\data\models\m.gguf", "ctx_size": "16384"}, bat1)
assert new.splitlines()[1] == "rem llama-server launch", new
assert len(launch_lines(new)) == 1, new
assert "--ctx-size 16384" in new and "8192" not in new, new
vals2, _ = s.parse_bat(new)
assert vals2.get("ctx_size") == "16384", vals2
print("1 OK: rem-шапка не считается запуском, команда одна, комментарий сохранён")

# 2. echo/set с "llama-server" никогда не выбираются.
bat2 = ("@echo off\r\n"
        "echo llama-server starting\r\n"
        "set EXE=" + EXE + "\r\n"
        + EXE + " --port 8082\r\n")
vals, _ = s.parse_bat(bat2)
assert vals.get("port") == "8082", vals
new = s.render_bat({"port": "9090"}, bat2)
assert "echo llama-server starting" in new.splitlines(), new
assert ("set EXE=" + EXE) in new.splitlines(), new
assert len(launch_lines(new)) == 1, new
assert "--port 9090" in new and "8082" not in new, new
print("2 OK: echo/set не выбираются, заменяется только реальная команда")

# 3. Регистронезависимо, с @-префиксом и ::-комментариями; если запуска нет -
#    parse пустой, render ДОБАВЛЯЕТ команду, не трогая существующие строки.
bat3 = ("@echo off\r\n"
        "@REM llama-server launch\r\n"
        ":: llama-server old command\r\n"
        "@Echo llama-server\r\n"
        "SET EXE=llama-server.exe\r\n")
vals, unk = s.parse_bat(bat3)
assert vals == {} and unk == [], (vals, unk)
new = s.render_bat({"ctx_size": "4096"}, bat3)
for line in bat3.splitlines():
    assert line in new.splitlines(), (line, new)
assert len(launch_lines(new)) == 1, new
assert "--ctx-size 4096" in new, new
print("3 OK: @REM/@Echo/SET/:: пропускаются; без запуска команда добавляется, строки целы")

# 4. exe с пробелами: квотится в command_text и render_bat, quoted exe разбирается.
bat4 = '@echo off\r\n"%s" --port 8082\r\n' % SPACED_EXE
vals, _ = s.parse_bat(bat4)
assert vals.get("port") == "8082", vals
cmd = s.command_text({"port": "8082"}, exe=SPACED_EXE)
assert cmd.startswith('"%s"' % SPACED_EXE), cmd
new = s.render_bat({"port": "9090"}, bat4, exe=SPACED_EXE)
assert ('"%s"' % SPACED_EXE) in new, new
assert len(launch_lines(new)) == 1, new
vals2, _ = s.parse_bat(new)
assert vals2.get("port") == "9090", vals2
# exe без пробелов остаётся без кавычек (обратная совместимость)
assert s.command_text({"port": "8082"}, exe=EXE).startswith(EXE + " ")
print("4 OK: exe с пробелами квотится, quoted exe разбирается, без пробелов - без кавычек")

# 5. ANSI + CRLF round-trip через apply_bat: бэкап, кодек и комментарий целы.
# ANSI-кодовая страница зависит от локали машины: cp1251 на русской, cp1252 на
# en-US CI-раннере. Комментарий берём представимый в mbcs этой системы, иначе
# тест проверял бы конкретную кодовую страницу, а не сохранность ANSI-байтов.
def _ansi_ok(value):
    try:
        value.encode("mbcs")
        return True
    except UnicodeEncodeError:
        return False


ANSI_COMMENT = next(p for p in ("русский комментарий", "Grüße für ANSI",
                                "ASCII comment") if _ansi_ok(p))
tmp = tempfile.mkdtemp(prefix="slate-bat-launch-")
bat = os.path.join(tmp, "start-engine.bat")
orig = ("@echo off\r\n"
        "rem llama-server launch: " + ANSI_COMMENT + "\r\n"
        + EXE + " ^\r\n"
        "  -c 4096\r\n")
open(bat, "wb").write(orig.encode("mbcs"))
text, codec = s.read_bat_text(bat)
assert codec == "mbcs" and ANSI_COMMENT in text, (codec, text)
vals, _ = s.parse_bat(text)
assert vals.get("ctx_size") == "4096", vals
vals["ctx_size"] = "8192"
res = s.apply_bat(bat, vals, confirm=True)
raw = open(bat, "rb").read()
assert b"\r\n" in raw, "CRLF потерян"
assert ANSI_COMMENT.encode("mbcs") in raw, "ANSI-комментарий испорчен"
assert b"--ctx-size 8192" in raw and b"4096" not in raw, raw
assert res.get("backup") and os.path.isfile(res["backup"]), res
new_text, _ = s.read_bat_text(bat)
assert len(launch_lines(new_text)) == 1, new_text
print("5 OK: ANSI + CRLF + бэкап сохранены, запуск один")

print("BAT LAUNCH LINE TESTS OK")
