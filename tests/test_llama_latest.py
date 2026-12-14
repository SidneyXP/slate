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


# ---------------------------------------------------------------- latest: cudart

def test_cuda_variant_norm_helper():
    assert components.cuda_variant_norm("cuda-13.5") == "13.5"
    assert components.cuda_variant_norm(" CUDA-13.5 ") == "13.5"
    assert components.cuda_variant_norm("13.5") == "13.5"
    assert components.cuda_variant_norm("cuda-12.4") == "12.4"
    assert components.cuda_variant_norm("") == ""
    assert components.cuda_variant_norm(None) == ""


def test_llama_latest_artifacts_include_matching_cudart():
    """Fix-round: latest llama обязан ставить cudart-архив вместе с движком."""
    with _Attr("_has_nvidia", lambda: True):
        arts = components.llama_artifacts(str(ROOT), "latest",
                                          {"assets": list(LLAMA_ASSETS)})
    names = [a["name"] for a in arts]
    assert "llama-b13146-bin-win-cuda-13.5-x64.zip" in names, names
    assert "cudart-llama-bin-win-cuda-13.5-x64.zip" in names, names


def test_llama_latest_artifacts_skip_mismatched_cudart_variant():
    assets = [LLAMA_ASSETS[0],
              {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip",
               "browser_download_url": "https://example.invalid/cudart-12.4.zip",
               "size": 5, "digest": "sha256:" + "e" * 64},
              LLAMA_ASSETS[2]]
    with _Attr("_has_nvidia", lambda: True):
        arts = components.llama_artifacts(str(ROOT), "latest", {"assets": assets})
    names = [a["name"] for a in arts]
    assert names == ["llama-b13146-bin-win-cuda-13.5-x64.zip"], names


def test_llama_latest_artifacts_cudart_follows_chosen_build():
    """Пина 13.5 нет в релизе: движок берётся самый свежий, cudart — под него."""
    main12 = {"name": "llama-b13146-bin-win-cuda-12.4-x64.zip",
              "browser_download_url": "https://example.invalid/llama-12.4.zip",
              "size": 10, "digest": "sha256:" + "f" * 64}
    cud12 = {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip",
             "browser_download_url": "https://example.invalid/cudart-12.4.zip",
             "size": 5, "digest": "sha256:" + "e" * 64}
    with _Attr("_has_nvidia", lambda: True):
        arts = components.llama_artifacts(str(ROOT), "latest",
                                          {"assets": [main12, cud12, LLAMA_ASSETS[2]]})
    assert [a["name"] for a in arts] == [main12["name"], cud12["name"]], arts


def test_llama_latest_comes_from_pinned_repo():
    """Обновление идёт из репозитория пина: форк PrismML, а не upstream.

    Иначе «обновить» поставило бы сборку ggml-org, которая не читает PQ2_0.
    """
    urls = []

    def fake(url):
        urls.append(url)
        return {"tag_name": "prism-b12400-abcdef1", "assets": list(LLAMA_ASSETS)}

    with _Attr("_get_json", fake):
        got = components.check_latest("llama")
    assert got["version"] == "prism-b12400-abcdef1", got
    assert urls and "PrismML-Eng/llama.cpp" in urls[0], urls
    assert components.llama_repo(str(ROOT)) == "PrismML-Eng/llama.cpp"
    assert components.parse_version("prism-b12400-abcdef1") == ("llama", 12400, "")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("LLAMA LATEST TESTS OK")