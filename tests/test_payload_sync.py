# tests/test_payload_sync.py
"""Drift guard: installer/payload ships the SAME committed code/web as monitor.

Регрессия: payload/monitor/web расходился с monitor/web (старый slate-dash.js с
кнопками движка), а install-core.ps1 ставит monitor/ ИЗ payload -> релиз
возвращал сломанный UI.

Сравниваем GIT-ОБЪЕКТЫ НА HEAD, а не рабочие файлы: в установленном дереве
monitor/slate-run.bat генерирует установщик, рядом лежит runtime-state, и эти
untracked-файлы не должны влиять на гард. Runtime-state проверяется по
содержимому HEAD и через git check-ignore, а не по наличию на диске.
Если это не git-репозиторий (или в HEAD нет payload) - тест мягко пропускается.
"""
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")

# runtime-state: никогда не копируется worktree -> payload и не сравнивается
EXCLUDE_NAMES = {
    "slate.settings.json", "slate.state.json", "model-settings.json",
    "provider.json", "models-preset.ini", "router-engine.bat", "api.key",
    "components-state.json", "update-backup.json",
}
EXCLUDE_EXT = {".out", ".log", ".err", ".pid", ".jsonl", ".bak"}
EXCLUDE_DIRS = {"__pycache__", "logs", "shots"}

# модули, которые slate.py/slate_setup.py импортируют в рантайме: обязаны быть в payload
REQUIRED_MONITOR = [
    "slate.py", "slate_catalog.py", "slate_settings.py",
    "slate_provider.py", "slate_setup.py", "slate_bench.py",
    "slate_components.py", "slate_update.py", "slate_engines.py",
]

# untracked runtime-state, который обязан оставаться вне индекса (git check-ignore)
IGNORED_RUNTIME = [
    "monitor/slate-run.bat", "monitor/slate.out", "monitor/slate.state.json",
    "monitor/slate.settings.json", "monitor/provider.json",
    "monitor/router-engine.bat", "monitor/__pycache__/x.pyc",
    "installer/payload/monitor/provider.json",
    "installer/payload/monitor/models-preset.ini",
    "installer/payload/monitor/router-engine.bat",
]


def _excluded(rel: Path) -> bool:
    if rel.name in EXCLUDE_NAMES:
        return True
    if rel.suffix.lower() in EXCLUDE_EXT or rel.name.endswith("-bak"):
        return True
    return any(part in EXCLUDE_DIRS for part in rel.parts[:-1])


def _git(*args):
    return subprocess.run([GIT, "-C", str(ROOT), *args],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _head_available() -> bool:
    if not GIT:
        return False
    cp = _git("rev-parse", "--is-inside-work-tree")
    if cp.returncode != 0 or cp.stdout.strip().lower() != "true":
        return False
    return _git("rev-parse", "--verify", "HEAD").returncode == 0


def _head_blobs() -> dict:
    """path -> blob OID для всех файлов HEAD (полное дерево, -z: без кавычек)."""
    cp = _git("ls-tree", "-r", "-z", "--full-tree", "HEAD")
    if cp.returncode != 0:
        raise RuntimeError(cp.stderr.strip() or "git ls-tree failed")
    out = {}
    for entry in cp.stdout.split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        _mode, kind, oid = meta.split()
        if kind == "blob":
            out[path] = oid
    return out


def _under(tree: dict, prefix: str) -> dict:
    n = len(prefix)
    return {p[n:]: oid for p, oid in tree.items() if p.startswith(prefix)}


def test_payload_sync():
    if not _head_available():
        print("payload sync: не git-репозиторий/нет HEAD, пропуск")
        return
    tree = _head_blobs()
    if not any(p.startswith("installer/payload/") for p in tree):
        print("payload sync: installer/payload отсутствует в HEAD, пропуск")
        return

    mon = _under(tree, "monitor/")
    pay = _under(tree, "installer/payload/monitor/")
    fails = []

    def same(a: str, b: str, label: str):
        if not a or not b:
            fails.append(f"{label}: нет файла в HEAD")
        elif a != b:
            fails.append(f"{label}: дрейф {a[:12]} != {b[:12]}")

    # 1. llama-tray.py: корень == payload
    same(tree.get("llama-tray.py"), tree.get("installer/payload/llama-tray.py"),
         "llama-tray.py (root vs payload)")

    # 2. monitor/web: полное зеркало в обе стороны (код/ассеты, включая шрифты)
    web_src = {rel: oid for rel, oid in mon.items()
               if rel.startswith("web/") and not _excluded(Path(rel))}
    web_pay = {rel: oid for rel, oid in pay.items()
               if rel.startswith("web/") and not _excluded(Path(rel))}
    for rel in sorted(set(web_src) | set(web_pay)):
        if rel not in web_src:
            fails.append(f"web/{rel}: только в payload (лишний/устаревший файл)")
        elif rel not in web_pay:
            fails.append(f"web/{rel}: нет в payload")
        else:
            same(web_src[rel], web_pay[rel], f"web/{rel}")

    # 3. код monitor: каждый tracked файл payload с worktree-аналогом обязан
    #    совпадать. Файлы только в payload (slate-run.bat) и dev-инструменты
    #    только в worktree - ок.
    for rel, oid in sorted(pay.items()):
        if rel.startswith("web/") or _excluded(Path(rel)):
            continue  # web уже проверен; runtime-state - ниже
        src = mon.get(rel)
        if src is not None:
            same(src, oid, f"monitor/{rel}")

    # 4. рантайм-модули на месте (slate.py импортирует их; без них установка сломана)
    for name in REQUIRED_MONITOR:
        if name not in pay:
            fails.append(f"monitor/{name}: обязательный рантайм-модуль отсутствует в payload")

    # 5. runtime-state не должен быть закоммичен в payload
    for rel in sorted(pay):
        if _excluded(Path(rel)):
            fails.append(f"monitor/{rel}: runtime-state закоммичен в payload")
    for d in ("__pycache__", "logs"):
        left = [rel for rel in pay if rel == d or rel.startswith(d + "/")]
        if left:
            fails.append(f"monitor/{d}/: мусорный каталог закоммичен в payload")

    # 6. runtime-state остаётся игнорируемым (проверка по правилам git, не по диску)
    for rel in IGNORED_RUNTIME:
        if _git("check-ignore", "--no-index", "-q", "--", rel).returncode != 0:
            fails.append(f"{rel}: runtime-state не игнорируется git")

    assert not fails, "payload drift:\n  " + "\n  ".join(fails)


if __name__ == "__main__":
    test_payload_sync()
    print("payload sync ok")