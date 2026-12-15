# tests/test_mac_ci.py
"""Task 14c: сборка mac — build-dmg.sh и GitHub Actions macOS (структурно).

Без запуска hdiutil/CI: читаем скрипт и workflow как данные.
- build-dmg.sh: Slate-папка (payload monitor + install/uninstall/README),
  pins-mac.json + fetch-runtime.py, chmod +x, hdiutil create, SHA256 DMG,
  runtime-state не попадает, подпись/notarization только в комментариях;
- .github/workflows/mac.yml: macos-latest (Apple Silicon arm64), python 3.13,
  portable-тесты по одному, bash -n, сборка DMG, upload-artifact; подпись/
  notarization — опциональный gated-блок (Task 22), проверяется в
  tests/test_release_signing.py.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "installer" / "mac" / "build-dmg.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "mac.yml"
PORTABLE = ("tests/test_platform.py", "tests/test_fetch_runtime.py",
            "tests/test_mac_installer.py", "tests/test_mac_ci.py",
            "tests/test_mac_engines.py",
            "tests/test_release_signing.py", "tests/test_pins.py",
            "tests/test_license_notice.py", "tests/test_public_hygiene.py")


def _read(path):
    return path.read_text(encoding="utf-8")


def test_build_dmg_script_layout_and_checks():
    text = _read(SCRIPT)
    assert text.startswith("#!/bin/bash"), text[:40]
    assert "hdiutil create" in text and "-format UDZO" in text, "нужен UDZO-DMG"
    assert 'Slate-mac-$DMG_ARCH.dmg' in text
    assert "installer/payload/monitor" in text, "payload — источник monitor/"
    assert "install.command" in text and "uninstall.command" in text
    assert "README.md" in text
    assert "installer/pins-mac.json" in text and "scripts/fetch-runtime.py" in text
    # шаблон LaunchAgent обязан попадать в DMG по пути, который читает install.command
    # ($SRC/installer/mac/org.slate.panel.plist.tpl): без него шаг 5 падает.
    assert "org.slate.panel.plist.tpl" in text
    assert 'cp "$REPO/installer/mac/org.slate.panel.plist.tpl" ' \
           '"$APP/installer/mac/org.slate.panel.plist.tpl"' in text
    assert "installer/mac/org.slate.panel.plist.tpl" in text.split('for rel in', 1)[1].split("; do", 1)[0]
    assert "chmod +x" in text
    assert "shasum -a 256" in text
    assert "monitor/slate_platform.py" in text, "sanity: платформенный модуль в DMG"
    # runtime-state не должен попасть в образ
    for rel in ("provider.json", "slate.settings.json", "components-state.json"):
        assert rel in text
    assert re.search(r'\[ ! -e "\$APP/\$rel" \]', text), "нет проверки runtime-state"
    # подпись/нотаризация — только комментарии, не реализованы
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert "codesign" not in line and "notarytool" not in line, line
        assert "stapler" not in line, line


def test_mac_workflow_runs_portable_suite_and_builds_dmg():
    text = _read(WORKFLOW)
    assert re.search(r"(?m)^name: mac$", text), "workflow должен называться mac"
    # Task 23: macos-14 больше не обслуживается (job отменялся через 2 с),
    # macos-latest — тот же Apple Silicon arm64.
    assert "runs-on: macos-latest" in text, "macOS arm64 runner (macos-latest)"
    assert "runs-on: macos-14" not in text, "macos-14 label не поддерживается"
    assert re.search(r"(?m)^concurrency:$", text), "нужна группа concurrency"
    assert "PYTHONUTF8" in text and "PYTHONIOENCODING" in text, "UTF-8 режим python"
    assert "actions/checkout@v4" in text
    assert "actions/setup-python@v5" in text and 'python-version: "3.13"' in text
    for rel in PORTABLE:
        assert rel in text, "portable-тест не запускается: " + rel
        assert (ROOT / rel).is_file(), "нет файла теста: " + rel
    assert 'echo "==> $t"' in text and 'python "$t"' in text, "каждый файл — отдельно"
    assert "bash -n installer/mac/install.command" in text
    assert "bash -n installer/mac/uninstall.command" in text
    assert "bash -n installer/mac/build-dmg.sh" in text
    assert "./installer/mac/build-dmg.sh" in text, "DMG собирается скриптом"
    assert "actions/upload-artifact@v4" in text
    assert "installer/dist/*.dmg" in text and "if-no-files-found: error" in text
    # Подпись/notarization теперь опциональный gated-блок Task 22: без секретов
    # шаги пропускаются с notice, unsigned DMG публикуется как раньше.
    assert "Upload DMG artifact" in text, "unsigned upload должен остаться"
    assert "env.APPLE_CERT_P12" in text, "gating подписи по env.APPLE_CERT_P12"
    assert "notarization" in text.lower()
    assert "python -m pip install --disable-pip-version-check pyyaml" in text, \
        "test_release_signing импортирует yaml"


def test_windows_workflow_untouched_and_mac_separate():
    windows = _read(ROOT / ".github" / "workflows" / "tests.yml")
    assert "runs-on: windows-latest" in windows
    assert "macos" not in windows, "mac не должен ломать Windows-workflow"
    assert "tests.yml" != "mac.yml"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("MAC CI TESTS OK")