"""Task 4: API /api/provider (GET/POST), test, install job."""
import sys
import time
import os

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
    res = slate.provider_status()
    for k in ("config", "exe", "installed", "running", "version", "model", "key_set"):
        assert k in res, k
    assert res["installed"] is False


def test_provider_install_registers_job():
    # сеть фейковая: скачивание пин-артефакта подменяется офлайн-ошибкой
    # (успешный путь с фейковым zip + SHA256 — в test_strata_provision.py)
    def offline(url, dest):
        raise OSError("сеть недоступна (тест)")

    orig_dl = slate._strata_download
    slate._strata_download = offline
    try:
        res = slate.api_provider_install()
        assert res.get("ok") is True and res.get("job"), res
        rid = res["job"]
        for _ in range(100):
            job = slate._INSTALL_JOBS.get(rid)
            if job and job.get("status") in ("done", "failed"):
                break
            time.sleep(0.1)
    finally:
        slate._strata_download = orig_dl
    job = slate._INSTALL_JOBS.get(rid)
    assert job is not None and job.get("status") == "failed", job
    assert "артефакт" in job.get("error", ""), job


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
