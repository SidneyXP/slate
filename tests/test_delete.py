"""Удаление моделей: любые файлы в models/, активные — заблокированы.

Запуск: python tests\test_delete.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate_catalog as catalog  # noqa: E402


def test_deletes_strata_and_gguf_and_empty_dir():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "repo")
        os.makedirs(d)
        pack = os.path.join(d, "M.strata")
        gguf = os.path.join(d, "M-PLE-Q4.gguf")
        for p in (pack, gguf):
            with open(p, "wb") as f:
                f.write(b"12345")
        res = catalog.delete_model_files(tmp, [pack, gguf], active="")
        assert sorted(res["deleted"]) == sorted([pack, gguf]), res
        assert res["freed_bytes"] == 10, res
        assert not os.path.exists(d), "пустая папка репозитория осталась"


def test_blocks_active_and_same_series():
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "repo")
        os.makedirs(d)
        active = os.path.join(d, "M-Q4_K_M-00001-of-00002.gguf")
        mate = os.path.join(d, "M-Q4_K_M-00002-of-00002.gguf")
        for p in (active, mate):
            open(p, "wb").close()
        res = catalog.delete_model_files(tmp, [active], active=active)
        assert res["deleted"] == [] and res["blocked"], res
        res = catalog.delete_model_files(tmp, [mate], active=active)
        assert res["deleted"] == [] and res["blocked"], res
        assert os.path.exists(active) and os.path.exists(mate)


def test_rejects_outside_models_dir():
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
        p = os.path.join(other, "x.gguf")
        open(p, "wb").close()
        res = catalog.delete_model_files(tmp, [p], active="")
        assert res["deleted"] == [] and res["errors"], res
        assert os.path.exists(p)


def test_locked_file_reports_busy():
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "locked.gguf")
        with open(p, "wb"):
            res = catalog.delete_model_files(tmp, [p], active="")
        assert res["deleted"] == [], res
        assert "занят" in res["errors"][0]["error"].lower(), res
        assert os.path.exists(p), "занятый файл не должен пропасть"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
