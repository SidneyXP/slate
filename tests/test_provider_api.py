"""Task 4: API /api/provider (GET/POST), test, install job."""
import sys
import time
import os
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monitor"))
import slate  # noqa: E402


def test_provider_apply_requires_confirm():
    st, res = slate.provider_apply({"provider": "strata"})
    assert st == 400, (st, res)
    assert "подтверждение" in res["error"]["message"], res


def test_provider_apply_rejects_bad_provider():
    st, res = slate.provider_apply({"provider": "foo", "confirm": True})
    assert st == 400, (st, res)
    assert "provider должен быть" in res["error"]["message"], res


def test_provider_apply_rejects_bad_port():
    st, res = slate.provider_apply({"provider": "strata", "confirm": True, "strata_port": 0})
    assert st == 400, (st, res)
    st, res = slate.provider_apply({"provider": "strata", "confirm": True, "strata_port": 70000})
    assert st == 400, (st, res)


def test_provider_apply_rejects_missing_exe():
    st, res = slate.provider_apply({"provider": "strata", "confirm": True,
                                    "strata_exe": r"C:\nope\strata.exe"})
    assert st == 400, (st, res)
    assert "exe не найден" in res["error"]["message"], res


def test_provider_status_shape():
    # Контракт "exe нет" не зависит от установленной Strata/live HOME:
    # find_exe подменён, проба провайдера не ходит в порт и не запускает CLI.
    orig_find = slate.provider.find_exe
    orig_probe = slate._strata_probe
    slate.provider.find_exe = lambda cfg, home=None: ""
    slate._strata_probe = lambda prov: ({}, False, False, False)
    try:
        res = slate.provider_status()
    finally:
        slate.provider.find_exe = orig_find
        slate._strata_probe = orig_probe
    for k in ("config", "exe", "installed", "running", "version", "model", "key_set"):
        assert k in res, k
    assert res["installed"] is False
    assert res["running"] is False


def test_provider_install_registers_job():
    # сеть фейковая: скачивание пин-артефакта подменяется офлайн-ошибкой,
    # распаковка тоже заглушена. HOME — временный, live-дерево не трогаем.
    # (успешный путь с фейковым zip + SHA256 — в test_strata_provision.py)
    def offline(url, dest):
        raise OSError("сеть недоступна (тест)")

    def no_extract(src, dest, strip_root=""):
        raise AssertionError("распаковка не должна вызываться: скачивание офлайн")

    with tempfile.TemporaryDirectory(prefix="slate-prov-api-") as home:
        orig_home = slate.HOME
        orig_dl = slate._strata_download
        orig_extract = slate.components.extract_archive
        slate.HOME = home
        slate._strata_download = offline
        slate.components.extract_archive = no_extract
        rid = None
        try:
            res = slate.api_provider_install()
            assert res.get("ok") is True and res.get("job"), res
            rid = res["job"]
            for _ in range(100):
                job = slate._INSTALL_JOBS.get(rid)
                if job and job.get("status") in ("done", "failed"):
                    break
                time.sleep(0.1)
            job = slate._INSTALL_JOBS.get(rid)
            assert job is not None and job.get("status") == "failed", job
            assert "артефакт" in job.get("error", ""), job
            # ни одного установленного файла в изолированном HOME
            target = Path(home) / "tools" / "strata"
            assert not any(p.is_file() for p in target.rglob("*")), \
                "офлайн-установка не должна создавать файлы Strata"
        finally:
            slate.HOME = orig_home
            slate._strata_download = orig_dl
            slate.components.extract_archive = orig_extract
            if rid:
                slate._INSTALL_JOBS.pop(rid, None)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
