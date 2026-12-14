# tests/test_components.py
"""Task 9: раздел «Установка/обновление компонентов».

Проверяем без реальной сети/установок:
- сравнение версий (bXXXX, semver, python +build), пины и их fallback;
- скачивание/проверка SHA256/digest и распаковка zip/tar.gz (включая strip_root
  и защиту от path traversal);
- пробы installed (llama --version, python.path, пакеты, git/zip);
- latest-чекеры на фейковом JSON GitHub/PyPI и TTL кэша;
- глобальный лок установки и 409 load_model во время установки движка;
- сборку pip-команды и путь самообновления Slate (Task 10: start_self_update);
- структурные проверки роутов, UI-карточки и i18n-ключей.
"""
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_components as components  # noqa: E402
import slate  # noqa: E402

PINS = json.loads((ROOT / "installer" / "pins.json").read_text(encoding="utf-8"))


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _tar_bytes(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def _write_pins(tmp, data=None):
    inst = Path(tmp) / "installer"
    inst.mkdir(parents=True, exist_ok=True)
    (inst / "pins.json").write_text(json.dumps(data or PINS), encoding="utf-8")


def _wait_job(job_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = components.JOBS.get(job_id)
        if job and job.get("status") in ("done", "failed"):
            return job
        time.sleep(0.02)
    return components.JOBS.get(job_id)


# ---------------------------------------------------------------- версии/пины

def test_fallback_pins_mirror_installer_pins():
    for comp in ("prism", "upstream", "python", "strata"):
        fallback = components.FALLBACK_PINS[comp]
        real = PINS[comp]
        assert fallback["version"] == real["version"], comp
        assert fallback["artifacts"] == real["artifacts"], comp
        for key in ("cuda", "engine", "optional", "repo"):
            assert fallback.get(key) == real.get(key), (comp, key)


def test_pins_strata_bundle_consistency():
    """Пин Strata — Windows-бандл (self-contained dist), зеркало FALLBACK_PINS.

    Published Windows asset is the self-contained bundle: it carries its own
    python/ and the entry point bin/strata.cmd (README.txt/BUNDLE.json call it
    the terminal distribution). Fix-round regression: the installer looked only
    for strata.exe and failed after a successful extract.
    """
    art = PINS["strata"]["artifacts"][0]
    fallback = components.FALLBACK_PINS["strata"]["artifacts"][0]
    assert art == fallback, (art, fallback)
    assert art["file"].endswith("-windows-x86_64.zip"), art
    assert art["url"].endswith("/" + art["file"]), art
    assert art["url"].startswith("https://github.com/Niko1221/Strata/releases/download/v"
                                 + PINS["strata"]["version"] + "/"), art
    assert art["extract"] == "tools/strata/", art
    assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art


def test_pins_merge_and_home_pins():
    with tempfile.TemporaryDirectory(prefix="slate-comp-pins-") as tmp:
        _write_pins(tmp, {"python": {"version": "3.13.20"}})
        got = components.pins(home=tmp)
        assert got["python"]["version"] == "3.13.20", got["python"]
        assert got["python"]["artifacts"], "артефакты python должны остаться из fallback"
        assert got["prism"]["version"] == PINS["prism"]["version"]
    with tempfile.TemporaryDirectory(prefix="slate-comp-pins2-") as tmp:
        # HOME/pins.json — второй допустимый путь
        (Path(tmp) / "pins.json").write_text(json.dumps({"strata": {"version": "9.9.9"}}),
                                              encoding="utf-8")
        got = components.pins(home=tmp)
        assert got["strata"]["version"] == "9.9.9"
        assert got["strata"]["artifacts"], "артефакты strata из fallback"


def test_version_compare_builds_semver_and_python_build():
    assert components.compare_versions("b13146", "b13146") == 0
    assert components.compare_versions("b13146", "b13200") == -1
    assert components.compare_versions("b13200", "b13146") == 1
    assert components.compare_versions("0.2.9", "0.2.30") == -1
    assert components.compare_versions("3.13.9", "3.13.18") == -1
    assert components.compare_versions("3.13.18+20261211", "3.13.18+20261210") == 1
    # установленный python не печатает +build: сравниваем базу
    assert components.compare_versions("3.13.18", "3.13.18+20261211") == 0
    assert components.compare_versions("мусор", "b13146") is None
    assert components.compare_versions("1.0.0", "2.0.0") == -1
    # тег форка PrismML сравнивается по номеру сборки (установленный печатает build NNNNN)
    assert components.compare_versions("prism-b12368-cefef7c", "b12368") == 0
    assert components.compare_versions("prism-b12368-cefef7c", "b12300") == 1
    assert components.compare_versions("prism-b12368-cefef7c", "prism-b12368-cefef7c") == 0


def test_component_status_values():
    assert components.component_status("", installed=False) == "missing"
    assert components.component_status("b13146", "b13146", "") == "installed"
    assert components.component_status("b13146", "b13146", "b13200") == "update-available"
    assert components.component_status("b13200", "b13146", "b13200") == "up-to-date"
    assert components.component_status("b13000", "b13146", "") == "update-available"


# ---------------------------------------------------------------- скачивание

def test_fetch_verified_sha_and_zip_extract():
    data = _zip_bytes({"llama-server.exe": b"fake", "README.txt": "stock"})
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-comp-dl-") as tmp:
        cache = Path(tmp) / "cache"
        dest = Path(tmp) / "bin"

        def download(url, path):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(data)

        orig = components._download
        components._download = download
        try:
            got = components.download_verify_extract(
                "https://example.invalid/llama.zip", sha256="sha256:" + sha,
                dest=str(dest), cache_dir=str(cache), archive="llama.zip")
        finally:
            components._download = orig
        assert Path(got) == dest
        assert (dest / "llama-server.exe").read_bytes() == b"fake"
        assert (cache / "llama.zip").is_file()


def test_fetch_verified_sha_mismatch_removes_archive():
    data = _zip_bytes({"a.txt": b"ok"})
    good = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-comp-bad-") as tmp:
        cache = Path(tmp) / "cache"

        def download(url, path):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"corrupted")

        orig = components._download
        components._download = download
        try:
            components.fetch_verified("https://example.invalid/x.zip", sha256=good,
                                      cache_dir=str(cache), archive="x.zip")
            raise AssertionError("битый архив должен упасть")
        except RuntimeError as exc:
            assert "sha256" in str(exc).lower(), exc
        finally:
            components._download = orig
        assert not (cache / "x.zip").exists(), "битый архив должен быть удалён"


def test_fetch_verified_uses_cache_without_download():
    data = _zip_bytes({"a.txt": b"ok"})
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-comp-cache-") as tmp:
        cache = Path(tmp) / "cache"
        cache.mkdir()
        (cache / "x.zip").write_bytes(data)

        def no_download(url, path):
            raise AssertionError("кэш есть — скачивание не нужно")

        orig = components._download
        components._download = no_download
        try:
            got = components.fetch_verified("https://example.invalid/x.zip", sha256=sha,
                                            cache_dir=str(cache), archive="x.zip")
        finally:
            components._download = orig
        assert Path(got) == cache / "x.zip"


def test_tar_extract_strip_python_root():
    data = _tar_bytes({"python/python.exe": b"fake", "python/Lib/os.py": b"# os"})
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-comp-tar-") as tmp:
        cache = Path(tmp) / "cache"
        stage = Path(tmp) / "runtime" / "python"

        def download(url, path):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(data)

        orig = components._download
        components._download = download
        try:
            components.download_verify_extract(
                "https://example.invalid/py.tar.gz", sha256=sha, dest=str(stage),
                cache_dir=str(cache), archive="py.tar.gz", strip_root="python")
        finally:
            components._download = orig
        assert (stage / "python.exe").is_file()
        assert (stage / "Lib" / "os.py").is_file()
        assert not (stage / "python").exists()


def test_extract_rejects_path_traversal():
    data = _zip_bytes({"../evil.txt": b"bad"})
    with tempfile.TemporaryDirectory(prefix="slate-comp-evil-") as tmp:
        src = Path(tmp) / "evil.zip"
        src.write_bytes(data)
        try:
            components.extract_archive(str(src), str(Path(tmp) / "out"))
            raise AssertionError("path traversal должен быть отклонён")
        except RuntimeError as exc:
            assert "небезопасный" in str(exc), exc


# ---------------------------------------------------------------- пробы

def test_llama_probe_parses_version():
    # два реальных формата: старый «... b13146» и stock «(build 13146, ...)»
    shapes = [
        ("llama-server version b13146 (abcdef)\n", "b13146"),
        ("version: 1.1.1-dev (build 13146, commit ade310008)\n"
         "built with Clang 22.1.8 for Windows x86_64\n", "b13146"),
    ]
    with tempfile.TemporaryDirectory(prefix="slate-comp-llama-") as tmp:
        exe = Path(tmp) / "bin" / "llama-server.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fake")
        orig = components._cmd
        try:
            for text, want in shapes:
                components._cmd = (lambda out: lambda args, timeout=10: (0, out))(text)
                got = components.probe_llama(home=tmp)
                assert got["installed"] is True
                assert got["version"] == want, (text, got)
                assert got["exe"] == str(exe)
        finally:
            components._cmd = orig


def test_python_probe_uses_python_path():
    with tempfile.TemporaryDirectory(prefix="slate-comp-py-") as tmp:
        exe = Path(tmp) / "custom" / "python.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fake")
        (Path(tmp) / "python.path").write_text(str(exe) + "\n", encoding="utf-8")
        orig = components._cmd
        components._cmd = lambda args, timeout=10: (0, "Python 3.13.18")
        try:
            got = components.probe_python(home=tmp)
        finally:
            components._cmd = orig
        assert got["exe"] == str(exe), got
        assert got["version"] == "3.13.18", got


def test_packages_probe_and_latest_merge():
    with tempfile.TemporaryDirectory(prefix="slate-comp-pkg-") as tmp:
        orig = components._pkg_version
        components._pkg_version = lambda dist: {"pystray": "0.19.5", "Pillow": "11.0.0",
                                                "psutil": "6.0.0", "nvidia-ml-py": "12.0.0"}.get(dist, "")
        try:
            probe = components.probe_packages(home=tmp)
            assert probe["count"] == 4 and probe["total"] == 4, probe
            entry = {"checked_at": time.time(),
                     "packages": {"pystray": "0.20.0", "Pillow": "11.0.0",
                                  "psutil": "6.0.0", "nvidia-ml-py": "12.0.0"}, "error": ""}
            rows, updates = components._merge_packages(probe, entry)
        finally:
            components._pkg_version = orig
        assert updates == 1, rows
        assert any(r["update"] and r["name"] == "pystray" for r in rows), rows


def test_slate_probe_zip_and_git():
    with tempfile.TemporaryDirectory(prefix="slate-comp-slate-") as tmp:
        assert components.probe_slate(home=tmp)["version"] == "zip"
        (Path(tmp) / ".git").mkdir()
        orig = components._cmd
        components._cmd = lambda args, timeout=10: (0, "abc1234\n")
        try:
            got = components.probe_slate(home=tmp)
        finally:
            components._cmd = orig
        assert got["version"] == "git abc1234", got


# ---------------------------------------------------------------- latest/кэш

def test_latest_github_and_digest():
    assets = [{"name": "llama-b13200-bin-win-cuda-13.5-x64.zip",
               "browser_download_url": "https://example.invalid/llama.zip",
               "size": 10, "digest": "sha256:" + "a" * 64},
              {"name": "cudart-llama-bin-win-cuda-13.5-x64.zip",
               "browser_download_url": "https://example.invalid/cudart.zip",
               "size": 5, "digest": ""}]

    def fake(url):
        if "llama.cpp" in url:
            return {"tag_name": "b13200", "assets": assets}
        if "python-build-standalone" in url:
            return {"tag_name": "20261212", "assets": [
                {"name": "cpython-3.13.18+20261211-x86_64-pc-windows-msvc-install_only.tar.gz",
                 "browser_download_url": "https://example.invalid/py1.tar.gz", "digest": "sha256:1"},
                {"name": "cpython-3.13.19+20261212-x86_64-pc-windows-msvc-install_only.tar.gz",
                 "browser_download_url": "https://example.invalid/py2.tar.gz", "digest": "sha256:2"},
                {"name": "cpython-3.14.0+20261212-x86_64-pc-windows-msvc-install_only.tar.gz",
                 "browser_download_url": "https://example.invalid/py3.tar.gz", "digest": "sha256:3"}]}
        raise AssertionError("неожиданный URL: " + url)

    orig = components._get_json
    components._get_json = fake
    try:
        eng = components.check_latest("prism")
        py = components.check_latest("python")
    finally:
        components._get_json = orig
    assert eng["version"] == "b13200", eng
    assert eng["assets"][0]["url"].endswith("llama.zip")
    assert components._digest_sha(eng["assets"][0]["digest"]) == "a" * 64
    # тот же minor 3.13 и самая новая сборка; 3.14 не тащим
    assert py["version"] == "3.13.19+20261212", py
    assert py["assets"][0]["name"].startswith("cpython-3.13.19")


def test_latest_rate_limit_is_graceful():
    import urllib.error

    def fake(url):
        raise urllib.error.HTTPError(url, 403, "rate limit", None, None)

    orig = components._get_json
    components._get_json = fake
    try:
        got = components.check_latest("prism")
    finally:
        components._get_json = orig
    assert got["version"] == "" and got["error"], got
    assert "rate limit" in got["error"].lower(), got


def test_cache_ttl():
    with tempfile.TemporaryDirectory(prefix="slate-comp-cachettl-") as tmp:
        path = Path(tmp) / "monitor" / "components-state.json"
        path.parent.mkdir(parents=True)
        state = {"latest": {"strata": {"version": "9.9.9", "checked_at": time.time(),
                                       "assets": [], "error": ""}}}
        path.write_text(json.dumps(state), encoding="utf-8")
        assert components.cached_latest("strata", home=tmp)["version"] == "9.9.9"
        got = components.list_components(home=tmp)
        strata = [x for x in got["components"] if x["id"] == "strata"][0]
        assert strata["latest_version"] == "9.9.9", strata
        # протухло — latest больше не показываем, но старые данные доступны для install
        state["latest"]["strata"]["checked_at"] = time.time() - components.CACHE_TTL - 60
        path.write_text(json.dumps(state), encoding="utf-8")
        assert components.cached_latest("strata", home=tmp) == {}
        assert components.cached_latest("strata", home=tmp, fresh=False)["version"] == "9.9.9"
        got = components.list_components(home=tmp)
        strata = [x for x in got["components"] if x["id"] == "strata"][0]
        assert strata["latest_version"] == "", strata


def test_check_job_writes_cache():
    with tempfile.TemporaryDirectory(prefix="slate-comp-check-") as tmp:
        orig = components.check_latest
        components.check_latest = lambda comp, home=None: {
            "version": "b13200" if comp == "strata" else "1.0.0",
            "assets": [], "error": ""}
        try:
            started = components.start_check(["strata"], home=tmp)
            assert started.get("ok"), started
            job = _wait_job(started["job"])
        finally:
            components.check_latest = orig
        assert job and job["status"] == "done", job
        cache = components.load_cache(home=tmp)
        assert cache["latest"]["strata"]["version"] == "b13200", cache


# ---------------------------------------------------------------- установка/лок

def test_install_lock_and_load_model_409():
    with tempfile.TemporaryDirectory(prefix="slate-comp-lock-") as tmp:
        _write_pins(tmp)
        components.JOBS.clear()
        components._ACTIVE["install"] = ""
        started = threading.Event()
        release = threading.Event()
        orig = components._install_worker

        def blocker(job, comp, target, home):
            components._set_job(job, progress=5, message="работаю")
            started.set()
            release.wait(5)
            components._set_job(job, progress=100, message="готово", status="done")
            with components._INSTALL_LOCK:
                if components._ACTIVE.get("install") == job["id"]:
                    components._ACTIVE["install"] = ""

        components._install_worker = blocker
        try:
            first = components.start_install("prism", "pinned", home=tmp)
            assert first.get("ok"), first
            assert started.wait(3), "job не стартовал"
            second = components.start_install("strata", "pinned", home=tmp)
            assert second.get("busy"), second
            assert "идёт установка компонента" in second["error"], second
            assert components.engine_job_running() is not None
            res = slate.load_model(r"C:\nope\model.gguf", confirm=True)
            assert res.get("code") == 409, res
            assert "идёт установка компонента" in res["error"], res
            release.set()
            assert _wait_job(first["job"])["status"] == "done"
            assert components.engine_job_running() is None
        finally:
            components._install_worker = orig
            release.set()
            components.JOBS.clear()
            components._ACTIVE["install"] = ""


def test_pinned_install_requires_sha256():
    with tempfile.TemporaryDirectory(prefix="slate-comp-nosha-") as tmp:
        bad = json.loads(json.dumps(PINS))
        bad["prism"]["artifacts"] = [dict(bad["prism"]["artifacts"][0], sha256="")]
        _write_pins(tmp, bad)
        components.JOBS.clear()
        components._ACTIVE["install"] = ""
        got = components.start_install("prism", "pinned", home=tmp)
        assert got.get("error") and "sha256" in got["error"], got


def test_latest_install_requires_check_and_warns_without_digest():
    components.JOBS.clear()
    with tempfile.TemporaryDirectory(prefix="slate-comp-latest-") as tmp:
        _write_pins(tmp)
        got = components.start_install("python", "latest", home=tmp)
        assert got.get("error") and "проверьте обновление" in got["error"], got
        job = {"id": "j", "log": []}
        components._warn_unverified(job, [{"name": "llama-x.zip", "sha256": ""}])
        assert "SHA256" in job.get("warning", ""), job
        assert any("целостность не проверена" in x for x in job["log"]), job


def _strata_zip_pins(tmp, files, name="strata-test.zip"):
    data = _zip_bytes(files)
    sha = hashlib.sha256(data).hexdigest()
    pins = json.loads(json.dumps(PINS))
    pins["strata"]["artifacts"] = [{
        "file": name, "url": "https://example.invalid/" + name,
        "sha256": sha, "extract": "tools/strata/"}]
    _write_pins(tmp, pins)
    return data


def _run_strata_install(tmp, files):
    data = _strata_zip_pins(tmp, files)

    def download(url, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)

    orig = components._download
    components._download = download
    components.JOBS.clear()
    components._ACTIVE["install"] = ""
    try:
        started = components.start_install("strata", "pinned", home=tmp)
        assert started.get("ok"), started
        job = _wait_job(started["job"], timeout=10)
    finally:
        components._download = orig
        components.JOBS.clear()
        components._ACTIVE["install"] = ""
    assert job, "job не появился"
    return job


def test_install_strata_accepts_bin_strata_cmd_and_prefers_bin():
    """Terminal dist: entry point bin/strata.cmd (strata.exe нет вовсе)."""
    with tempfile.TemporaryDirectory(prefix="slate-comp-strata-cmd-") as tmp:
        job = _run_strata_install(tmp, {
            "strata.exe": b"stale-root-launcher",
            "bin/strata.cmd": b"@echo off\r\n",
            "strata.py": b"# cli\r\n",
            "python/python.exe": b"fake-runtime",
            "README.txt": "Strata Terminal 0.1.79",
        })
        want = str(Path(tmp) / "tools" / "strata" / "bin" / "strata.cmd")
        assert job["status"] == "done", job
        assert job["result"]["exe"] == want, job["result"]
        assert (Path(tmp) / "tools" / "strata" / "bin" / "strata.cmd").is_file()
        marker = json.loads((Path(tmp) / "tools" / "strata" / "version.json")
                            .read_text(encoding="utf-8"))
        assert marker["version"] == PINS["strata"]["version"], marker
        assert marker["source"] == "pinned", marker


def test_install_strata_accepts_nested_terminal_folder():
    """Архив может распаковаться в подпапку (strata-terminal-<ver>/bin/strata.cmd)."""
    with tempfile.TemporaryDirectory(prefix="slate-comp-strata-nested-") as tmp:
        job = _run_strata_install(tmp, {
            "strata-terminal-0.1.79/bin/strata.cmd": b"@echo off\r\n",
            "strata-terminal-0.1.79/strata.py": b"# cli\r\n",
            "README.txt": "terminal",
        })
        want = str(Path(tmp) / "tools" / "strata" / "strata-terminal-0.1.79"
                   / "bin" / "strata.cmd")
        assert job["status"] == "done", job
        assert job["result"]["exe"] == want, job["result"]


def test_install_strata_error_names_what_was_searched():
    with tempfile.TemporaryDirectory(prefix="slate-comp-strata-none-") as tmp:
        job = _run_strata_install(tmp, {"README.txt": "no launcher here"})
        assert job["status"] == "failed", job
        err = job.get("error", "")
        assert "strata.cmd" in err and "strata.exe" in err, job
        assert "bin" in err, job
        assert not (Path(tmp) / "tools" / "strata" / "version.json").exists(), \
            "маркер версии не пишем, если бандл неполный"


def test_slate_install_uses_self_update_path():
    got = components.start_install("slate", "latest")
    assert got.get("error") and "start_self_update" in got["error"], got


def test_pip_command_building():
    cmd = components.pip_command(r"C:\py\python.exe", upgrade=False)
    assert cmd[:4] == [r"C:\py\python.exe", "-m", "pip", "install"], cmd
    assert "--upgrade" not in cmd
    assert cmd[4:] == [p["dist"] for p in components.PACKAGES], cmd
    cmd = components.pip_command(r"C:\py\python.exe", upgrade=True)
    assert cmd[4] == "--upgrade" and cmd[5:] == [p["dist"] for p in components.PACKAGES], cmd


def test_install_packages_builds_pip_command():
    with tempfile.TemporaryDirectory(prefix="slate-comp-pip-") as tmp:
        orig_probe = components.probe_python
        orig_cmd = components._cmd
        seen = {}

        def fake_cmd(args, timeout=10):
            seen["args"] = args
            return 0, "Successfully installed"

        components.probe_python = lambda home=None: {"installed": True, "version": "3.13.18",
                                                     "exe": r"C:\py\python.exe"}
        components._cmd = fake_cmd
        try:
            job = {"id": "pip", "log": []}
            info = components._install_packages(job, "latest", home=tmp)
        finally:
            components.probe_python = orig_probe
            components._cmd = orig_cmd
        assert seen["args"][:5] == [r"C:\py\python.exe", "-m", "pip", "install", "--upgrade"], seen
        assert info["command"] == seen["args"]


# ---------------------------------------------------------------- структура

def test_routes_and_load_guard_registered():
    src = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    for token in ('"/api/components"', '"/api/components/check"',
                  '"/api/components/install"', '"/api/components/jobs/"',
                  "def api_components_check", "def api_components_install"):
        assert token in src, token
    assert "components.engine_job_running()" in src
    assert "идёт установка компонента" in src
    # compat-роут Strata остаётся
    assert '"/api/provider/install"' in src


def test_api_components_shape():
    got = slate.api_components()
    ids = [x["id"] for x in got["components"]]
    assert ids == ["prism", "upstream", "ik_llama", "strata",
                   "python", "packages", "slate", "cuda"], ids
    for item in got["components"]:
        for key in ("id", "title", "desc", "installed", "installed_version",
                    "pinned_version", "latest_version", "status", "notes"):
            assert key in item, (item["id"], key)
    slate_item = [x for x in got["components"] if x["id"] == "slate"][0]
    assert slate_item["update_disabled"] is False
    assert "self_update" in slate_item and "rollback_available" in slate_item


def test_setup_ui_components_card():
    html = (ROOT / "monitor" / "web" / "setup.html").read_text(encoding="utf-8")
    js = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    assert 'id="components-card"' in html
    assert 'id="components-list"' in html
    assert 'id="comp-dlg"' in html
    assert html.index('id="components-card"') > html.index('id="wiz-4"'), \
        "карточка компонентов должна идти после шагов мастера"
    assert html.index('id="components-card"') > html.index("</ol>"), \
        "карточка компонентов не должна быть внутри шагов wizard"
    for token in ("api/components", "api/components/check", "api/components/install",
                  "api/components/jobs/", "api/components/delete", "data-install",
                  "data-check", "data-delete", "comp-dlg"):
        assert token in js, token
    # кнопки движка не возвращаем
    for bad in ("data-engine-start", "data-engine-stop", "data-engine-restart"):
        assert bad not in html and bad not in js, bad


def test_i18n_keys_for_components():
    i18n = (ROOT / "monitor" / "web" / "i18n.js").read_text(encoding="utf-8")
    keys = [
        "Установка/обновление компонентов",
        "Установка/обновление",
        "Проверяем компоненты…",
        "установлено", "не установлено", "есть обновление", "актуально",
        "не удалось проверить",
        "Установить", "Переустановить", "Обновить компонент", "Обновить пакеты",
        "Обновить до", "Проверить обновление",
        "Обновить и перезапустить", "Откатить", "Применить и перезапустить",
        "Самообновление Slate", "Откат Slate", "Применение Python",
        "перезапускается", "локальные изменения", "расхождение с origin",
        "перезапуск… панель вернётся через несколько секунд",
        "Панель перезапустится; движок и модель не трогаются.",
        "Предыдущая версия сохранится для отката.",
        "Подтвердите установку", "Установка компонента", "Отмена",
        "Движок будет остановлен, bin/ сохранится в bin.backup-<ts>.",
        "Strata будет остановлена, tools/strata сохранится в backup.",
        "Python будет заменён; если он используется Slate, обновление применится при перезапуске панели.",
        "Пакеты будут установлены через pip. Трей перезапустится.",
        "Официальные релизы: пин-сборки сверяются по SHA256. Движок останавливается только при обновлении llama.cpp и CUDA; Slate обновляется без остановки движка.",
    ]
    for key in keys:
        assert ('"%s"' % key) in i18n, "нет i18n-ключа: " + key


def test_engine_components_page_and_delete():
    """Четыре движка на странице: delete только движков, активный защищён."""
    with tempfile.TemporaryDirectory(prefix="slate-engines-page-") as tmp:
        home = Path(tmp)
        (home / "bin").mkdir()
        (home / "bin" / "llama-server.exe").write_bytes(b"MZ")
        (home / "bin" / "cudart64_13.dll").write_bytes(b"dll")
        (home / "models").mkdir()
        (home / "models" / "m.gguf").write_bytes(b"GGUF")
        side = home / "engines" / "upstream"
        side.mkdir(parents=True)
        (side / "llama-server.exe").write_bytes(b"MZ")
        saved = components.get_hooks().get("active_engine")
        components.set_hooks(active_engine=lambda: "prism")
        try:
            by = {x["id"]: x for x in components.list_components(home=str(home))["components"]}
            assert by["prism"]["engine_active"] is True
            assert by["prism"]["deletable"] is False
            assert by["prism"]["engine_dir"].endswith("bin")
            assert by["upstream"]["installed"] is True
            assert by["upstream"]["deletable"] is True
            assert by["upstream"]["engine_dir"].endswith(os.path.join("engines", "upstream"))
            assert by["ik_llama"]["status"] == "no-build"
            assert by["ik_llama"]["update_disabled"] is True
            no_build = components.start_install("ik_llama", "pinned", home=str(home))
            assert "нет официальных сборок" in no_build["error"], no_build
            active = components.delete_engine("prism", home=str(home), active="prism")
            assert "активный" in active["error"] and active["code"] == 409, active
            gone = components.delete_engine("upstream", home=str(home), active="prism")
            assert gone["ok"] is True, gone
            assert not side.exists()
            assert (home / "models" / "m.gguf").is_file()
            assert (home / "bin" / "cudart64_13.dll").is_file()
            assert (home / "bin" / "llama-server.exe").is_file()
            not_engine = components.delete_engine("python", home=str(home))
            assert "не движок" in not_engine["error"], not_engine
            # «активный» — это конфигурация: с переключением на upstream слот bin/
            # удаляется, но общие cudart/cublas остаются на месте
            slot = components.delete_engine("prism", home=str(home), active="upstream")
            assert slot["ok"] is True, slot
            assert "cudart64_13.dll" in slot["kept"], slot
            assert not (home / "bin" / "llama-server.exe").exists()
            assert (home / "bin" / "cudart64_13.dll").is_file()
        finally:
            components.set_hooks(active_engine=saved)


def test_legacy_llama_pin_migrates_to_prism():
    """Старый pins.json с ключом llama: PrismML считается установленным, upstream — нет."""
    legacy = {"llama": dict(PINS["prism"]), "python": dict(PINS["python"]),
              "strata": dict(PINS["strata"])}
    with tempfile.TemporaryDirectory(prefix="slate-legacy-pins-") as tmp:
        _write_pins(tmp, legacy)
        got = components.pins(home=tmp)
        assert got["prism"]["version"] == PINS["prism"]["version"]
        assert got["prism"]["artifacts"] == PINS["prism"]["artifacts"]
        assert got["prism"]["repo"] == "PrismML-Eng/llama.cpp"
        (Path(tmp) / "bin").mkdir()
        (Path(tmp) / "bin" / "llama-server.exe").write_bytes(b"MZ")
        saved = components.get_hooks().get("active_engine")
        components.set_hooks(active_engine=lambda: "")
        try:
            by = {x["id"]: x for x in components.list_components(home=tmp)["components"]}
        finally:
            components.set_hooks(active_engine=saved)
        assert by["prism"]["installed"] is True
        assert by["prism"]["installed_version"] == ""
        assert by["upstream"]["installed"] is False
        assert by["upstream"]["status"] == "missing"


def test_engine_update_installs_pinned_not_latest():
    """«Обновить» движка = пин из pins.json; fresh latest с GitHub не ставим."""
    with tempfile.TemporaryDirectory(prefix="slate-pinned-update-") as tmp:
        _write_pins(tmp, PINS)
        seen = {}
        saved = components._install_side_engine

        def fake(job, comp, target, home):
            seen["target"] = target
            return {"ok": True}

        components._install_side_engine = fake
        try:
            res = components.start_install("upstream", "latest", home=tmp)
            job = _wait_job(res["job"])
        finally:
            components._install_side_engine = saved
        assert seen.get("target") == "pinned", seen
        assert job and job.get("target") == "pinned", job and job.get("target")


def test_upstream_artifacts_pick_cuda_or_cpu_into_own_dir():
    """Вторая сборка: свой каталог engines/upstream, без дубля общих CUDA DLL."""
    with tempfile.TemporaryDirectory(prefix="slate-upstream-") as tmp:
        _write_pins(tmp, PINS)
        saved = components.get_hooks().get("has_nvidia")
        try:
            components.set_hooks(has_nvidia=lambda: True)
            arts = components.upstream_artifacts(tmp, "pinned")
            assert len(arts) == 1, arts               # cudart остаётся общим в bin/
            assert "cuda" in arts[0]["name"].lower(), arts
            assert arts[0]["extract"] == "engines/upstream/", arts
            components.set_hooks(has_nvidia=lambda: False)
            cpu = components.upstream_artifacts(tmp, "pinned")
            assert len(cpu) == 1 and "cpu" in cpu[0]["name"].lower(), cpu
        finally:
            components.set_hooks(has_nvidia=saved)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("COMPONENTS TESTS OK")