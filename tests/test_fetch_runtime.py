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
        "llama": {"version": "b-test", "artifacts": [art("llama", "bin/")]},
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
        "llama": ("llama-test-bin-macos-arm64.tar.gz",
                  _tar_bytes({"llama-server": "#!/bin/sh\necho llama\n"})),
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
                        "--components", "llama,python,strata"])
        assert got.returncode == 0, got.stderr
        assert (install / "bin" / "llama-server").is_file()
        assert (install / "runtime" / "python" / "bin" / "python3").is_file()
        assert (install / "tools" / "strata" / "bin" / "strata").is_file()
        marker = json.loads((install / "runtime" / ".installed.json")
                            .read_text(encoding="utf-8"))
        comps = marker["components"]
        assert comps["llama"]["version"] == "b-test", comps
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
                                             sha_override={"llama": "0" * 64})),
                            encoding="utf-8")
            got = _run(["--install-dir", str(install), "--pins", str(pins),
                        "--platform", "darwin", "--arch", "arm64",
                        "--components", "llama"])
        assert got.returncode != 0, got.stderr
        assert "sha256" in got.stderr.lower(), got.stderr
        cache = install / "tools" / "downloads" / "llama" / blobs["llama"][0]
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
                    "--platform", "darwin", "--arch", "x64", "--components", "llama"])
        assert got.returncode != 0 and "arch=x64" in got.stderr, got.stderr
        got = _run(["--install-dir", str(Path(tmp) / "i"), "--pins", str(pins),
                    "--platform", "darwin", "--arch", "arm64",
                    "--components", "nope"])
        assert got.returncode != 0 and "неизвестные компоненты" in got.stderr, got.stderr


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("FETCH-RUNTIME TESTS OK")