# tests/test_strata_provision.py
"""Task 8a: Strata-провижининг — runtime-скачивание пин-артефакта с SHA256.

Регрессии аудита: _strata_install не скачивал артефакт (искал локальный zip и
падал «артефакт Strata не найден»), find_exe не искал HOME/tools/strata.
Сеть фейковая: _strata_download подменяется, zip — фейковые байты + SHA256.
Реальных скачиваний/установок/запусков движка нет.
"""
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_provider as provider  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _fake_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("strata.exe", b"fake-strata-binary")
        zf.writestr("README.txt", "stock strata")
    return buf.getvalue()


def _write_pins(tmp, sha, url="https://example.invalid/strata-test.zip", name="strata-test.zip"):
    inst = Path(tmp) / "installer"
    inst.mkdir(parents=True, exist_ok=True)
    art = {"file": name, "url": url, "sha256": sha, "extract": "tools/strata/"}
    (inst / "pins.json").write_text(
        json.dumps({"strata": {"version": "test", "artifacts": [art]}}), encoding="utf-8")
    return art


def _with_home(tmp, fn):
    orig = slate.HOME
    slate.HOME = str(tmp)
    try:
        return fn()
    finally:
        slate.HOME = orig


def test_download_and_extract_with_sha256():
    data = _fake_zip()
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        art = _write_pins(tmp, sha)
        calls = []

        def fake_download(url, dest):
            calls.append(url)
            with open(dest, "wb") as fh:
                fh.write(data)

        orig_dl = slate._strata_download
        slate._strata_download = fake_download
        try:
            job = _with_home(tmp, lambda: slate._strata_install("t-ok") or slate._INSTALL_JOBS["t-ok"])
        finally:
            slate._strata_download = orig_dl
        assert job["status"] == "done", job
        assert calls == [art["url"]], calls
        exe = os.path.join(tmp, "tools", "strata", "strata.exe")
        assert job.get("exe") == exe, job
        assert os.path.isfile(exe), "strata.exe не распакован в HOME/tools/strata"
        # архив кэшируется для офлайн-повтора
        assert os.path.isfile(os.path.join(tmp, "tools", "strata-src", art["file"]))


def test_sha256_mismatch_fails_and_removes_archive():
    data = _fake_zip()
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        art = _write_pins(tmp, sha)

        def bad_download(url, dest):
            with open(dest, "wb") as fh:
                fh.write(b"corrupted bytes")

        orig_dl = slate._strata_download
        slate._strata_download = bad_download
        try:
            job = _with_home(tmp, lambda: slate._strata_install("t-bad") or slate._INSTALL_JOBS["t-bad"])
        finally:
            slate._strata_download = orig_dl
        assert job["status"] == "failed", job
        assert "sha256" in job.get("error", "").lower(), job
        assert not os.path.exists(os.path.join(tmp, "tools", "strata-src", art["file"])), \
            "битый архив должен быть удалён"
        assert not os.path.exists(os.path.join(tmp, "tools", "strata", "strata.exe"))


def test_download_failure_clean_error():
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        art = _write_pins(tmp, "0" * 64)

        def offline(url, dest):
            raise OSError("сеть недоступна")

        orig_dl = slate._strata_download
        slate._strata_download = offline
        try:
            job = _with_home(tmp, lambda: slate._strata_install("t-off") or slate._INSTALL_JOBS["t-off"])
        finally:
            slate._strata_download = orig_dl
        assert job["status"] == "failed", job
        err = job.get("error", "")
        assert "артефакт" in err and art["url"] in err, job


def test_local_cache_skips_download():
    data = _fake_zip()
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        art = _write_pins(tmp, sha)
        cache = Path(tmp) / "tools" / "strata-src"
        cache.mkdir(parents=True)
        (cache / art["file"]).write_bytes(data)

        def no_download(url, dest):
            raise AssertionError("локальный кэш есть - скачивание не нужно")

        orig_dl = slate._strata_download
        slate._strata_download = no_download
        try:
            job = _with_home(tmp, lambda: slate._strata_install("t-cache") or slate._INSTALL_JOBS["t-cache"])
        finally:
            slate._strata_download = orig_dl
        assert job["status"] == "done", job
        assert os.path.isfile(os.path.join(tmp, "tools", "strata", "strata.exe"))


def test_pins_fallback_matches_installer_pins():
    """Встроенная константа — зеркало strata-пина из installer/pins.json."""
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        arts = _with_home(tmp, slate._strata_pins)  # pins.json нет -> fallback
    assert len(arts) == 1, arts
    real = json.loads((ROOT / "installer" / "pins.json").read_text(encoding="utf-8"))
    want = real["strata"]["artifacts"][0]
    for key in ("file", "url", "sha256", "extract"):
        assert arts[0][key] == want[key], (key, arts[0], want)


def test_find_exe_searches_tools_strata():
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        exe = Path(tmp) / "tools" / "strata" / "strata.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fake")
        orig_home = provider.HOME
        provider.HOME = str(tmp)
        try:
            assert provider.find_exe({}) == str(exe)
            # явный cfg.exe важнее найденного
            other = Path(tmp) / "other.exe"
            other.write_bytes(b"fake")
            assert provider.find_exe({"strata_exe": str(other)}) == str(other)
        finally:
            provider.HOME = orig_home


def test_find_exe_finds_terminal_cmd_in_tools_bin():
    """Terminal dist: bin/strata.cmd — точка входа вместо strata.exe."""
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        cmd = Path(tmp) / "tools" / "strata" / "bin" / "strata.cmd"
        cmd.parent.mkdir(parents=True)
        cmd.write_bytes(b"@echo off")
        orig_home = provider.HOME
        provider.HOME = str(tmp)
        try:
            assert provider.find_exe({}) == str(cmd)
            # явный cfg.exe (в т.ч. .cmd) важнее найденного бандла
            assert provider.find_exe({"strata_exe": str(cmd)}) == str(cmd)
        finally:
            provider.HOME = orig_home


def test_find_exe_finds_nested_terminal_cmd():
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        cmd = (Path(tmp) / "tools" / "strata" / "strata-terminal-0.1.79"
               / "bin" / "strata.cmd")
        cmd.parent.mkdir(parents=True)
        cmd.write_bytes(b"@echo off")
        orig_home = provider.HOME
        provider.HOME = str(tmp)
        try:
            assert provider.find_exe({}) == str(cmd)
        finally:
            provider.HOME = orig_home


def test_bundle_entry_prefers_bin_over_root():
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        root = Path(tmp) / "strata"
        (root / "bin").mkdir(parents=True)
        (root / "strata.exe").write_bytes(b"root")
        (root / "bin" / "strata.cmd").write_bytes(b"@echo off")
        assert provider.find_bundle_entry(str(root)) == str(root / "bin" / "strata.cmd")
        assert provider.find_bundle_entry(str(Path(tmp) / "nothing")) == ""


def test_compat_install_accepts_bin_cmd_layout():
    """Роут /api/provider/install (slate._strata_install) — тот же бандл."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("bin/strata.cmd", "@echo off")
        zf.writestr("strata.py", "# cli")
        zf.writestr("README.txt", "terminal")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        _write_pins(tmp, sha)

        def fake_download(url, dest):
            with open(dest, "wb") as fh:
                fh.write(data)

        orig_dl = slate._strata_download
        slate._strata_download = fake_download
        try:
            job = _with_home(tmp, lambda: slate._strata_install("t-cmd")
                             or slate._INSTALL_JOBS["t-cmd"])
        finally:
            slate._strata_download = orig_dl
        want = os.path.join(tmp, "tools", "strata", "bin", "strata.cmd")
        assert job["status"] == "done", job
        assert job.get("exe") == want, job


def test_find_exe_searches_nested_subdir():
    with tempfile.TemporaryDirectory(prefix="slate-prov-") as tmp:
        exe = Path(tmp) / "tools" / "strata" / "strata-0.2.30" / "strata.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"fake")
        orig_home = provider.HOME
        provider.HOME = str(tmp)
        try:
            assert provider.find_exe({}) == str(exe)
        finally:
            provider.HOME = orig_home


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
