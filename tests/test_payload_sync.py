# tests/test_payload_sync.py
"""Drift guard: installer/payload ships the SAME code/web as the worktree (Task 6, A6/D9).

Регрессия: payload/monitor/web расходился с monitor/web (старый slate-dash.js с кнопками
движка), а install-core.ps1 ставит monitor/ ИЗ payload -> релиз возвращал сломанный UI.
Проверяем байт-в-байт (SHA256) только CODE/WEB/ASSETS; runtime-state (settings/state/
preset/api.key/logs/...) исключён с обеих сторон и никогда не валит тест.
Если installer/payload отсутствует (неполный checkout) - тест мягко пропускается.
"""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAY = ROOT / "installer" / "payload"
STAGE = ROOT / "installer" / "stage"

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
    "slate_components.py", "slate_update.py",
]


def _excluded(rel: Path) -> bool:
    if rel.name in EXCLUDE_NAMES:
        return True
    if rel.suffix.lower() in EXCLUDE_EXT or rel.name.endswith("-bak"):
        return True
    return any(part in EXCLUDE_DIRS for part in rel.parts[:-1])


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _files(base: Path) -> dict:
    out = {}
    for f in sorted(base.rglob("*")):
        if f.is_file():
            rel = f.relative_to(base)
            if not _excluded(rel):
                out[rel.as_posix()] = f
    return out


def test_payload_sync():
    if not PAY.is_dir():
        print("payload sync: installer/payload отсутствует, пропуск")
        return
    fails = []

    def same(a: Path, b: Path, label: str):
        if not a.is_file() or not b.is_file():
            fails.append(f"{label}: нет файла ({a.name if not a.is_file() else b.name})")
        elif _sha(a) != _sha(b):
            fails.append(f"{label}: дрейф {_sha(a)[:12]} != {_sha(b)[:12]}")

    # 1. llama-tray.py: корень == payload (== stage, если stage на месте)
    same(ROOT / "llama-tray.py", PAY / "llama-tray.py", "llama-tray.py (root vs payload)")
    if (STAGE / "llama-tray.py").is_file():
        same(ROOT / "llama-tray.py", STAGE / "llama-tray.py", "llama-tray.py (root vs stage)")

    # 2. monitor/web: полное зеркало в обе стороны (код/ассеты, включая шрифты)
    web_src = _files(ROOT / "monitor" / "web")
    web_pay = _files(PAY / "monitor" / "web")
    for rel in sorted(set(web_src) | set(web_pay)):
        if rel not in web_src:
            fails.append(f"web/{rel}: только в payload (лишний/устаревший файл)")
        elif rel not in web_pay:
            fails.append(f"web/{rel}: нет в payload")
        else:
            same(web_src[rel], web_pay[rel], f"web/{rel}")

    # 3. код monitor: каждый файл payload с worktree-аналогом обязан совпадать.
    #    Файлы только в payload (slate-run.bat) и dev-инструменты только в worktree - ок.
    mon_src = _files(ROOT / "monitor")
    for rel, pf in _files(PAY / "monitor").items():
        if rel.startswith("web/"):
            continue  # уже проверено выше
        src = mon_src.get(rel)
        if src is not None:
            same(src, pf, f"monitor/{rel}")

    # 4. рантайм-модули на месте (slate.py импортирует их; без них установка сломана)
    for name in REQUIRED_MONITOR:
        if not (PAY / "monitor" / name).is_file():
            fails.append(f"monitor/{name}: обязательный рантайм-модуль отсутствует в payload")

    # 5. runtime-state не должен быть закоммичен в payload/monitor
    for bad in EXCLUDE_NAMES:
        if (PAY / "monitor" / bad).exists():
            fails.append(f"monitor/{bad}: runtime-state закоммичен в payload")
    for d in ("__pycache__", "logs"):
        if (PAY / "monitor" / d).exists():
            fails.append(f"monitor/{d}/: мусорный каталог в payload")

    assert not fails, "payload drift:\n  " + "\n  ".join(fails)


if __name__ == "__main__":
    test_payload_sync()
    print("payload sync ok")
