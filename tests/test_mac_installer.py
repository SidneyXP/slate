# tests/test_mac_installer.py
"""Task 14b: mac-установщик — пины, plist, install/uninstall (структурно).

Без macOS и без запуска: проверяем файлы как данные.
- installer/pins-mac.json: arm64/x64 варианты, формат SHA256, Strata без x64 и
  с примечанием об отставании mac-ревизии;
- org.slate.panel.plist.tpl: Label/RunAtLoad/KeepAlive/логи/ProgramArguments
  (plistlib — настоящий разбор XML);
- install.command: без root/sudo, pinned fetch-runtime, python.path,
  slate-run.sh, LaunchAgent, runtime-state не стирается;
- uninstall.command: launchctl bootout/unload, удаляет код, сохраняет
  settings/state/provider/models/logs, --remove-data удаляет всё;
- README: Gatekeeper, arm64/x64, lag Strata, движок из signed feed, трей — 14d.
"""
import json
import plistlib
import re
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "installer" / "mac"
PINS = ROOT / "installer" / "pins-mac.json"

STATE_FILES = ("slate.settings.json", "slate.state.json", "model-settings.json",
               "provider.json", "components-state.json", "api.key")
STATE_DIRS = ("models/", "logs/", "runtime/", "bin/", "tools/")


def _read(path):
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------- пины

def test_pins_mac_schema_sha_and_arch():
    data = json.loads(_read(PINS))
    assert data.get("platform") == "macos", data.get("platform")
    assert "pins.json" in data.get("_source_of_truth", ""), \
        "должно быть документировано разделение pins-mac.json / pins.json"
    for comp in ("prism", "upstream", "python", "strata"):
        spec = data[comp]
        assert spec["version"], comp
        arts = spec["artifacts"]
        assert arts, comp
        for art in arts:
            assert art["arch"] in ("arm64", "x64"), art
            assert art["url"].startswith("https://github.com/"), art
            assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"]), art
            assert art["file"].endswith((".tar.gz", ".tgz")), art
            assert urllib.parse.unquote(art["url"]).endswith(art["file"]), art
            assert isinstance(art["bytes"], int) and art["bytes"] > 0, art
            assert art["extract"] in ("bin/", "engines/upstream/", "runtime/python/", "tools/strata/"), art
    prism = {a["arch"]: a for a in data["prism"]["artifacts"]}
    assert set(prism) == {"arm64", "x64"}, prism
    assert prism["arm64"]["sha256"] == \
        "374fed1bdc94e078476e3c4eb9d83a2747cec2c132e591d41292141a8da80a6f"
    assert prism["arm64"]["bytes"] == 13241355
    assert prism["x64"]["sha256"] == \
        "71d60489bc97b4ccd8a6da9d705997383235a863693f7c14966824088395702b"
    py = {a["arch"]: a for a in data["python"]["artifacts"]}
    assert set(py) == {"arm64", "x64"}, py
    assert "aarch64-apple-darwin" in py["arm64"]["file"], py["arm64"]
    assert "x86_64-apple-darwin" in py["x64"]["file"], py["x64"]
    assert py["arm64"]["sha256"] == \
        "137a78fae17e63f1e099bb4efb721bcdd71325ad56bb2d548611a641e794f26f"


def test_pins_mac_strata_arm64_only_and_lag_note():
    data = json.loads(_read(PINS))
    strata = data["strata"]
    arts = strata["artifacts"]
    assert [a["arch"] for a in arts] == ["arm64"], arts
    assert arts[0]["file"] == "strata-control-0.1.77-macos-arm64.tar.gz", arts[0]
    assert arts[0]["sha256"] == \
        "0bc5d71cad5a5a1ec324878bb16538413d9d5725e549c46a070baafdb90f7566"
    assert arts[0]["bytes"] == 43839840
    assert strata["engine"] == "0.1.77", strata
    lag = strata.get("_mac_lag", "")
    assert "0.1.79" in lag and "отстаёт" in lag, lag
    assert "signed feed" in strata.get("_engine", "").lower() or \
        "подписанного feed" in strata.get("_engine", ""), strata.get("_engine")


# ---------------------------------------------------------------- plist

def test_launch_agent_template_is_valid_plist():
    text = _read(MAC / "org.slate.panel.plist.tpl")
    assert "__SLATE_HOME__" in text
    data = plistlib.loads(text.replace("__SLATE_HOME__", "/Users/tester/Applications/Slate")
                          .encode("utf-8"))
    assert data["Label"] == "org.slate.panel", data
    assert data["RunAtLoad"] is True, data
    assert data["KeepAlive"] is False, data
    assert data["ProgramArguments"][0] == \
        "/Users/tester/Applications/Slate/slate-run.sh", data
    assert data["WorkingDirectory"] == "/Users/tester/Applications/Slate/monitor", data
    assert data["EnvironmentVariables"]["SLATE_HOME"] == \
        "/Users/tester/Applications/Slate", data
    assert data["StandardOutPath"].startswith("/Users/tester/Applications/Slate/logs/"), data
    assert data["StandardErrorPath"].startswith("/Users/tester/Applications/Slate/logs/"), data


# ---------------------------------------------------------------- install.command

def test_install_command_no_root_and_pinned_runtime():
    text = _read(MAC / "install.command")
    assert text.startswith("#!/bin/bash"), text[:40]
    assert "id -u" in text and "-eq 0" in text, "нет проверки root"
    assert "root" in text and "sudo" in text, "пользователю должно объясняться про root/sudo"
    assert not re.search(r"(?m)^\s*sudo\b", text), "install.command не должен звать sudo"
    assert "scripts/fetch-runtime.py" in text
    assert "installer/pins-mac.json" in text
    assert "--platform darwin" in text and "--components prism,upstream,python,strata" in text
    assert "python.path" in text and "slate-run.sh" in text
    assert "org.slate.panel.plist.tpl" in text and "plutil -lint" in text
    assert "launchctl load -w" in text
    assert "launchctl bootout" in text and "launchctl unload" in text
    assert "~/Applications/Slate" not in text or "$HOME/Applications/Slate" in text
    assert 'SLATE_HOME="${SLATE_HOME:-$HOME/Applications/Slate}"' in text
    # логика запуска: python из python.path, cd в monitor, лог logs/slate.out
    assert "slate.py --port 8090" in text
    assert 'logs/slate.out' in text


def test_install_command_installs_psutil_into_pinned_python():
    """Без psutil аппаратная статистика и вердикты «влезает ли квант» нулевые."""
    text = _read(MAC / "install.command")
    assert 'import psutil' in text
    assert "-m pip install --quiet psutil" in text
    assert text.index('import psutil') < text.index("--- 4. slate-run.sh"), \
        "psutil должен ставиться после pinned Python и до slate-run.sh"


def test_install_command_preserves_runtime_state():
    text = _read(MAC / "install.command")
    assert "rsync" in text and "--delete" in text
    # install копирует только monitor/, поэтому api.key (корень) вне его охвата
    for name in STATE_FILES[:-1]:
        assert name in text, "install.command должен исключать state-файл " + name
    for pattern in ("*.bat", "*.ini", "*.log", "*.out", "__pycache__"):
        assert "--exclude '%s'" % pattern in text, pattern


# ---------------------------------------------------------------- uninstall.command

def test_uninstall_command_stops_agent_and_removes_code_only():
    text = _read(MAC / "uninstall.command")
    assert text.startswith("#!/bin/bash"), text[:40]
    assert "launchctl bootout" in text and "launchctl unload" in text, text
    assert "--remove-data" in text and "--yes" in text
    assert "monitor/*.py" in text and "monitor/web" in text
    assert "slate-run.sh" in text and "python.path" in text
    assert "rm -rf \"$SLATE_HOME\"" in text, "полное удаление — только по --remove-data"
    # до ветки --remove-data полного rm быть не должно
    remove_at = text.index('rm -rf "$SLATE_HOME"')
    data_branch = text.index('if [ "$REMOVE_DATA" -eq 1 ]')
    assert data_branch < remove_at, "rm -rf SLATE_HOME должен жить в ветке --remove-data"
    assert not re.search(r"(?m)^\s*sudo\b", text), "uninstall не должен звать sudo"
    for name in STATE_FILES + tuple(d.rstrip("/") for d in STATE_DIRS):
        if name.endswith("/"):
            continue
        assert name in text, "uninstall должен перечислять сохраняемый state: " + name
    for d in ("models/", "logs/", "runtime/", "bin/", "tools/"):
        assert d in text, d


# ---------------------------------------------------------------- README/дрейф

def test_mac_readme_documents_gatekeeper_and_limits():
    text = _read(MAC / "README.md")
    for token in ("Gatekeeper", "нотаризован", "arm64", "x64", "0.1.77",
                  "0.1.79", "signed", "feed", "14d", "трей"):
        assert token.lower() in text.lower(), token
    assert "xattr -dr com.apple.quarantine" in text


def test_mac_files_live_outside_payload_mirror():
    """Дрейф-гард (payload) не расширяем mac-файлами: они не payload."""
    payload = ROOT / "installer" / "payload"
    assert not (payload / "mac").exists()
    for name in ("install.command", "uninstall.command", "README.md",
                 "org.slate.panel.plist.tpl"):
        assert (MAC / name).is_file(), name
        assert not (payload / name).exists(), "%s не должен попадать в payload" % name


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("MAC INSTALLER TESTS OK")