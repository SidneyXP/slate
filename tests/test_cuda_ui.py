# tests/test_cuda_ui.py
"""Task 12: строка CUDA в UI — confirm-текст, i18n-ключи, шапка раздела.

Строка рендерится из реестра компонентов, но текст подтверждения и переводы
живут в setup.js/i18n.js: проверяем, что установка/обновление CUDA честно
предупреждает об остановке движка и что в EN-режиме нет русских огрызков.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_setup_ui_cuda_row_confirm_and_i18n():
    js = (ROOT / "monitor" / "web" / "setup.js").read_text(encoding="utf-8")
    i18n = (ROOT / "monitor" / "web" / "i18n.js").read_text(encoding="utf-8")
    html = (ROOT / "monitor" / "web" / "setup.html").read_text(encoding="utf-8")
    assert 'it.id === "cuda"' in js, "confirm-диалог CUDA должен обрабатываться явно"
    lines = [
        "Движок будет остановлен: DLL CUDA заняты работающим llama-server.",
        "Прежние cudart/cublas DLL сохранятся в bin.backup-<ts>.",
        "После установки движок не запустится сам: загрузите модель, "
        "чтобы поднять llama.cpp.",
    ]
    for line in lines:
        assert line in js, "нет строки подтверждения CUDA: " + line
        assert ('"%s"' % line) in i18n, "нет i18n-ключа: " + line
    keys = [
        "CUDA (runtime llama.cpp)",
        "cudart/cublas DLL для GPU-оффлоада; без них llama.cpp работает в CPU-режиме",
        "обновление останавливает движок (DLL заняты llama-server)",
        "cudart/cublas DLL сохраняются в bin.backup-<ts>",
        "ggml-cuda.dll приходит со сборкой llama.cpp",
    ]
    for key in keys:
        assert ('"%s"' % key) in i18n, "нет i18n-ключа: " + key
    assert '["вариант", "variants"]' in i18n, "варианты в notes должны переводиться"
    # шапка раздела: движок останавливают и llama.cpp, и CUDA
    assert "только при обновлении llama.cpp и CUDA" in html, html
    assert "только при обновлении llama.cpp и CUDA" in i18n, "нет i18n-ключа шапки"
    # кнопки запуска/остановки движка не возвращаем
    for bad in ("data-engine-start", "data-engine-stop", "data-engine-restart"):
        assert bad not in js and bad not in html, bad


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("CUDA UI TESTS OK")