# tests/test_mac_engines.py
"""macOS-половина четырёх движков: пины по id, миграция, матрица платформ и каталоги.

Без сети и без установки на Mac: пины читаются как данные, fetch-runtime.py
запускается только в --dry-run. Запуск: python tests\\test_mac_engines.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_engines as engines  # noqa: E402

PINS_PATH = ROOT / "installer" / "pins-mac.json"
LEGACY_PATH = ROOT / "tests" / "fixtures" / "pins-mac-legacy.json"
SCRIPT = ROOT / "scripts" / "fetch-runtime.py"
PINS = json.loads(PINS_PATH.read_text(encoding="utf-8"))
LEGACY = json.loads(LEGACY_PATH.read_text(encoding="utf-8"))


def _run(args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, str(SCRIPT)] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)


def test_pins_mac_keys_are_engine_ids():
    for eid in engines.ids():
        if engines.get(eid)["build"] == "none":
            continue                       # ik_llama: официальных сборок нет
        assert eid in PINS, "нет пина для движка %s" % eid
        assert PINS[eid]["repo"] == engines.repo(engines.get(eid)), eid
        assert PINS[eid]["version"], eid
        for art in PINS[eid]["artifacts"]:
            assert art["arch"] in ("arm64", "x64"), art
            assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art
            assert art["url"].startswith("https://github.com/"), art
    assert "python" in PINS
    assert "llama" not in PINS, "старый ключ llama должен быть переименован в prism"


def test_upstream_pin_is_arm64_only_and_matches_github_api():
    up = PINS["upstream"]
    assert up["version"] == "b13265"
    arts = {a["arch"]: a for a in up["artifacts"]}
    assert list(arts) == ["arm64"], list(arts)   # x64-ассета в релизе b13265 нет
    art = arts["arm64"]
    assert art["file"] == "llama-b13265-bin-macos-arm64.tar.gz"
    assert art["sha256"] == ("aad699da2ec80e62944588d90d88f83eae466481a78e"
                             "5556c3caffd3f3a56cf7")
    assert art["extract"] == "engines/upstream/"


def test_prism_pin_has_both_mac_arches():
    assert PINS["prism"]["version"] == "prism-b12368-cefef7c"
    arts = {a["arch"]: a for a in PINS["prism"]["artifacts"]}
    assert {"arm64", "x64"} <= set(arts), arts
    assert arts["arm64"]["extract"] == "bin/"


def test_registry_platform_and_arch_matrix():
    prism = engines.get("prism")
    upstream = engines.get("upstream")
    strata = engines.get("strata")
    ik = engines.get("ik_llama")
    # Apple Silicon: все три сборки; Intel: только prism (у upstream и Strata
    # macOS-ассета x64 нет — по релизу/документации вендора)
    assert engines.supported(prism, "darwin", "arm64") is True
    assert engines.supported(prism, "darwin", "x64") is True
    assert engines.supported(upstream, "darwin", "arm64") is True
    assert engines.supported(upstream, "darwin", "x64") is False
    assert engines.supported(strata, "darwin", "arm64") is True
    assert engines.supported(strata, "darwin", "x64") is False
    assert engines.supported(ik, "darwin", "arm64") is False
    # Windows-поведение не изменилось
    assert engines.supported(prism, "nt", "x64") is True
    assert engines.supported(upstream, "nt", "x64") is True


def test_engine_dirs_from_home_for_mac_install():
    home = os.path.join("Users", "u", "Applications", "Slate")
    assert engines.dir_path(engines.get("prism"), home) == os.path.join(home, "bin")
    assert engines.dir_path(engines.get("upstream"), home) == os.path.join(
        home, "engines", "upstream")
    assert engines.dir_path(engines.get("strata"), home) == os.path.join(
        home, "tools", "strata")
    paths = [os.path.normcase(p) for p in engines.dirs(home).values()]
    assert len(set(paths)) == 4
    for i, one in enumerate(paths):
        for two in paths[i + 1:]:
            assert not (one.startswith(two + os.sep) or two.startswith(one + os.sep))


def test_legacy_pins_migrate_without_downgrade():
    assert "llama" in LEGACY and "prism" not in LEGACY
    assert LEGACY["llama"]["version"] == PINS["prism"]["version"]
    with tempfile.TemporaryDirectory(prefix="slate-mac-legacy-") as tmp:
        got = _run(["--install-dir", str(Path(tmp) / "i"), "--pins", str(LEGACY_PATH),
                    "--platform", "darwin", "--arch", "arm64",
                    "--components", "llama,python,strata", "--dry-run"])
        assert got.returncode == 0, got.stderr
        assert "ПЛАН prism" in got.stderr, got.stderr
        assert "ПЛАН llama " not in got.stderr, got.stderr
        assert "ПЛАН python" in got.stderr and "ПЛАН strata" in got.stderr, got.stderr


def test_fetch_runtime_uses_registry_catalogs():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "registry_module" in source and "registry.dir_path" in source, \
        "fetch-runtime должен брать каталоги движков из реестра"
    assert "LEGACY_COMPONENTS" in source and "\"llama\": \"prism\"" in source, \
        "миграция старого ключа llama -> prism"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("MAC ENGINES TESTS OK")
