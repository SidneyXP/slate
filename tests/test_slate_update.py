# tests/test_slate_update.py
"""Task 10: самообновление Slate (git/zip + detached-апдейтер + откат).

Без реального перезапуска/убийства процессов, сети и скачиваний:
- тип установки (.git-каталог И .git-файл worktree -> git, иначе zip);
- git-проверка и обновление: ls-remote/fetch/rev-list, отказ при dirty/diverged,
  fast-forward merge и backup-SHA;
- zip: релиз/теги/«релизов нет», staging overlay по белому списку (только код и
  ассеты), бэкап и восстановление;
- detached-апдейтер: ожидание pid+порт, таймаут без убийства, применение stage,
  swap runtime/python.new, перезапуск с argv из JSON, restore-on-error;
- оркестрация: один job за раз, 409 load_model «панель перезапускается»;
- откат git reset --hard и восстановление zip-бэкапа;
- структурные: роуты, UI-id/i18n, drift guard payload.
"""
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_components as components  # noqa: E402
import slate_update  # noqa: E402
import slate  # noqa: E402


# ---------------------------------------------------------------- утилиты

def _tree(base, files):
    for rel, data in files.items():
        path = Path(base, *rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _fake_git(replies):
    """Фейковый git: списки аргументов -> (rc, stdout)."""
    calls = []

    def fake(args, home=None, timeout=30):
        key = " ".join(str(a) for a in args)
        calls.append(key)
        for prefix, value in replies.items():
            if key == prefix or key.startswith(prefix + " ") or key.startswith(prefix):
                return value
        raise AssertionError("неожиданный git: " + key)

    fake.calls = calls
    return fake


# ---------------------------------------------------------------- 10a: тип установки

def test_install_type_detects_git_dir_file_and_zip():
    with tempfile.TemporaryDirectory(prefix="slate-upd-type-") as tmp:
        home = Path(tmp)
        assert components.install_type(home=tmp) == "zip"
        (home / ".git").mkdir()
        assert components.install_type(home=tmp) == "git"
    with tempfile.TemporaryDirectory(prefix="slate-upd-type-file-") as tmp:
        (Path(tmp) / ".git").write_text("gitdir: C:/llama/.git/worktrees/x\n", encoding="utf-8")
        assert components.install_type(home=tmp) == "git"


# ---------------------------------------------------------------- 10b: git-проверка

GIT_CHECK = {
    "rev-parse --abbrev-ref HEAD": (0, "main\n"),
    "rev-parse HEAD": (0, "a" * 40 + "\n"),
    "status --porcelain": (0, ""),
    "ls-remote origin refs/heads/main": (0, "b" * 40 + "\trefs/heads/main\n"),
    "fetch --quiet origin main": (0, ""),
    "rev-list --left-right --count HEAD...origin/main": (0, "0\t3\n"),
}


def test_git_check_parses_ahead_behind_and_dirty():
    fake = _fake_git(GIT_CHECK)
    orig = components._git
    components._git = fake
    try:
        got = components.slate_check_git(home=str(ROOT))
    finally:
        components._git = orig
    assert got["mode"] == "git", got
    assert got["branch"] == "main", got
    assert got["behind"] == 3 and got["ahead"] == 0, got
    assert got["dirty"] is False, got
    assert got["installed"].startswith("aaaa"), got
    assert got["remote"].startswith("bbbb"), got
    assert got["status"] == "update-available", got
    assert got["version"] == "bbbbbbb", got

    dirty = dict(GIT_CHECK)
    dirty["status --porcelain"] = (0, " M monitor/slate.py\n")
    fake = _fake_git(dirty)
    components._git = fake
    try:
        got = components.slate_check_git(home=str(ROOT))
    finally:
        components._git = orig
    assert got["dirty"] is True, got
    assert got["status"] == "dirty", got
    assert "незакоммиченные" in got["warning"], got


def test_git_check_diverged_and_detached():
    diverged = dict(GIT_CHECK)
    diverged["rev-list --left-right --count HEAD...origin/main"] = (0, "1\t2\n")
    orig = components._git
    components._git = _fake_git(diverged)
    try:
        got = components.slate_check_git(home=str(ROOT))
    finally:
        components._git = orig
    assert got["status"] == "diverged", got
    assert got["ahead"] == 1 and got["behind"] == 2, got

    detached = dict(GIT_CHECK)
    detached["rev-parse --abbrev-ref HEAD"] = (0, "HEAD\n")
    components._git = _fake_git(detached)
    try:
        got = components.slate_check_git(home=str(ROOT))
    finally:
        components._git = orig
    assert got["status"] == "unknown", got
    assert "ветку" in got["error"], got


def test_git_check_reports_git_failure_gracefully():
    orig = components._git
    components._git = lambda args, home=None, timeout=30: (-1, "fatal: not a git repository\n")
    try:
        got = components.slate_check_git(home=str(ROOT))
    finally:
        components._git = orig
    assert got["status"] == "unknown", got
    assert got["error"], got


# ---------------------------------------------------------------- 10b: zip-проверка

def test_zip_check_release_tags_and_unknown():
    rel = {"tag_name": "v1.2.0",
           "zipball_url": "https://api.github.com/repos/SidneyXP/slate/zipball/v1.2.0"}
    tags = [{"name": "v1.1.0", "zipball_url": "https://api.github.com/repos/SidneyXP/slate/zipball/v1.1.0"}]
    orig = components._get_json_soft
    calls = []

    def soft(url):
        calls.append(url)
        if "releases/latest" in url:
            return rel
        if url.endswith("/tags"):
            return tags
        raise AssertionError("неожиданный URL: " + url)

    components._get_json_soft = soft
    try:
        got = components.slate_check_zip(home=str(ROOT))
        assert got["status"] == "update-available", got
        assert got["version"] == "1.2.0", got
        assert got["zipball"].endswith("/v1.2.0"), got

        components._get_json_soft = lambda url: None
        none = components.slate_check_zip(home=str(ROOT))
        assert none["status"] == "unknown", none
        assert "релизов нет" in none["error"], none

        def soft_tags(url):
            if "releases/latest" in url:
                return None
            return tags

        components._get_json_soft = soft_tags
        only_tags = components.slate_check_zip(home=str(ROOT))
        assert only_tags["version"] == "1.1.0", only_tags
        assert only_tags["zipball"].endswith("/v1.1.0"), only_tags
    finally:
        components._get_json_soft = orig


# ---------------------------------------------------------------- 10e: whitelist/stage

SRC_FILES = {
    "monitor/slate.py": "print('new')\n",
    "monitor/slate_update.py": "print('upd')\n",
    "monitor/web/app.js": "console.log(1)\n",
    "monitor/web/fonts/inter.woff2": "font-bytes",
    "llama-tray.py": "tray\n",
    "llama-tray.vbs": "vbs\n",
    "llama-tray.ico": "ico",
    # runtime-state и мусор: в stage попасть не должны
    "monitor/slate.settings.json": "{}",
    "monitor/slate.state.json": "{}",
    "monitor/components-state.json": "{}",
    "monitor/update-backup.json": "{}",
    "monitor/__pycache__/slate.cpython-313.pyc": "x",
    "logs/server.log": "log",
    "runtime/python/python.exe": "exe",
    "installer/payload/monitor/slate.py": "payload",
    "installer/pins.json": "{}",
    "README.md": "readme",
    ".gitignore": "x",
}


def test_stage_overlay_whitelist_only_code_and_assets():
    with tempfile.TemporaryDirectory(prefix="slate-upd-stage-") as tmp:
        home = Path(tmp) / "home"
        src = Path(tmp) / "src"
        _tree(src, SRC_FILES)
        home.mkdir()
        stage = home / "monitor" / ".update-stage"
        got = slate_update.stage_overlay(src, stage, home, meta={"tag": "1.2.0"})
        assert sorted(got["files"]) == sorted([
            "llama-tray.ico", "llama-tray.py", "llama-tray.vbs",
            "monitor/slate.py", "monitor/slate_update.py",
            "monitor/web/app.js", "monitor/web/fonts/inter.woff2",
        ]), got["files"]
        assert not (stage / "monitor" / "slate.settings.json").exists()
        assert not (stage / "logs").exists()
        manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["tag"] == "1.2.0", manifest
        assert len(manifest["files"]) == len(got["files"]), manifest


def test_stage_overlay_accepts_github_zipball_root_and_rejects_foreign_archive():
    with tempfile.TemporaryDirectory(prefix="slate-upd-root-") as tmp:
        home = Path(tmp) / "home"
        wrap = Path(tmp) / "src" / "SidneyXP-slate-abc1234"
        _tree(wrap, {"monitor/slate.py": "x", "monitor/web/a.css": "a"})
        home.mkdir()
        root = slate_update.find_repo_root(Path(tmp) / "src")
        assert Path(root) == wrap, root
        got = slate_update.stage_overlay(Path(tmp) / "src", home / ".stage", home)
        assert len(got["files"]) == 2, got
        foreign = Path(tmp) / "foreign"
        _tree(foreign, {"README.md": "x"})
        try:
            slate_update.find_repo_root(foreign)
        except RuntimeError as exc:
            assert "slate.py" in str(exc), exc
        else:
            raise AssertionError("посторонний архив должен отвергаться")


def test_apply_stage_backs_up_and_restore_recovers():
    with tempfile.TemporaryDirectory(prefix="slate-upd-apply-") as tmp:
        home = Path(tmp) / "home"
        _tree(home, {"monitor/slate.py": "old\n", "monitor/web/keep.txt": "keep"})
        src = Path(tmp) / "src"
        _tree(src, {"monitor/slate.py": "new\n", "monitor/web/new.js": "js"})
        stage = home / "monitor" / ".update-stage"
        slate_update.stage_overlay(src, stage, home, meta={"tag": "1.2.0"})
        backup = home / "monitor" / ".update-backup-1"
        n = slate_update.apply_stage(home, stage, backup)
        assert n == 2, n
        assert (home / "monitor" / "slate.py").read_text(encoding="utf-8") == "new\n"
        assert (home / "monitor" / "web" / "new.js").is_file()
        assert (backup / "monitor" / "slate.py").read_text(encoding="utf-8") == "old\n"
        assert (home / "monitor" / "web" / "keep.txt").read_text(encoding="utf-8") == "keep"
        rec = json.loads((home / "monitor" / "update-backup.json").read_text(encoding="utf-8"))
        assert rec["mode"] == "zip" and rec["dir"] == ".update-backup-1", rec
        assert rec["tag"] == "1.2.0", rec

        restored = slate_update.restore_backup(home, backup)
        assert restored == 1, restored
        assert (home / "monitor" / "slate.py").read_text(encoding="utf-8") == "old\n"
        assert not (home / "monitor" / "web" / "new.js").exists()
        assert (home / "monitor" / "web" / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_apply_stage_rejects_manifest_outside_whitelist():
    with tempfile.TemporaryDirectory(prefix="slate-upd-bad-") as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        stage = home / "monitor" / ".update-stage"
        stage.mkdir(parents=True)
        evil = stage / "monitor" / "slate.settings.json"
        evil.parent.mkdir(parents=True, exist_ok=True)
        evil.write_text("{}", encoding="utf-8")
        manifest = {"tag": "", "files": [{"path": "monitor/slate.settings.json",
                                          "sha256": slate_update.sha256_file(evil)}]}
        (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        try:
            slate_update.apply_stage(home, stage, home / ".b")
        except RuntimeError as exc:
            assert "белого списка" in str(exc), exc
        else:
            raise AssertionError("runtime-state не должен применяться")


# ---------------------------------------------------------------- 10e: ожидание/swap/relaunch

def test_wait_exit_nonexistent_pid_is_immediate():
    started = time.time()
    ok = slate_update.wait_slate_exit(999999999, 0, timeout=5.0, poll=0.05)
    assert ok is True
    assert time.time() - started < 2.0


def test_wait_exit_timeout_reports_without_killing():
    started = time.time()
    ok = slate_update.wait_slate_exit(123, 8090, timeout=0.15, poll=0.02,
                                      alive=lambda pid: True, free=lambda port: False)
    assert ok is False
    assert 0.1 <= time.time() - started < 2.0
    src = (ROOT / "monitor" / "slate_update.py").read_text(encoding="utf-8")
    assert "OpenProcess" in src, "на Windows liveness — только через OpenProcess"
    assert "TerminateProcess" not in src and "taskkill" not in src.lower(), \
        "апдейтер не должен убивать процессы"
    assert slate_update.pid_alive(os.getpid()) is True
    assert slate_update.pid_alive(999999999) is False


def test_swap_python_applies_and_restores_on_error():
    with tempfile.TemporaryDirectory(prefix="slate-upd-py-") as tmp:
        home = Path(tmp)
        _tree(home, {"runtime/python/python.exe": "old", "runtime/python.new/python.exe": "new"})
        got = slate_update.swap_python(home)
        assert got["applied"] is True, got
        assert (home / "runtime" / "python" / "python.exe").read_text(encoding="utf-8") == "new"
        backup = Path(got["backup"])
        assert (backup / "python.exe").read_text(encoding="utf-8") == "old"
        assert not (home / "runtime" / "python.new").exists()

    with tempfile.TemporaryDirectory(prefix="slate-upd-pyerr-") as tmp:
        home = Path(tmp)
        _tree(home, {"runtime/python/python.exe": "old", "runtime/python.new/python.exe": "new"})
        calls = {"n": 0}
        real_move = slate_update.shutil.move

        def broken_move(src, dst, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:                 # перемещение python.new -> python
                raise OSError("file busy")
            return real_move(src, dst, *args, **kwargs)

        try:
            slate_update.swap_python(home, mover=broken_move)
        except OSError as exc:
            assert "busy" in str(exc), exc
        else:
            raise AssertionError("ошибка swap должна пробрасываться")
        assert (home / "runtime" / "python" / "python.exe").read_text(encoding="utf-8") == "old"


def test_argv_json_roundtrip_and_relaunch_command():
    with tempfile.TemporaryDirectory(prefix="slate-upd-argv-") as tmp:
        home = Path(tmp)
        _tree(home, {"monitor/slate.py": "print('slate')\n"})
        path = components.write_update_argv(home, ["--port", "8099",
                                                   "--upstream", "127.0.0.1:8082"],
                                            python=r"C:\py\python.exe", port=8099, pid=42)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        assert data["argv"] == ["--port", "8099", "--upstream", "127.0.0.1:8082"], data
        assert slate_update.load_argv(path) == data["argv"]

        calls = []

        def fake_popen(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return type("P", (), {"pid": 777})()

        proc = slate_update.relaunch_slate(r"C:\py\python.exe", home, path, popen=fake_popen)
        assert proc.pid == 777
        cmd, kwargs = calls[0]
        assert cmd == [r"C:\py\python.exe", str(home / "monitor" / "slate.py"),
                       "--port", "8099", "--upstream", "127.0.0.1:8082"], cmd
        assert Path(kwargs["cwd"]) == home / "monitor", kwargs
        assert kwargs["creationflags"] & slate_update.CREATE_NO_WINDOW, kwargs
        assert kwargs["stdout"] is not None and kwargs["stderr"] == slate_update.subprocess.STDOUT
        assert Path(kwargs["stdout"].name) == home / "logs" / "slate.out"


def test_run_updater_git_mode_waits_and_relaunches():
    with tempfile.TemporaryDirectory(prefix="slate-upd-run-") as tmp:
        home = Path(tmp)
        _tree(home, {"monitor/slate.py": "x"})
        argv = components.write_update_argv(home, ["--port", "8099"], python=sys.executable)
        seen = {}
        orig = (slate_update.wait_slate_exit, slate_update.relaunch_slate, slate_update.apply_stage)
        slate_update.wait_slate_exit = lambda *a, **k: True
        slate_update.apply_stage = lambda *a, **k: (_ for _ in ()).throw(AssertionError("не должно быть apply"))
        slate_update.relaunch_slate = lambda py, h, p, **k: seen.setdefault("relaunch", (py, h, p))
        try:
            code = slate_update.run({"home": str(home), "mode": "git", "pid": 4242, "port": 8099,
                                     "python": sys.executable, "argv_json": argv, "stage": "",
                                     "backup": "", "timeout": 1.0})
        finally:
            slate_update.wait_slate_exit, slate_update.relaunch_slate, slate_update.apply_stage = orig
        assert code == 0, code
        assert seen.get("relaunch"), seen
        log = (home / "logs" / "update.log").read_text(encoding="utf-8")
        assert "mode=git" in log and "перезапущ" in log.lower(), log


def test_run_updater_timeout_aborts_without_relaunch():
    with tempfile.TemporaryDirectory(prefix="slate-upd-timeout-") as tmp:
        home = Path(tmp)
        seen = {}
        orig = (slate_update.wait_slate_exit, slate_update.relaunch_slate)
        slate_update.wait_slate_exit = lambda *a, **k: False
        slate_update.relaunch_slate = lambda *a, **k: seen.setdefault("relaunch", True)
        try:
            code = slate_update.run({"home": str(home), "mode": "zip", "pid": 1, "port": 8090,
                                     "python": sys.executable, "argv_json": "",
                                     "stage": "", "backup": "", "timeout": 1.0})
        finally:
            slate_update.wait_slate_exit, slate_update.relaunch_slate = orig
        assert code == slate_update.EXIT_WAIT_TIMEOUT, code
        assert not seen.get("relaunch"), seen
        log = (home / "logs" / "update.log").read_text(encoding="utf-8")
        assert "не дождались" in log or "не завершился" in log, log


def test_run_updater_zip_apply_error_restores_and_still_relaunches():
    with tempfile.TemporaryDirectory(prefix="slate-upd-resil-") as tmp:
        home = Path(tmp)
        _tree(home, {"monitor/slate.py": "x"})
        seen = {"restore": None, "relaunch": 0}
        orig = (slate_update.wait_slate_exit, slate_update.apply_stage,
                slate_update.restore_backup, slate_update.relaunch_slate)
        slate_update.wait_slate_exit = lambda *a, **k: True
        slate_update.apply_stage = lambda *a, **k: (_ for _ in ()).throw(OSError("locked"))
        slate_update.restore_backup = lambda h, b, log=None: seen.__setitem__("restore", b) or 1
        slate_update.relaunch_slate = lambda *a, **k: seen.__setitem__("relaunch", seen["relaunch"] + 1)
        try:
            code = slate_update.run({"home": str(home), "mode": "zip", "pid": 7, "port": 8090,
                                     "python": sys.executable, "argv_json": "",
                                     "stage": "S", "backup": "B", "timeout": 1.0})
        finally:
            slate_update.wait_slate_exit, slate_update.apply_stage, \
                slate_update.restore_backup, slate_update.relaunch_slate = orig
        assert code == slate_update.EXIT_APPLY_FAILED, code
        assert seen["restore"] == "B", seen
        assert seen["relaunch"] == 1, seen
        log = (home / "logs" / "update.log").read_text(encoding="utf-8")
        assert "locked" in log and "восстанав" in log.lower(), log


def test_updater_parse_args():
    opts = slate_update.parse_args(["--pid", "42", "--port", "8090", "--mode", "zip",
                                    "--stage", "S", "--backup", "B", "--python", "P",
                                    "--home", "H", "--argv-json", "A", "--timeout", "15"])
    assert opts["pid"] == 42 and opts["port"] == 8090 and opts["mode"] == "zip", opts
    assert opts["stage"] == "S" and opts["backup"] == "B", opts
    assert opts["python"] == "P" and opts["home"] == "H", opts
    assert opts["argv_json"] == "A" and opts["timeout"] == 15.0, opts
    try:
        slate_update.parse_args(["--mode", "bogus"])
    except ValueError as exc:
        assert "режим" in str(exc), exc
    else:
        raise AssertionError("неизвестный режим должен отвергаться")


# ---------------------------------------------------------------- 10c: git-обновление

GIT_UPDATE = {
    "status --porcelain -uno": (0, ""),
    "rev-parse --abbrev-ref HEAD": (0, "main\n"),
    "rev-parse HEAD": (0, "a" * 40 + "\n"),
    "fetch --quiet origin main": (0, ""),
    "rev-list --left-right --count HEAD...origin/main": (0, "0\t2\n"),
    "merge --ff-only origin/main": (0, "Updating aaaa..bbbb\nFast-forward\n"),
    "rev-parse --short HEAD": (0, "bbbbbbb\n"),
}


def _job():
    return {"id": "j-upd", "log": [], "progress": 0}


def test_git_update_refuses_dirty_and_diverged():
    orig = components._git
    dirty = dict(GIT_UPDATE)
    dirty["status --porcelain -uno"] = (0, " M monitor/slate.py\n")
    components._git = _fake_git(dirty)
    try:
        try:
            components.slate_git_update(_job(), str(ROOT))
        except components.SlateUpdateError as exc:
            assert "незакоммиченные" in str(exc), exc
        else:
            raise AssertionError("dirty-дерево должно блокировать обновление")
    finally:
        components._git = orig

    diverged = dict(GIT_UPDATE)
    diverged["rev-list --left-right --count HEAD...origin/main"] = (0, "1\t2\n")
    calls = _fake_git(diverged)
    components._git = calls
    try:
        try:
            components.slate_git_update(_job(), str(ROOT))
        except components.SlateUpdateError as exc:
            assert "разошлась" in str(exc), exc
        else:
            raise AssertionError("diverged-ветка должна блокировать обновление")
        assert not any(c.startswith("merge ") for c in calls.calls), calls.calls
    finally:
        components._git = orig


def test_git_update_ff_merge_records_backup_sha():
    with tempfile.TemporaryDirectory(prefix="slate-upd-git-") as tmp:
        home = Path(tmp)
        fake = _fake_git(GIT_UPDATE)
        orig = components._git
        components._git = fake
        try:
            info = components.slate_git_update(_job(), str(home))
        finally:
            components._git = orig
        assert info["mode"] == "git" and info["version"] == "bbbbbbb", info
        assert info["backup"] == "a" * 40, info
        rec = json.loads((home / "monitor" / "update-backup.json").read_text(encoding="utf-8"))
        assert rec["mode"] == "git" and rec["sha"] == "a" * 40, rec
        assert any(c.startswith("merge --ff-only origin/main") for c in fake.calls), fake.calls
        # движок не трогаем: никаких stop-хуков
        assert not any("stop" in c for c in fake.calls), fake.calls


def test_git_update_ff_merge_refusal_clears_backup_point():
    with tempfile.TemporaryDirectory(prefix="slate-upd-git-ff-") as tmp:
        home = Path(tmp)
        replies = dict(GIT_UPDATE)
        replies["merge --ff-only origin/main"] = (1, "fatal: Not possible to fast-forward\n")
        orig = components._git
        components._git = _fake_git(replies)
        try:
            try:
                components.slate_git_update(_job(), str(home))
            except components.SlateUpdateError as exc:
                assert "fast-forward не удался" in str(exc), exc
            else:
                raise AssertionError("отказ merge должен возвращать ошибку")
        finally:
            components._git = orig
        assert not (home / "monitor" / "update-backup.json").exists()


def test_git_update_up_to_date_does_not_restart():
    with tempfile.TemporaryDirectory(prefix="slate-upd-git-same-") as tmp:
        replies = dict(GIT_UPDATE)
        replies["rev-list --left-right --count HEAD...origin/main"] = (0, "0\t0\n")
        orig = components._git
        components._git = _fake_git(replies)
        try:
            info = components.slate_git_update(_job(), tmp)
        finally:
            components._git = orig
        assert info.get("up_to_date") is True, info
        assert not (Path(tmp) / "monitor" / "update-backup.json").exists()


# ---------------------------------------------------------------- 10d: zip-stage + оркестрация

def _slate_zip(path, tag="1.2.0", extra=None):
    files = {
        "SidneyXP-slate-abc/monitor/slate.py": "print('new')\n",
        "SidneyXP-slate-abc/monitor/web/app.js": "js\n",
        "SidneyXP-slate-abc/llama-tray.py": "tray\n",
        "SidneyXP-slate-abc/monitor/slate.settings.json": "{}",
        "SidneyXP-slate-abc/monitor/update-backup.json": "{}",
        "SidneyXP-slate-abc/installer/payload/monitor/slate.py": "payload\n",
    }
    files.update(extra or {})
    Path(path).write_bytes(_zip_bytes(files))


def test_zip_update_stages_whitelist_and_keeps_runtime_state():
    with tempfile.TemporaryDirectory(prefix="slate-upd-zip-") as tmp:
        home = Path(tmp)
        _tree(home, {"monitor/slate.settings.json": '{"keep": true}',
                     "monitor/web/old.css": "old"})
        cache = {"latest": {"slate": {"checked_at": time.time(), "version": "1.2.0",
                                      "error": "", "slate": {
                                          "mode": "zip", "version": "1.2.0",
                                          "zipball": "https://example.invalid/slate.zip",
                                          "status": "update-available"}}}}
        (home / "monitor" / "components-state.json").write_text(
            json.dumps(cache), encoding="utf-8")
        archive = home / "tools" / "slate.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        _slate_zip(archive)
        orig = components.fetch_verified
        components.fetch_verified = lambda *a, **k: str(archive)
        try:
            info = components.slate_zip_update(_job(), str(home))
        finally:
            components.fetch_verified = orig
        assert info["mode"] == "zip" and info["version"] == "1.2.0", info
        stage = home / "monitor" / ".update-stage"
        assert (stage / "monitor" / "slate.py").is_file()
        assert (stage / "llama-tray.py").is_file()
        assert not (stage / "monitor" / "slate.settings.json").exists()
        assert not (stage / "installer").exists()
        assert (home / "monitor" / "slate.settings.json").read_text(encoding="utf-8") == '{"keep": true}'
        assert not (home / "monitor" / "update-backup.json").exists(), "бэкап делает апдейтер"


def test_zip_update_requires_check_result():
    with tempfile.TemporaryDirectory(prefix="slate-upd-zip-nocheck-") as tmp:
        try:
            components.slate_zip_update(_job(), tmp)
        except components.SlateUpdateError as exc:
            assert "проверьте обновление" in str(exc), exc
        else:
            raise AssertionError("без результата проверки ссылки на архив нет")


def test_start_self_update_spawns_updater_and_blocks_load_model():
    with tempfile.TemporaryDirectory(prefix="slate-upd-start-") as tmp:
        home = Path(tmp)
        (home / ".git").mkdir()
        _tree(home, {"monitor/slate_update.py": "print('updater')\n"})
        seen = {}
        orig_git, orig_spawn = components.slate_git_update, components.spawn_updater

        def fake_git_update(job, h):
            components._set_job(job, progress=50, message="слияние")
            return {"mode": "git", "backup": "a" * 40, "version": "bbbbbbb",
                    "message": "обновлено"}

        def fake_spawn(**kwargs):
            seen.update(kwargs)
            return type("P", (), {"pid": 4321})()

        components.slate_git_update = fake_git_update
        components.spawn_updater = fake_spawn
        components.reset_self_update()
        components.JOBS.clear()
        try:
            res = components.start_self_update(target="latest", home=str(home),
                                               argv=["--port", "8099"],
                                               python=sys.executable, port=8099, pid=123)
            assert res.get("restarting") is True, res
            assert seen.get("mode") == "git", seen
            assert Path(seen["argv_json"]).is_file(), seen
            argv = json.loads(Path(seen["argv_json"]).read_text(encoding="utf-8"))
            assert argv["argv"] == ["--port", "8099"] and argv["port"] == 8099, argv
            assert components.self_update_restarting() is True
            guard = slate.load_model(r"C:\nope\model.gguf", confirm=True)
            assert guard.get("code") == 409, guard
            assert "панель перезапускается" in guard["error"], guard
            second = components.start_self_update(home=str(home), argv=[], python=sys.executable)
            assert second.get("code") == 409, second
        finally:
            components.slate_git_update = orig_git
            components.spawn_updater = orig_spawn
            components.reset_self_update()
            components.JOBS.clear()


def test_start_self_update_bootstraps_missing_updater_from_stage():
    with tempfile.TemporaryDirectory(prefix="slate-upd-boot-") as tmp:
        home = Path(tmp)
        (home / ".git").mkdir()
        stage = home / "monitor" / ".update-stage"
        _tree(stage, {"monitor/slate_update.py": "print('new updater')\n"})
        orig_git, orig_spawn = components.slate_git_update, components.spawn_updater
        components.slate_git_update = lambda job, h: {"mode": "git", "backup": "a" * 40,
                                                      "version": "bbbbbbb",
                                                      "stage": str(stage)}
        components.spawn_updater = lambda **k: type("P", (), {"pid": 1})()
        components.reset_self_update()
        components.JOBS.clear()
        try:
            res = components.start_self_update(home=str(home), argv=[], python=sys.executable)
        finally:
            components.slate_git_update = orig_git
            components.spawn_updater = orig_spawn
            components.reset_self_update()
            components.JOBS.clear()
        assert res.get("restarting") is True, res
        assert (home / "monitor" / "slate_update.py").read_text(encoding="utf-8") == "print('new updater')\n"


def test_start_self_update_up_to_date_reports_without_spawn():
    with tempfile.TemporaryDirectory(prefix="slate-upd-start-same-") as tmp:
        home = Path(tmp)
        (home / ".git").mkdir()
        orig_git, orig_spawn = components.slate_git_update, components.spawn_updater
        components.slate_git_update = lambda job, h: {"mode": "git", "up_to_date": True,
                                                      "message": "обновлений нет"}
        components.spawn_updater = lambda **k: (_ for _ in ()).throw(AssertionError("не должен спавниться"))
        components.reset_self_update()
        components.JOBS.clear()
        try:
            res = components.start_self_update(home=str(home), argv=[], python=sys.executable)
        finally:
            components.slate_git_update = orig_git
            components.spawn_updater = orig_spawn
            components.reset_self_update()
            components.JOBS.clear()
        assert res.get("ok") and res.get("restarting") is False, res
        assert res.get("up_to_date") is True, res


def test_start_self_update_busy_with_install_job():
    with tempfile.TemporaryDirectory(prefix="slate-upd-busy-") as tmp:
        components.JOBS.clear()
        components._ACTIVE["install"] = ""
        components.reset_self_update()
        job = components._new_job("install", component="llama")
        components._ACTIVE["install"] = job["id"]
        try:
            res = components.start_self_update(home=tmp, argv=[], python=sys.executable)
        finally:
            components.JOBS.clear()
            components._ACTIVE["install"] = ""
        assert res.get("busy") and res.get("code") == 409, res
        assert "идёт установка компонента" in res["error"], res


def test_start_restart_python_requires_staged_runtime():
    with tempfile.TemporaryDirectory(prefix="slate-upd-pystage-") as tmp:
        res = components.start_restart("python", home=tmp, argv=[], python=sys.executable)
        assert res.get("code") == 400 and "python.new" in res["error"], res
        (Path(tmp) / "runtime" / "python.new").mkdir(parents=True)
        seen = {}
        orig = components.spawn_updater
        components.spawn_updater = lambda **k: seen.update(k) or type("P", (), {"pid": 1})()
        components.reset_self_update()
        try:
            ok = components.start_restart("python", home=tmp, argv=[], python=sys.executable, port=8090, pid=5)
        finally:
            components.spawn_updater = orig
            components.reset_self_update()
        assert ok.get("restarting") is True, ok
        assert seen.get("mode") == "python", seen


# ---------------------------------------------------------------- 10g: откат

def test_rollback_git_refuses_dirty_and_resets_when_clean():
    with tempfile.TemporaryDirectory(prefix="slate-upd-rb-") as tmp:
        home = Path(tmp)
        (home / "monitor").mkdir()
        (home / "monitor" / "update-backup.json").write_text(
            json.dumps({"mode": "git", "sha": "a" * 40, "branch": "main"}), encoding="utf-8")
        orig = components._git
        components._git = lambda args, home=None, timeout=30: (
            (0, " M monitor/slate.py\n") if "status" in args else (0, ""))
        try:
            bad = components.rollback_slate(home=str(home))
        finally:
            components._git = orig
        assert bad.get("error") and "незакоммиченные" in bad["error"], bad
        assert (home / "monitor" / "update-backup.json").exists()

        calls = []

        def clean_git(args, home=None, timeout=30):
            calls.append(" ".join(args))
            return (0, "")

        components._git = clean_git
        try:
            ok = components.rollback_slate(home=str(home))
        finally:
            components._git = orig
        assert ok.get("ok") and ok["mode"] == "git", ok
        assert any(c.startswith("reset --hard " + "a" * 40) for c in calls), calls
        assert not (home / "monitor" / "update-backup.json").exists()


def test_rollback_zip_restores_backup_and_clears_point():
    with tempfile.TemporaryDirectory(prefix="slate-upd-rbz-") as tmp:
        home = Path(tmp)
        _tree(home, {
            "monitor/slate.py": "new\n",
            "monitor/web/new.js": "new-js",
            "monitor/.update-backup-1/monitor/slate.py": "old\n",
            "monitor/update-backup.json": json.dumps(
                {"mode": "zip", "dir": ".update-backup-1", "tag": "1.2.0"}),
            "monitor/.update-backup-1/.created.json": json.dumps(["monitor/web/new.js"]),
        })
        ok = components.rollback_slate(home=str(home))
        assert ok.get("ok") and ok["mode"] == "zip", ok
        assert (home / "monitor" / "slate.py").read_text(encoding="utf-8") == "old\n"
        assert not (home / "monitor" / "web" / "new.js").exists()
        assert not (home / "monitor" / ".update-backup-1").exists()
        assert not (home / "monitor" / "update-backup.json").exists()
        again = components.rollback_slate(home=str(home))
        assert again.get("error") and "нет точки отката" in again["error"], again


def test_slate_install_type_row_exposes_self_update_fields():
    with tempfile.TemporaryDirectory(prefix="slate-upd-row-") as tmp:
        home = Path(tmp)
        _tree(home, {".git/config": "[core]\n",
                     "monitor/components-state.json": json.dumps({"latest": {"slate": {
                         "checked_at": time.time(), "version": "bbbbbbb", "error": "",
                         "slate": {"mode": "git", "status": "update-available",
                                   "branch": "main", "upstream": "origin/main",
                                   "behind": 2, "ahead": 0, "dirty": False,
                                   "version": "bbbbbbb"}}}})})
        orig = components.probe_slate
        components.probe_slate = lambda home=None: {"installed": True, "version": "git aaaaaaa"}
        try:
            got = components.list_components(home=str(home))
        finally:
            components.probe_slate = orig
        item = [x for x in got["components"] if x["id"] == "slate"][0]
        assert item["status"] == "update-available", item
        assert item["update_disabled"] is False, item
        assert item["self_update"]["mode"] == "git", item
        assert item["self_update"]["behind"] == 2, item
        assert item["rollback_available"] is False, item


# ---------------------------------------------------------------- структурные: роуты/UI

def test_slate_routes_and_restarting_guard_registered():
    src = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    for token in ('"/api/components/slate/rollback"', '"/api/components/slate/restart"',
                  "def api_components_slate_update", "def api_components_slate_rollback",
                  "def api_components_slate_restart", "_slate_exit_soon", "os._exit",
                  "components.self_update_restarting()", "панель перезапускается",
                  "components.start_self_update(", "components.start_restart(",
                  "components.rollback_slate("):
        assert token in src, token
    assert "def api_models_load" in src
    # кнопки движка не возвращаем
    for bad in ("data-engine-start", "data-engine-stop", "data-engine-restart"):
        assert bad not in src, bad


def test_setup_ui_slate_self_update_controls():
    html = (ROOT / "monitor" / "web" / "setup.html").read_text(encoding="utf-8")
    js = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    i18n = (ROOT / "monitor" / "web" / "i18n.js").read_text(encoding="utf-8")
    for token in ("data-slate-update", "data-slate-rollback", "data-slate-restart",
                  "api/components/slate/rollback", "api/components/slate/restart",
                  "Обновить и перезапустить", "Откатить",
                  "Применить и перезапустить", "compWaitRestart",
                  "перезапуск… панель вернётся через несколько секунд",
                  "Самообновление Slate", "Откат Slate"):
        assert token in js, token
    assert 'id="components-card"' in html
    for key in ("Обновить и перезапустить", "Откатить", "Применить и перезапустить",
                "Самообновление Slate", "Откат Slate", "Применение Python",
                "перезапускается", "локальные изменения", "расхождение с origin",
                "перезапуск… панель вернётся через несколько секунд",
                "панель снова на связи",
                "Панель перезапустится; движок и модель не трогаются."):
        assert ('"%s"' % key) in i18n, "нет i18n-ключа: " + key
    for bad in ("data-engine-start", "data-engine-stop", "data-engine-restart"):
        assert bad not in html and bad not in js, bad


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("SLATE UPDATE TESTS OK")