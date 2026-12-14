# tests/test_public_hygiene.py
"""Public-repo hygiene: runtime state stays out of git and out of the installer.

Task 11d regressions:
- monitor/slate.out (243 KB runtime log with personal paths) and
  monitor/bench-install.dir were tracked;
- .gitignore missed results/provider.json/OS junk;
- build-installer.ps1 copied provider.json, presets, router bat and bench
  results from the live monitor tree into the tracked payload.
"""
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")


def _git(*args):
    return subprocess.run([GIT, *args], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")


def test_gitignore_runtime_state():
    patterns = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pat in ("/monitor/slate.out", "*.out", "*.out.old", "*.dir", "*.err",
                "*.tmp", "/monitor/provider.json", "/monitor/fit-results.json",
                "/monitor/fit-results.md", "/monitor/fitprobe.lock",
                "/monitor/setup-bench-results-v2.md",
                "/installer/payload/monitor/provider.json",
                "/installer/payload/monitor/models-preset.ini",
                "/installer/payload/monitor/router-engine.bat",
                "/installer/payload/monitor/fit-results.json",
                "/installer/payload/monitor/fit-results.md",
                "/installer/payload/monitor/fitprobe.lock",
                "/installer/payload/monitor/setup-bench-results-v2.json",
                "/installer/payload/monitor/setup-bench-results-v2.md",
                "Thumbs.db", ".DS_Store"):
        assert pat in patterns, pat
    if not GIT:
        print("SKIP git check-ignore: git not found")
        return
    ignored = ["monitor/slate.out", "monitor/slate.out.old",
               "monitor/bench-install.dir", "monitor/provider.json",
               "monitor/fit-results.json", "monitor/fit-results.md",
               "monitor/fitprobe.lock", "monitor/setup-bench-results-v2.json",
               "monitor/setup-bench-results-v2.md",
               "installer/payload/monitor/provider.json",
               "installer/payload/monitor/models-preset.ini",
               "installer/payload/monitor/router-engine.bat",
               "monitor/slate.state.json", "monitor/components-state.json",
               "Thumbs.db", ".DS_Store"]
    for rel in ignored:
        res = _git("check-ignore", "--no-index", "-q", rel)
        assert res.returncode == 0, "не игнорируется: " + rel
    for rel in ("monitor/README.md", "monitor/slate.py",
                "installer/payload/monitor/slate.py",
                "installer/payload/monitor/web/app.js"):
        res = _git("check-ignore", "--no-index", "-q", rel)
        assert res.returncode != 0, "лишний ignore: " + rel


def test_runtime_artifacts_untracked():
    if not GIT:
        print("SKIP git ls-files: git not found")
        return
    tracked = set(_git("ls-files").stdout.splitlines())
    for bad in ("monitor/slate.out", "monitor/bench-install.dir"):
        assert bad not in tracked, "runtime-артефакт в индексе: " + bad


def test_internal_docs_and_stage_untracked():
    patterns = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pat in ("/docs/superpowers/", "/installer/docs/", "/installer/stage/"):
        assert pat in patterns, pat
    if not GIT:
        print("SKIP internal docs: git not found")
        return
    tracked = _git("ls-files").stdout.replace("\\", "/").splitlines()
    for prefix in ("docs/superpowers/", "installer/docs/", "installer/stage/"):
        left = [p for p in tracked if p.startswith(prefix)]
        assert not left, "внутренние файлы в индексе: " + ", ".join(left)
    for rel in ("docs/superpowers/plans/x.md", "installer/docs/x.md",
                "installer/stage/README.md"):
        res = _git("check-ignore", "--no-index", "-q", rel)
        assert res.returncode == 0, "не игнорируется: " + rel
    # shipped payload stays tracked (drift guard relies on it)
    assert "installer/payload/monitor/slate.py" in tracked


def test_no_personal_paths_in_tests_or_tracked_files():
    # Собираем иглу динамически, чтобы guard-тест не находил сам себя.
    personal = b"Users" + b"\\" + b"Sidne"
    for p in sorted((ROOT / "tests").glob("*.py")):
        assert personal not in p.read_bytes(), "личный путь в тесте: " + p.name
        assert b"C:" + b"\\" + b"llama" not in p.read_bytes(), \
            "жёсткий C:\\llama в тесте: " + p.name
    if not GIT:
        print("SKIP tracked personal-path scan: git not found")
        return
    bad = []
    for rel in _git("ls-files", "-z").stdout.split("\0"):
        if not rel:
            continue
        f = ROOT / rel
        try:
            data = f.read_bytes()
        except OSError:
            continue
        if personal in data:
            bad.append(rel)
    assert not bad, "личные пути в индексе: " + ", ".join(bad)


def test_purge_prep_is_documented_and_safe_by_default():
    script = (ROOT / "scripts/purge-history.ps1").read_text(encoding="utf-8")
    doc = (ROOT / "docs/HISTORY-PURGE.md").read_text(encoding="utf-8")
    assert "PREPARE ONLY" in script
    assert "--invert-paths" in script
    assert "monitor/slate.out" in script and "monitor/bench-install.dir" in script
    for ext in ("docs/superpowers", "installer/docs", "installer/stage"):
        assert ext in script, "purge scope missing " + ext
    # First -Execute run failed: the payload mirror artifact was not in the path
    # list, so rev-list --objects still found it in history.
    payload_bench = "installer/payload/monitor/bench-install.dir"
    assert payload_bench in script, "purge scope missing payload bench artifact"
    assert payload_bench in doc, "runbook missing payload bench artifact"
    # Deleting paths cannot scrub old revisions of tests: the audited path must be
    # replaced in every blob via a runtime-written literal replace-text file.
    assert "--replace-text" in script, "replace-text must scrub all blobs"
    assert "--replace-text" in doc, "runbook must document replace-text"
    assert "'literal:'" in script, "replace rule must be literal (no regex escapes)"
    assert "[System.IO.File]::WriteAllText" in script, \
        "replace-text file must be written at run time"
    assert "[System.Text.Encoding]::ASCII" in script, \
        "replace-text file must be ASCII"
    # Verification must check the needle in every ref, not only in path history.
    assert "grep -c" in script, "verification must git grep the needle per ref"
    assert "grep -c" in doc, "runbook must document per-ref grep check"
    assert "$Push -and -not $Yes" in script, "force-push должен требовать -Yes"
    assert "DRY RUN" in script
    assert "PREP ONLY" in doc and "force-push" in doc.lower()
    assert "scripts/purge-history.ps1" in doc


def test_build_installer_excludes_local_state():
    ps = (ROOT / "installer/build-installer.ps1").read_text(encoding="utf-8")
    assert "Test-ExcludedName" in ps
    for name in ("provider.json", "models-preset.ini", "slate.state.json",
                 "router-engine.bat", "components-state.json", "update-backup.json",
                 "fit-*", "setup-bench-*", "*.jsonl", "*.out", "*.out.old",
                 "*.dir", "*.err", "*.tmp", "*.log", "Thumbs.db", ".DS_Store"):
        assert name in ps, "build-installer не исключает: " + name
    # logs directory must not be mirrored either
    assert "'logs'" in ps


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("PUBLIC HYGIENE OK")