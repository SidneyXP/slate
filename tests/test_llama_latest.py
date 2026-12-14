# tests/test_llama_latest.py
"""Fix-round Task 12: latest llama.cpp не должен цепляться за плейсхолдер-релиз.

Живой GitHub: `releases/latest` у ggml-org/llama.cpp = `v1.1.1`, у которого
единственный ассет — `nightly-tag.txt` (ночной маркер, бинарников нет). Раньше
check_latest("llama") отдавал версию v1.1.1 с пустыми assets, и latest-путь
установки/обновления ломался.

Проверяем без сети (подмена _get_json):
- latest-плейсхолдер + список релизов -> берётся свежий релиз с bin-ассетами;
- latest уже с bin-ассетами -> один запрос, список не дёргаем;
- все релизы-плейсхолдеры -> мягкая ошибка в поле error (без исключения).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_components as components  # noqa: E402

PLACEHOLDER = {"tag_name": "v1.1.1", "assets": [
    {"name": "nightly-tag.txt", "browser_download_url": "https://example.invalid/nightly-tag.txt",
     "size": 1, "digest": ""}]}

LLAMA_ASSETS = [
    {"name": "llama-b13146-bin-win-cuda-13.5-x64.zip",
     "browser_download_url": "https://example.invalid/llama-cuda.zip",
     "size": 10, "digest": "sha256:" + "a" * 64},
    {"name": "cudart-llama-bin-win-cuda-13.5-x64.zip",
     "browser_download_url": "https://example.invalid/cudart.zip",
     "size": 5, "digest": "sha256:" + "b" * 64},
    {"name": "llama-b13146-bin-win-cpu-x64.zip",
     "browser_download_url": "https://example.invalid/llama-cpu.zip",
     "size": 10, "digest": "sha256:" + "c" * 64},
]

MAC_ASSETS = [
    {"name": "llama-b13150-bin-macos-arm64.tar.gz",
     "browser_download_url": "https://example.invalid/llama-macos.tar.gz",
     "size": 10, "digest": "sha256:" + "d" * 64},
]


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


def test_llama_latest_skips_placeholder_release():
    urls = []

    def fake(url):
        urls.append(url)
        if url.endswith("/releases/latest"):
            return PLACEHOLDER
        assert "releases?per_page=30" in url, url
        return [{"tag_name": "b13146", "assets": list(LLAMA_ASSETS)},
                {"tag_name": "b13145", "assets": list(LLAMA_ASSETS)}]

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["error"] == "", got
    assert got["version"] == "b13146", got
    names = [a["name"] for a in got["assets"]]
    assert "llama-b13146-bin-win-cuda-13.5-x64.zip" in names, names
    assert "cudart-llama-bin-win-cuda-13.5-x64.zip" in names, names
    assert len(urls) == 2, urls


def test_llama_latest_with_assets_does_not_fetch_release_list():
    calls = []

    def fake(url):
        calls.append(url)
        assert url.endswith("/releases/latest"), "лишний запрос: " + url
        return {"tag_name": "b13200", "assets": list(LLAMA_ASSETS)}

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["version"] == "b13200", got
    assert got["assets"] and got["error"] == "", got
    assert len(calls) == 1, calls


def test_llama_latest_all_placeholder_is_graceful():
    def fake(url):
        if url.endswith("/releases/latest"):
            return PLACEHOLDER
        return [PLACEHOLDER, {"tag_name": "b13146", "assets": []}]

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["version"] == "", got
    assert got["assets"] == [], got
    assert got["error"], got
    assert "сборок" in got["error"].lower(), got


def test_llama_latest_accepts_macos_bin_release():
    def fake(url):
        if url.endswith("/releases/latest"):
            return PLACEHOLDER
        return [{"tag_name": "b13150", "assets": list(MAC_ASSETS)}]

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["error"] == "", got
    assert got["version"] == "b13150", got
    assert [a["name"] for a in got["assets"]] == ["llama-b13150-bin-macos-arm64.tar.gz"], got


def test_llama_latest_network_error_stays_in_error_field():
    def fake(url):
        raise RuntimeError("HTTP 403: rate limit")

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["version"] == "" and got["assets"] == [], got
    assert "rate limit" in got["error"].lower(), got


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("LLAMA LATEST TESTS OK")