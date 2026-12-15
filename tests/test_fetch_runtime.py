# tests/test_fetch_runtime.py
"""Task 14b: scripts/fetch-runtime.py — pinned-загрузчик рантайма для macOS.

Без реальных скачиваний и без запуска движка: поднимаем локальный HTTP-сервер
с фейковыми tar.gz, пины указывают на 127.0.0.1. Проверяем:
- успешную установку python/llama/strata + SHA256 + маркер runtime/.installed.json;
- повторный запуск = skip (сервер уже остановлен — сети не нужно);
- отказ при неверном SHA256 (exit != 0, архив удалён);
- --offline-dir: архив с диска, без сети;
- --print-python печатает путь рантайма astral (bin/python3 на POSIX).
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "fetch-runtime.py"


def _tar_bytes(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def _pins(port, blobs, sha_override=None):
    """Пины на локальный сервер; blobs: компонент -> (file, bytes)."""
    def art(component, extract):
        name, data = blobs[component]
        sha = (sha_override or {}).get(component) or hashlib.sha256(data).hexdigest()
        return {"arch": "arm64", "file": name,
                "url": "http://127.0.0.1:%d/%s" % (port, name),
                "sha256": sha, "bytes": len(data), "extract": extract}
    return {
        "_source_of_truth": "test",
        "prism": {"version": "b-test", "artifacts": [art("prism", "bin/")]},
        "upstream": {"version": "b13265-test", "artifacts": [art("upstream", "engines/upstream/")]},
        "python": {"version": "3.13.18+test", "artifacts": [art("python", "runtime/python/")]},
        "strata": {"version": "0.2.30", "engine": "0.1.77",
                   "artifacts": [art("strata", "tools/strata/")]},
    }


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class _Server:
    def __init__(self, directory):
        handler = lambda *a, **kw: _Quiet(*a, directory=str(directory), **kw)  # noqa: E731
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _blobs():
    return {
        "prism": ("llama-test-bin-macos-arm64.tar.gz",
                  _tar_bytes({"llama-server": "#!/bin/sh\necho llama\n"})),
        "upstream": ("llama-upstream-test-bin-macos-arm64.tar.gz",
                     _tar_bytes({"llama-server": "#!/bin/sh\necho upstream\n"})),
        "python": ("cpython-test-aarch64-apple-darwin-install_only.tar.gz",
                   _tar_bytes({"python/bin/python3": "#!/bin/sh\necho py\n"})),
        "strata": ("strata-control-test-macos-arm64.tar.gz",
                   _tar_bytes({"bin/strata": "#!/bin/sh\necho strata\n"})),
    }


def _run(args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"      # stderr скрипта — UTF-8 на любой ОС
    return subprocess.run([sys.executable, str(SCRIPT)] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)


def _setup(tmp, blobs):
    served = Path(tmp) / "served"
    served.mkdir()
    for name, data in blobs.values():
        (served / name).write_bytes(data)
    return served


def test_fetch_runtime_installs_pinned_and_skips_on_rerun():
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        with _Server(served) as server:
            pins = Path(tmp) / "pins.json"
            pins.write_text(json.dumps(_pins(server.port, blobs)), encoding="utf-8")
            got = _run(["--install-dir", str(install), "--pins", str(pins),
                        "--platform", "darwin", "--arch", "arm64",
                        "--components", "prism,upstream,python,strata"])
        assert got.returncode == 0, got.stderr
        assert (install / "bin" / "llama-server").is_file()
        assert (install / "engines" / "upstream" / "llama-server").is_file()
        assert (install / "runtime" / "python" / "bin" / "python3").is_file()
        assert (install / "tools" / "strata" / "bin" / "strata").is_file()
        marker = json.loads((install / "runtime" / ".installed.json")
                            .read_text(encoding="utf-8"))
        comps = marker["components"]
        assert comps["prism"]["version"] == "b-test", comps
        assert comps["upstream"]["version"] == "b13265-test", comps
        assert comps["python"]["version"] == "3.13.18+test", comps
        assert comps["strata"]["version"] == "0.2.30", comps
        assert (install / "logs" / "runtime.json").is_file()
        # повторный запуск: те же версии -> skip без сети (сервер уже остановлен)
        again = _run(["--install-dir", str(install), "--pins", str(pins),
                      "--platform", "darwin", "--arch", "arm64"])
        assert again.returncode == 0, again.stderr
        assert "уже установлен" in again.stderr, again.stderr


def test_fetch_runtime_bad_sha_rejected_and_archive_removed():
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-bad-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        with _Server(served) as server:
            pins = Path(tmp) / "pins.json"
            pins.write_text(json.dumps(_pins(server.port, blobs,
                                             sha_override={"prism": "0" * 64})),
                            encoding="utf-8")
            got = _run(["--install-dir", str(install), "--pins", str(pins),
                        "--platform", "darwin", "--arch", "arm64",
                        "--components", "prism"])
        assert got.returncode != 0, got.stderr
        assert "sha256" in got.stderr.lower(), got.stderr
        cache = install / "tools" / "downloads" / "prism" / blobs["prism"][0]
        assert not cache.exists(), "архив с неверным sha256 должен быть удалён"


def test_fetch_runtime_offline_dir_without_network():
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-off-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        pins = Path(tmp) / "pins.json"
        # URL заведомо недоступен: без --offline-dir установка обязана упасть
        data = _pins(1, blobs)
        pins.write_text(json.dumps(data), encoding="utf-8")
        got = _run(["--install-dir", str(install), "--pins", str(pins),
                    "--platform", "darwin", "--arch", "arm64",
                    "--components", "python"])
        assert got.returncode != 0 and "скачать" in got.stderr.lower(), got.stderr
        ok = _run(["--install-dir", str(install), "--pins", str(pins),
                   "--platform", "darwin", "--arch", "arm64",
                   "--components", "python", "--offline-dir", str(served)])
        assert ok.returncode == 0, ok.stderr
        assert (install / "runtime" / "python" / "bin" / "python3").is_file()


def test_fetch_runtime_print_python_path():
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-py-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        with _Server(served) as server:
            pins = Path(tmp) / "pins.json"
            pins.write_text(json.dumps(_pins(server.port, blobs)), encoding="utf-8")
            _run(["--install-dir", str(install), "--pins", str(pins),
                  "--platform", "darwin", "--arch", "arm64",
                  "--components", "python"])
        got = _run(["--install-dir", str(install), "--platform", "darwin",
                    "--print-python"])
        assert got.returncode == 0, got.stderr
        printed = Path(got.stdout.strip())
        assert printed == install / "runtime" / "python" / "bin" / "python3", printed
        assert printed.is_file()
        missing = _run(["--install-dir", str(Path(tmp) / "empty"),
                        "--platform", "darwin", "--print-python"])
        assert missing.returncode != 0 and "не установлен" in missing.stderr


def test_fetch_runtime_unknown_arch_and_component_errors():
    with tempfile.TemporaryDirectory(prefix="slate-fetch-err-") as tmp:
        pins = Path(tmp) / "pins.json"
        pins.write_text(json.dumps({"llama": {"version": "x", "artifacts": [
            {"arch": "arm64", "file": "a.tar.gz", "url": "https://example.invalid/a",
             "sha256": "1" * 64, "extract": "bin/"}]}}), encoding="utf-8")
        got = _run(["--install-dir", str(Path(tmp) / "i"), "--pins", str(pins),
                    "--platform", "darwin", "--arch", "x64", "--components", "prism"])
        assert got.returncode != 0 and "arch=x64" in got.stderr, got.stderr
        got = _run(["--install-dir", str(Path(tmp) / "i"), "--pins", str(pins),
                    "--platform", "darwin", "--arch", "arm64",
                    "--components", "nope"])
        assert got.returncode != 0 and "неизвестные компоненты" in got.stderr, got.stderr


def test_fetch_runtime_legacy_llama_pin_migrates_to_prism():
    """Старый pins-mac с ключом llama: ставится как id реестра prism, без перекачивания."""
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-legacy-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        with _Server(served) as server:
            pins = Path(tmp) / "pins-legacy.json"
            data = _pins(server.port, blobs)
            data["llama"] = data.pop("prism")
            data.pop("upstream")
            pins.write_text(json.dumps(data), encoding="utf-8")
            got = _run(["--install-dir", str(install), "--pins", str(pins),
                        "--platform", "darwin", "--arch", "arm64",
                        "--components", "llama,python"])
        assert got.returncode == 0, got.stderr
        assert (install / "bin" / "llama-server").is_file()
        marker = json.loads((install / "runtime" / ".installed.json")
                            .read_text(encoding="utf-8"))
        assert "prism" in marker["components"], marker["components"]
        assert "llama" not in marker["components"], marker["components"]


def _tar_with_entries(entries):
    """Синтетический tar.gz с файлами и симлинками (kind: file|symlink)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = payload
                info.mode = 0o777
                tf.addfile(info)
            else:
                raw = payload.encode("utf-8") if isinstance(payload, str) else payload
                info.size = len(raw)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


def test_fetch_runtime_extracts_tar_symlinks_inside_tree():
    """Симлинки tar (bin/python3 -> python3.13, версионные dylib) должны стать
    файлами: иначе pinned Python падает на проверке интерпретатора, а движок — на
    dyld: Library not loaded. Ссылки наружу каталога распаковки пропускаются."""
    blobs = _blobs()
    blobs["python"] = ("cpython-test-aarch64-apple-darwin-install_only.tar.gz", _tar_with_entries([
        ("python/bin/python3", "symlink", "python3.13"),   # ссылка раньше цели
        ("python/bin/python", "symlink", "python3"),        # цепочка ссылок
        ("python/bin/python3.13", "file", "#!/bin/sh\necho py\n"),
        ("python/bin/abs-escape", "symlink", "/etc/passwd"),
        ("python/bin/rel-escape", "symlink", "../../../../etc/passwd"),
    ]))
    blobs["prism"] = ("llama-test-bin-macos-arm64.tar.gz", _tar_with_entries([
        ("llama-server", "file", "#!/bin/sh\necho llama\n"),
        ("libllama.0.dylib", "symlink", "libllama.0.0.dylib"),
        ("libllama.0.0.dylib", "file", "dylib-bytes"),
    ]))
    with tempfile.TemporaryDirectory(prefix="slate-fetch-links-") as tmp:
        served = _setup(tmp, blobs)
        install = Path(tmp) / "install"
        with _Server(served) as server:
            pins = Path(tmp) / "pins.json"
            pins.write_text(json.dumps(_pins(server.port, blobs)), encoding="utf-8")
            got = _run(["--install-dir", str(install), "--pins", str(pins),
                        "--platform", "darwin", "--arch", "arm64",
                        "--components", "prism,python"])
        assert got.returncode == 0, got.stderr
        for rel in ("python3", "python"):
            path = install / "runtime" / "python" / "bin" / rel
            assert path.is_file() and not path.is_symlink(), rel
            assert "echo py" in path.read_text(encoding="utf-8"), rel
        dylib = install / "bin" / "libllama.0.dylib"
        assert dylib.is_file() and not dylib.is_symlink(), dylib
        assert dylib.read_text(encoding="utf-8") == "dylib-bytes"
        assert not (install / "runtime" / "python" / "bin" / "abs-escape").exists()
        assert not (install / "runtime" / "python" / "bin" / "rel-escape").exists()


def _load_fetch_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("slate_fetch_runtime_ut", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fetch_runtime_download_falls_back_to_curl_when_urllib_fails():
    """unknown url type: https / поломанный ssl у системного python3 не должен
    валить установку: download() уходит в системный curl (целостность — SHA256)."""
    import shutil as _shutil
    import urllib.error
    if not _shutil.which("curl"):
        print("curl not found, skip")
        return
    mod = _load_fetch_module()
    blobs = _blobs()
    with tempfile.TemporaryDirectory(prefix="slate-fetch-curl-") as tmp:
        served = _setup(tmp, blobs)
        with _Server(served) as server:
            name, data = blobs["python"]
            url = "http://127.0.0.1:%d/%s" % (server.port, name)
            dest = Path(tmp) / "out" / name
            dest.parent.mkdir()

            def boom(*args, **kwargs):
                raise urllib.error.URLError("unknown url type: https")

            orig = mod.urllib.request.urlopen
            mod.urllib.request.urlopen = boom
            try:
                mod.download(url, str(dest))
            finally:
                mod.urllib.request.urlopen = orig
            assert dest.read_bytes() == data


def test_fetch_runtime_download_without_https_and_curl_gives_hint():
    mod = _load_fetch_module()
    orig_supported = mod.urllib_https_supported
    orig_which = mod.shutil.which
    mod.urllib_https_supported = lambda: False
    mod.shutil.which = lambda name: None
    try:
        with tempfile.TemporaryDirectory(prefix="slate-fetch-nohttps-") as tmp:
            try:
                mod.download("https://example.invalid/x.tar.gz", str(Path(tmp) / "x"))
                raise AssertionError("должно быть исключение")
            except RuntimeError as exc:
                text = str(exc)
                assert "HTTPS" in text and "ssl" in text, text
                assert "curl" in text and "--offline-dir" in text, text
    finally:
        mod.urllib_https_supported = orig_supported
        mod.shutil.which = orig_which


def test_fetch_runtime_real_pins_dry_run_per_arch():
    """Реальные pins-mac: arm64 ставит все движки, x64 — только prism (реестр)."""
    real = str(ROOT / "installer" / "pins-mac.json")
    with tempfile.TemporaryDirectory(prefix="slate-fetch-plan-") as tmp:
        arm = _run(["--install-dir", str(Path(tmp) / "i1"), "--pins", real,
                    "--platform", "darwin", "--arch", "arm64", "--dry-run"])
        assert arm.returncode == 0, arm.stderr
        for token in ("ПЛАН prism", "ПЛАН upstream", "ПЛАН strata", "ПЛАН python"):
            assert token in arm.stderr, arm.stderr
        x64 = _run(["--install-dir", str(Path(tmp) / "i2"), "--pins", real,
                    "--platform", "darwin", "--arch", "x64", "--dry-run"])
        assert x64.returncode == 0, x64.stderr
        assert "ПЛАН prism" in x64.stderr and "ПЛАН python" in x64.stderr, x64.stderr
        assert "пропуск upstream" in x64.stderr, x64.stderr
        assert "пропуск strata" in x64.stderr, x64.stderr
        assert "ПЛАН upstream" not in x64.stderr and "ПЛАН strata" not in x64.stderr


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("FETCH-RUNTIME TESTS OK")