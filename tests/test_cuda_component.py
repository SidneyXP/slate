# tests/test_cuda_component.py
"""Task 12: CUDA runtime — отдельный компонент (шестая строка раздела компонентов).

Проверяем без сети и реальных установок:
- пин: variant из pins llama.cuda + cudart-артефакт пина (FALLBACK_PINS = pins.json);
- probe: temp DLL bin/cudart64_<major>.dll и подменённый Windows version info
  (полная версия CUDA из DLL, иначе major+".x");
- latest: cudart-ассеты релиза ggml-org/llama.cpp, свежий вариант той же мажорной
  версии, доступные варианты — в notes;
- бэкап ТОЛЬКО cudart*/cublas* DLL; ggml-cuda.dll и llama-server.exe не трогаем;
- гейт: установка cuda останавливает движок и блокирует load_model (409);
- pinned требует SHA256; latest без digest — warning в задаче;
- llama-install по-прежнему несёт cudart (не меняли);
- структурные проверки UI/i18n.
"""
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_components as components  # noqa: E402
import slate  # noqa: E402

PINS = json.loads((ROOT / "installer" / "pins.json").read_text(encoding="utf-8"))

TEST_PREFIX = "slate-cuda-"


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _write_pins(tmp, data=None):
    inst = Path(tmp) / "installer"
    inst.mkdir(parents=True, exist_ok=True)
    (inst / "pins.json").write_text(json.dumps(data or PINS, ensure_ascii=False),
                                    encoding="utf-8")


def _cuda_pins(tmp, data, name="cudart-llama-bin-win-cuda-13.5-x64.zip"):
    """Пин cudart-артефакта llama на локальные байты (без сети)."""
    sha = hashlib.sha256(data).hexdigest()
    pins = json.loads(json.dumps(PINS))
    pins["prism"]["artifacts"] = [{
        "file": name, "url": "https://example.invalid/" + name,
        "sha256": sha, "extract": "bin/"}]
    _write_pins(tmp, pins)
    return pins


def _fake_download(data):
    def download(url, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
    return download


def _reset_jobs():
    components.JOBS.clear()
    components._ACTIVE["install"] = ""
    components._ACTIVE["check"] = ""


def _wait_job(job_id, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = components.JOBS.get(job_id)
        if job and job.get("status") in ("done", "failed"):
            return job
        time.sleep(0.02)
    return components.JOBS.get(job_id)


class _Attr:
    """Временная подмена атрибута модуля (без pytest monkeypatch)."""

    def __init__(self, name, value):
        self.name = name
        self.value = value

    def __enter__(self):
        self.saved = getattr(components, self.name)
        setattr(components, self.name, self.value)
        return self.saved

    def __exit__(self, *exc):
        setattr(components, self.name, self.saved)
        return False


class _Hooks:
    """Временная подмена хуков движка (в тестах движок не запускаем)."""

    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        self.saved = dict(components.get_hooks())
        components.set_hooks(**self.kw)
        return self.saved

    def __exit__(self, *exc):
        components._HOOKS.clear()
        components._HOOKS.update(self.saved)
        return False


_CUDART_ASSETS = [
    {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip",
     "url": "https://example.invalid/cudart-12.4.zip", "size": 3,
     "digest": "sha256:" + "1" * 64},
    {"name": "cudart-llama-bin-win-cuda-13.5-x64.zip",
     "url": "https://example.invalid/cudart-13.5.zip", "size": 4,
     "digest": "sha256:" + "2" * 64},
    {"name": "cudart-llama-bin-win-cuda-13.6-x64.zip",
     "url": "https://example.invalid/cudart-13.6.zip", "size": 5, "digest": ""},
    {"name": "llama-b13200-bin-win-cuda-13.5-x64.zip",
     "url": "https://example.invalid/llama.zip", "size": 9, "digest": ""},
]

_CUDA35_INFO = {"file_description": "NVIDIA CUDA Runtime, Version 13.5.37 ",
                "product_name": "NVIDIA CUDA 13.5.37 Runtime",
                "file_version": "6.14.11.13050"}


# ---------------------------------------------------------------- пин/fallback

def test_pins_cuda_variant_and_cudart_artifact():
    """Пин CUDA — variant llama.cuda + cudart-артефакт того же релиза; fallback = pins.json."""
    fallback = components.FALLBACK_PINS["prism"]
    real = PINS["prism"]
    assert fallback["cuda"] == real["cuda"], (fallback.get("cuda"), real.get("cuda"))
    assert re.fullmatch(r"\d+\.\d+", real["cuda"]), real["cuda"]
    art = [a for a in real["artifacts"] if a["file"].startswith("cudart-")]
    flat = [a for a in fallback["artifacts"] if a["file"].startswith("cudart-")]
    assert len(art) == 1 and len(flat) == 1, (art, flat)
    assert art[0] == flat[0], (art[0], flat[0])
    assert art[0]["file"] == "cudart-llama-bin-win-cuda-%s-x64.zip" % real["cuda"], art[0]
    assert art[0]["url"].endswith("/" + art[0]["file"]), art[0]
    repo = real.get("repo") or "ggml-org/llama.cpp"
    assert art[0]["url"].startswith(
        "https://github.com/%s/releases/download/%s/" % (repo, real["version"])), art[0]
    assert re.fullmatch(r"[0-9a-f]{64}", art[0]["sha256"]), art[0]
    assert art[0]["extract"] == "bin/", art[0]


# ---------------------------------------------------------------- probe

def test_probe_cuda_requires_cudart_dll_not_ggml_cuda():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "none-") as tmp:
        got = components.probe_cuda(home=tmp)
        assert got["installed"] is False and got["version"] == "", got
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "ggml-cuda.dll").write_bytes(b"ggml")
        (bin_dir / "llama-server.exe").write_bytes(b"exe")
        got = components.probe_cuda(home=tmp)
        assert got["installed"] is False and got["version"] == "", got


def test_probe_cuda_reads_temp_dlls_and_fake_version_info():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "probe-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_13.dll").write_bytes(b"fake13")
        (bin_dir / "cublas64_13.dll").write_bytes(b"fake-blas")

        def fake_info(path):
            if os.path.basename(str(path)).lower() == "cudart64_13.dll":
                return dict(_CUDA35_INFO)
            return {}

        with _Attr("_file_version_info", fake_info):
            got = components.probe_cuda(home=tmp)
        assert got["installed"] is True, got
        assert got["version"] == "13.5.37", got
        assert got["dll"] == str(bin_dir / "cudart64_13.dll"), got
        assert got["dlls"] == ["cudart64_13.dll"], got


def test_probe_cuda_falls_back_to_major_and_ignores_foreign_file_version():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "fallback-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_13.dll").write_bytes(b"fake")
        # внутренний билд NVIDIA (6.14.x) — не версия CUDA
        with _Attr("_file_version_info", lambda path: {"file_version": "6.14.11.13050"}):
            assert components.probe_cuda(home=tmp)["version"] == "13.x"
        with _Attr("_file_version_info", lambda path: {}):
            assert components.probe_cuda(home=tmp)["version"] == "13.x"
        # если fixed file version уже CUDA-образная — берём её
        with _Attr("_file_version_info", lambda path: {"file_version": "13.5.37.0"}):
            assert components.probe_cuda(home=tmp)["version"] == "13.5.37"


def test_probe_cuda_prefers_highest_major():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "major-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_12.dll").write_bytes(b"old")
        (bin_dir / "cudart64_13.dll").write_bytes(b"new")

        def fake_info(path):
            if os.path.basename(str(path)).lower() == "cudart64_13.dll":
                return dict(_CUDA35_INFO)
            return {}

        with _Attr("_file_version_info", fake_info):
            got = components.probe_cuda(home=tmp)
        assert got["version"] == "13.5.37", got
        assert got["dll"].endswith("cudart64_13.dll"), got
        assert got["dlls"] == ["cudart64_12.dll", "cudart64_13.dll"], got


# ---------------------------------------------------------------- выбор варианта

def test_check_job_stores_cuda_variants_in_cache():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "cache-") as tmp:
        _write_pins(tmp)
        orig = components.check_latest
        components.check_latest = lambda comp, home=None: {
            "version": "13.6", "assets": [_CUDART_ASSETS[2]],
            "variants": ["cuda-13.5", "cuda-13.6"], "error": ""}
        try:
            started = components.start_check(["cuda"], home=tmp)
            assert started.get("ok"), started
            job = _wait_job(started["job"])
        finally:
            components.check_latest = orig
            _reset_jobs()
        assert job and job["status"] == "done", job
        entry = components.load_cache(home=tmp)["latest"]["cuda"]
        assert entry["version"] == "13.6", entry
        assert entry["variants"] == ["cuda-13.5", "cuda-13.6"], entry


def test_cuda_major_prefers_newest_of_installed_and_pin():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "majorpin-") as tmp:
        _write_pins(tmp)
        assert components.cuda_major(home=tmp) == 13, "без DLL мажор берётся из пина 13.5"
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_12.dll").write_bytes(b"old")
        assert components.cuda_major(home=tmp) == 13, "пин 13.5 перевешивает старый 12"
        (bin_dir / "cudart64_14.dll").write_bytes(b"new")
        assert components.cuda_major(home=tmp) == 14, "новый установленный мажор важнее пина"


def test_cuda_latest_variant_same_major_and_newest():
    entry = {"assets": list(_CUDART_ASSETS)}
    pick = components.cuda_latest_choice(entry, 13)
    assert pick["variant"] == "cuda-13.6", pick
    assert pick["asset"]["name"].endswith("cuda-13.6-x64.zip"), pick

    pick = components.cuda_latest_choice({"assets": _CUDART_ASSETS[:2]}, 13)
    assert pick["variant"] == "cuda-13.5", pick

    pick = components.cuda_latest_choice({"assets": _CUDART_ASSETS[:2]}, 12)
    assert pick["variant"] == "cuda-12.4", pick

    try:
        components.cuda_latest_choice({"assets": _CUDART_ASSETS[:2]}, 14)
        raise AssertionError("нет варианта major 14 — должна быть понятная ошибка")
    except RuntimeError as exc:
        assert "14.x" in str(exc), exc
        assert "cuda-13.5" in str(exc), exc

    try:
        components.cuda_latest_choice({"assets": []}, 13)
        raise AssertionError("без cudart-ассетов должна быть ошибка")
    except RuntimeError as exc:
        assert "cudart" in str(exc).lower(), exc


def test_check_latest_cuda_reads_llama_release_and_reports_variants():
    def fake(url):
        assert url.endswith("/releases/latest"), url
        return {"tag_name": "b13200", "assets": list(_CUDART_ASSETS)}

    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "latest-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_13.dll").write_bytes(b"x")
        with _Attr("_get_json", fake):
            got = components.check_latest("cuda", home=tmp)
    assert got["error"] == "", got
    assert got["version"] == "13.6", got
    assert got["assets"][0]["name"].endswith("cuda-13.6-x64.zip"), got
    assert got["variants"] == ["cuda-12.4", "cuda-13.5", "cuda-13.6"], got


# ---------------------------------------------------------------- артефакты

def test_check_latest_cuda_falls_back_to_release_with_cudart():
    """latest бывает nightly-тегом без сборок (одна nightly-tag.txt): берём список."""
    def fake(url):
        if "/releases/latest" in url:
            return {"tag_name": "v1.1.1", "assets": [
                {"name": "nightly-tag.txt", "browser_download_url": "https://x/nightly-tag.txt",
                 "size": 1, "digest": ""}]}
        assert "releases?" in url, url
        return [{"tag_name": "b13171", "assets": list(_CUDART_ASSETS)},
                {"tag_name": "b13170", "assets": list(_CUDART_ASSETS)}]

    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "fallbackrel-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_13.dll").write_bytes(b"x")
        with _Attr("_get_json", fake):
            got = components.check_latest("cuda", home=tmp)
    assert got["error"] == "", got
    assert got["version"] == "13.6", got
    assert got["assets"][0]["name"].endswith("cuda-13.6-x64.zip"), got


def test_check_latest_cuda_reports_when_no_release_has_cudart():
    def fake(url):
        if "/releases/latest" in url:
            return {"tag_name": "v1.1.1", "assets": [
                {"name": "nightly-tag.txt", "browser_download_url": "", "size": 1, "digest": ""}]}
        return [{"tag_name": "b13171", "assets": [
            {"name": "llama-b13171-bin-win-cuda-13.5-x64.zip",
             "browser_download_url": "https://x/llama.zip", "size": 1, "digest": ""}]}]

    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "nocudart-") as tmp:
        with _Attr("_get_json", fake):
            got = components.check_latest("cuda", home=tmp)
    assert got["version"] == "" and got["error"], got
    assert "cudart" in got["error"].lower(), got


def test_cuda_artifact_pinned_follows_llama_cuda_pin():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "art-") as tmp:
        _write_pins(tmp)
        art = components.cuda_artifact(tmp, "pinned")
        want = [a for a in PINS["prism"]["artifacts"] if a["file"].startswith("cudart-")][0]
        assert art["name"] == want["file"], art
        assert art["sha256"] == want["sha256"], art
        assert art["extract"] == "bin/", art

        # порядок артефактов не решает: вариант берётся по pins llama.cuda
        pins = json.loads(json.dumps(PINS))
        cudart = [a for a in pins["prism"]["artifacts"] if a["file"].startswith("cudart-")][0]
        other = dict(cudart, file="cudart-llama-bin-win-cuda-12.4-x64.zip",
                     url="https://example.invalid/cudart-12.4.zip")
        pins["prism"]["artifacts"] = [other, cudart]
        _write_pins(tmp, pins)
        assert components.cuda_artifact(tmp, "pinned")["name"] == cudart["file"]


def test_cuda_artifact_pinned_requires_sha256():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "nosha-") as tmp:
        bad = json.loads(json.dumps(PINS))
        for art in bad["prism"]["artifacts"]:
            if art["file"].startswith("cudart-"):
                art["sha256"] = ""
        _write_pins(tmp, bad)
        try:
            components.cuda_artifact(tmp, "pinned")
            raise AssertionError("пин без sha256 должен падать")
        except RuntimeError as exc:
            assert "sha256" in str(exc).lower(), exc


def test_cuda_artifact_latest_uses_cached_asset_digest():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "latart-") as tmp:
        entry = {"version": "13.6", "assets": [_CUDART_ASSETS[2]], "error": ""}
        art = components.cuda_artifact(tmp, "latest", entry)
        assert art["name"].endswith("cuda-13.6-x64.zip"), art
        assert art["sha256"] == "", "digest ассета не отдан — SHA256 пустой (warning в job)"
        entry = {"version": "13.5", "assets": [_CUDART_ASSETS[1]], "error": ""}
        art = components.cuda_artifact(tmp, "latest", entry)
        assert art["sha256"] == "2" * 64, art


# ---------------------------------------------------------------- бэкап

def test_cuda_backup_only_cudart_and_cublas_dlls():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "bak-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        files = {"cudart64_13.dll": b"rt", "cublas64_13.dll": b"blas",
                 "cublasLt64_13.dll": b"blaslt", "ggml-cuda.dll": b"ggml",
                 "llama-server.exe": b"exe", "ggml-base.dll": b"base"}
        for name, data in files.items():
            (bin_dir / name).write_bytes(data)
        want = ["cublas64_13.dll", "cublasLt64_13.dll", "cudart64_13.dll"]
        assert components.cuda_dll_files(str(bin_dir)) == want

        backup = components._backup_cuda_dlls(str(bin_dir))
        assert backup["files"] == want, backup
        assert os.path.basename(backup["dir"]).startswith("bin.backup-"), backup
        assert sorted(os.listdir(backup["dir"])) == want, backup
        for name in want:
            assert (bin_dir / name).read_bytes() == files[name], name
            assert (Path(backup["dir"]) / name).read_bytes() == files[name], name
        assert not (Path(backup["dir"]) / "ggml-cuda.dll").exists()
        assert (bin_dir / "ggml-cuda.dll").read_bytes() == b"ggml"

    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "bakempty-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "llama-server.exe").write_bytes(b"exe")
        assert components._backup_cuda_dlls(str(bin_dir)) == {"dir": "", "files": []}


# ---------------------------------------------------------------- install

def test_install_cuda_pinned_stops_engine_backs_up_and_keeps_ggml():
    calls = []
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "inst-") as tmp:
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_12.dll").write_bytes(b"old-rt")
        (bin_dir / "ggml-cuda.dll").write_bytes(b"ggml-cuda")
        (bin_dir / "llama-server.exe").write_bytes(b"exe")
        data = _zip_bytes({"cudart64_13.dll": b"new-rt", "cublas64_13.dll": b"new-blas"})
        _cuda_pins(tmp, data)
        _reset_jobs()
        try:
            with _Attr("_download", _fake_download(data)), \
                    _Hooks(stop_llama=lambda: calls.append("stop") or {"stopped": True}):
                started = components.start_install("cuda", "pinned", home=tmp)
                assert started.get("ok"), started
                job = _wait_job(started["job"])
        finally:
            _reset_jobs()
        assert job["status"] == "done", job
        assert calls == ["stop"], calls
        assert (bin_dir / "cudart64_13.dll").read_bytes() == b"new-rt"
        assert (bin_dir / "cublas64_13.dll").read_bytes() == b"new-blas"
        # старый runtime и файлы llama.cpp не тронуты
        assert (bin_dir / "cudart64_12.dll").read_bytes() == b"old-rt"
        assert (bin_dir / "ggml-cuda.dll").read_bytes() == b"ggml-cuda"
        assert (bin_dir / "llama-server.exe").read_bytes() == b"exe"
        backups = list(Path(tmp).glob("bin.backup-*"))
        assert len(backups) == 1, backups
        assert sorted(p.name for p in backups[0].iterdir()) == ["cudart64_12.dll"]
        assert job["result"]["engine_started"] is False, job["result"]
        assert any("не запускаю" in line for line in job["log"]), job["log"]


def test_install_cuda_latest_without_digest_warns():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "latw-") as tmp:
        _write_pins(tmp)
        data = _zip_bytes({"cudart64_13.dll": b"new"})
        state = Path(tmp) / "monitor"
        state.mkdir()
        (state / "components-state.json").write_text(json.dumps({"latest": {"cuda": {
            "checked_at": time.time(), "version": "13.6",
            "assets": [{"name": "cudart-llama-bin-win-cuda-13.6-x64.zip",
                        "url": "https://example.invalid/cudart-13.6.zip",
                        "size": len(data), "digest": ""}],
            "variants": ["cuda-13.6"], "error": ""}}}), encoding="utf-8")
        job = {"id": "cuda-latest", "kind": "install", "component": "cuda", "log": []}
        with _Attr("_download", _fake_download(data)), \
                _Hooks(stop_llama=lambda: {"stopped": True}):
            info = components._install_cuda(job, "latest", tmp)
        assert info["engine_started"] is False, info
        assert (Path(tmp) / "bin" / "cudart64_13.dll").read_bytes() == b"new"
        assert not list(Path(tmp).glob("bin.backup-*")), "нечего бэкапить — каталога нет"
        assert "SHA256" in job.get("warning", ""), job
        assert any("целостность не проверена" in x for x in job["log"]), job


def test_start_install_cuda_pinned_rejects_pin_without_sha():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "startnosha-") as tmp:
        bad = json.loads(json.dumps(PINS))
        for art in bad["prism"]["artifacts"]:
            if art["file"].startswith("cudart-"):
                art["sha256"] = ""
        _write_pins(tmp, bad)
        _reset_jobs()
        try:
            got = components.start_install("cuda", "pinned", home=tmp)
        finally:
            _reset_jobs()
        assert got.get("error") and "sha256" in got["error"].lower(), got


def test_start_install_cuda_latest_requires_check():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "needcheck-") as tmp:
        _write_pins(tmp)
        _reset_jobs()
        try:
            got = components.start_install("cuda", "latest", home=tmp)
        finally:
            _reset_jobs()
        assert got.get("error") and "проверьте обновление" in got["error"], got


def test_llama_pinned_install_still_bundles_cudart():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "llama-") as tmp:
        _write_pins(tmp)
        with _Attr("_has_nvidia", lambda: True):
            arts = components.llama_artifacts(tmp, "pinned")
        names = [a["name"] for a in arts]
        assert any(n.startswith("llama-") and "cuda" in n for n in names), names
        assert any(n.startswith("cudart-") for n in names), names


# ---------------------------------------------------------------- гейт

def test_cuda_is_engine_component_and_blocks_load_model():
    assert "cuda" in components.ENGINE_COMPONENTS
    assert components.BY_ID["cuda"]["engine"] is True
    _reset_jobs()
    job = components._new_job("install", component="cuda", target="pinned")
    try:
        assert components.engine_job_running() is job
        res = slate.load_model(r"C:\nope\model.gguf", confirm=True)
        assert res.get("code") == 409, res
        assert "идёт установка компонента" in res["error"], res
        assert "cuda" in res["error"], res
    finally:
        components._set_job(job, status="done", message="готово")
        _reset_jobs()


# ---------------------------------------------------------------- сводка/UI

def test_list_components_cuda_row_status_and_notes():
    with tempfile.TemporaryDirectory(prefix=TEST_PREFIX + "list-") as tmp:
        _write_pins(tmp)
        rows = {x["id"]: x for x in components.list_components(home=tmp)["components"]}
        assert list(rows)[-1] == "cuda", list(rows)
        cuda = rows["cuda"]
        assert cuda["title"] == "CUDA (runtime llama.cpp)", cuda
        assert cuda["desc"] == ("cudart/cublas DLL для GPU-оффлоада; "
                                "без них llama.cpp работает в CPU-режиме"), cuda
        assert cuda["installed"] is False and cuda["status"] == "missing", cuda
        assert cuda["pinned_version"] == PINS["prism"]["cuda"], cuda
        notes = " ".join(cuda["notes"])
        assert "движок" in notes and "bin.backup" in notes, notes

        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "cudart64_13.dll").write_bytes(b"fake")
        with _Attr("_file_version_info", lambda path: dict(_CUDA35_INFO)):
            cuda = {x["id"]: x for x in
                    components.list_components(home=tmp)["components"]}["cuda"]
        assert cuda["installed"] is True and cuda["installed_version"] == "13.5.37", cuda
        assert cuda["status"] == "installed", cuda

        state = Path(tmp) / "monitor"
        state.mkdir(exist_ok=True)
        (state / "components-state.json").write_text(json.dumps({"latest": {"cuda": {
            "checked_at": time.time(), "version": "13.6",
            "assets": [_CUDART_ASSETS[2]],
            "variants": ["cuda-13.5", "cuda-13.6"], "error": ""}}}), encoding="utf-8")
        with _Attr("_file_version_info", lambda path: dict(_CUDA35_INFO)):
            cuda = {x["id"]: x for x in
                    components.list_components(home=tmp)["components"]}["cuda"]
        assert cuda["status"] == "update-available", cuda
        assert cuda["latest_version"] == "13.6", cuda
        assert "cuda-13.6" in " ".join(cuda["notes"]), cuda["notes"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("CUDA COMPONENT TESTS OK")