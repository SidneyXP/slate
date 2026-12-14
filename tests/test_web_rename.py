# tests/test_web_rename.py
"""Slate has no upstream identifiers left; browser storage migrates once.

Covers Task 11c:
- CSS variables are --slate-*, not --basalt-*;
- sessionStorage keys are slate.key / slate.tab3;
- old keys may appear only in web/slate-storage.js (one-time migration);
- the word "basalt" survives only as legal attribution (NOTICE, one README
  line, the about dialog link and the legacy storage keys);
- the migration helper really moves old values under the new names.
"""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
SKIP_DIRS = {".git", ".superpowers", ".worktrees", "__pycache__",
             "stage", "logs", ".pytest_cache"}
TEXT_SUFFIXES = {".py", ".js", ".css", ".html", ".md", ".json", ".ps1", ".bat",
                 ".tpl", ".txt", ".iss", ".yml", ".svg", ".ini"}


def _tracked_names():
    """Только git-tracked файлы: untracked runtime/внутренние доки не сканируем."""
    if not GIT:
        print("SKIP basalt scan: git not found")
        return None
    cp = subprocess.run([GIT, "-C", str(ROOT), "ls-files", "-z"],
                        capture_output=True)
    if cp.returncode != 0:
        print("SKIP basalt scan: not a git repository")
        return None
    names = []
    for raw in cp.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        if any(part in SKIP_DIRS for part in rel.split("/")):
            continue
        names.append(rel)
    return names


def _text_files():
    names = _tracked_names()
    if names is None:
        return None
    files = []
    for rel in names:
        p = ROOT / rel
        if not p.is_file():
            continue
        if p.suffix.lower() not in TEXT_SUFFIXES and rel not in ("NOTICE", "LICENSE"):
            continue
        try:
            files.append((p, rel, p.read_text(encoding="utf-8-sig")))
        except UnicodeDecodeError:
            continue
    return files


def _allowed(rel, line):
    low = line.lower()
    if rel == "NOTICE" or rel == "tests/test_web_rename.py":
        return True
    if rel.endswith("README.md") and "basalt" in low and "notice" in low:
        return True
    if rel.endswith("web/app.js") and ("jesdga95/basalt" in line
                                      or "basalt (mit)" in low):
        return True
    if rel.endswith("web/slate-storage.js") and re.search(
            r'"basalt\.(key|tab3)"', line):
        return True
    return False


def test_only_legal_basalt_left():
    files = _text_files()
    if files is None:
        return
    scanned = {rel for _p, rel, _text in files}
    # сканирование не должно схлопнуться: эти tracked-файлы обязаны попасть в скан
    for must in ("monitor/web/app.js", "monitor/web/app.css", "README.md", "NOTICE"):
        assert must in scanned, "tracked-скан потерял " + must
    bad = []
    for p, rel, text in files:
        for no, line in enumerate(text.splitlines(), 1):
            if "basalt" in line.lower() and not _allowed(rel, line):
                bad.append(f"{rel}:{no}: {line.strip()[:120]}")
    assert not bad, "upstream name outside NOTICE/about/migration:\n  " + "\n  ".join(bad)


def test_css_vars_renamed():
    files = _text_files()
    if files is None:
        return
    bad = []
    for p, rel, text in files:
        if "/web/" in "/" + rel and "--basalt-" in text.lower():
            bad.append(rel)
    assert not bad, "старые CSS-переменные: " + ", ".join(bad)
    app_css = (ROOT / "monitor/web/app.css").read_text(encoding="utf-8")
    assert "--slate-950" in app_css and "var(--slate-950)" in app_css


def test_storage_keys_and_migration_code():
    app_js = (ROOT / "monitor/web/app.js").read_text(encoding="utf-8")
    mon_js = (ROOT / "monitor/web/monitor.js").read_text(encoding="utf-8")
    assert 'storeGet("slate.key")' in app_js
    assert 'storeSet("slate.key"' in app_js
    assert 'storeGet("slate.tab3")' in app_js
    assert 'storeSet("slate.tab3"' in app_js
    assert 'slateStoreGet("slate.key")' in mon_js
    assert 'slateStoreSet("slate.key"' in mon_js
    assert "basalt.key" not in app_js and "basalt.tab3" not in app_js
    assert "basalt.key" not in mon_js
    storage = (ROOT / "monitor/web/slate-storage.js").read_text(encoding="utf-8")
    assert '"basalt.key"' in storage and '"basalt.tab3"' in storage
    for rel, anchor in (("monitor/web/index.html", "web/app.js"),
                        ("monitor/web/monitor.html", "web/monitor.js")):
        html = (ROOT / rel).read_text(encoding="utf-8-sig")
        assert html.index("web/slate-storage.js") < html.index(anchor), rel
    # payload ships the same helper
    assert (ROOT / "installer/payload/monitor/web/slate-storage.js").is_file()


def test_storage_migration_behavior():
    node = shutil.which("node")
    if not node:
        print("SKIP storage migration: node not found")
        return
    source = (ROOT / "monitor/web/slate-storage.js").read_text(encoding="utf-8")
    harness = """
const store = Object.create(null);
globalThis.sessionStorage = {
  getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
  setItem(k, v) { store[k] = String(v); },
};
""" + source + """
function eq(got, want, msg) {
  if (got !== want) throw new Error(msg + ": " + JSON.stringify(got) + " != " + JSON.stringify(want));
}
eq(slateStoreGet("slate.key"), null, "empty read");
store["basalt.key"] = "old-key";
eq(slateStoreGet("slate.key"), "old-key", "legacy api key read");
eq(store["slate.key"], "old-key", "legacy api key re-stored");
store["slate.key"] = "new-key";
store["basalt.key"] = "stale-key";
eq(slateStoreGet("slate.key"), "new-key", "new value wins");
store["slate.key"] = "";
eq(slateStoreGet("slate.key"), "", "empty string is a value");
delete store["slate.tab3"];
store["basalt.tab3"] = "tools";
eq(slateStoreGet("slate.tab3"), "tools", "legacy tab read");
eq(store["slate.tab3"], "tools", "legacy tab re-stored");
slateStoreSet("slate.key", "set-key");
eq(store["slate.key"], "set-key", "set helper");
console.log("MIGRATION OK");
"""
    with tempfile.TemporaryDirectory(prefix="slate-storage-test-") as tmp:
        js = Path(tmp) / "migration.js"
        js.write_text(harness, encoding="utf-8")
        res = subprocess.run([node, str(js)], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        assert res.returncode == 0, res.stdout + res.stderr
        assert "MIGRATION OK" in res.stdout, res.stdout + res.stderr


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("WEB RENAME OK")