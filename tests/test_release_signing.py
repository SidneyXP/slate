# tests/test_release_signing.py
"""Task 22: gated подпись/notarization (mac) и Authenticode (Windows).

Структурные проверки без реальной подписи и без сети:
- YAML workflow'ов парсится (pyyaml; ставится в CI перед тестами);
- шаги подписи включаются только при наличии секретов (`env.*`, не `secrets.*`
  в `if:` — GitHub Actions не даёт `secrets` в условиях шага);
- порядок: сборка -> unsigned upload -> notice/gate -> import -> codesign ->
  notarize -> staple -> verify -> пересчёт SHA256 -> signed upload;
- без секретов unsigned-путь сохраняется (notice + прежний artifact);
- имена секретов в workflow и docs/SIGNING.md совпадают;
- в тестах нет реальных вызовов codesign/notarytool/signtool.
"""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows"
MAC = WF / "mac.yml"
WINDOWS = WF / "windows-release.yml"
TESTS_WF = WF / "tests.yml"
DOC = ROOT / "docs" / "SIGNING.md"

APPLE_SECRETS = {
    "APPLE_CERT_P12", "APPLE_CERT_PASSWORD", "APPLE_SIGN_IDENTITY",
    "APPLE_API_KEY_P8", "APPLE_API_KEY_ID", "APPLE_API_ISSUER",
    "APPLE_ID", "APPLE_APP_PASSWORD", "APPLE_TEAM_ID",
}
WINDOWS_SECRETS = {"WINDOWS_CERT_PFX_BASE64", "WINDOWS_CERT_PASSWORD"}


def _read(path):
    return path.read_text(encoding="utf-8")


def _load(path):
    data = yaml.safe_load(_read(path))
    assert isinstance(data, dict), "workflow не распарсился: " + path.name
    # PyYAML (1.1) превращает ключ `on` в True.
    return data, data.get("on", data.get(True))


def _steps(data, job):
    steps = data["jobs"][job]["steps"]
    assert isinstance(steps, list) and steps, "нет шагов job " + job
    return steps


def _name(step):
    return step.get("name") or step.get("uses") or ""


def _index(names, needle):
    hits = [i for i, name in enumerate(names) if needle in name]
    assert hits, "нет шага: " + needle
    return hits[0]


def _with_text(step):
    with_ = step.get("with") or {}
    return "\n".join(f"{k}: {v}" for k, v in with_.items())


def test_workflows_parse_and_keep_unsigned_paths():
    mac, mac_on = _load(MAC)
    assert "pull_request" in mac_on and "workflow_dispatch" in mac_on
    mac_steps = _steps(mac, "mac")
    names = [_name(s) for s in mac_steps]
    assert any("Build DMG" in n for n in names)
    # unsigned upload остаётся безусловным (прежнее поведение)
    unsigned = mac_steps[_index(names, "Upload DMG artifact")]
    assert "if" not in unsigned, "unsigned upload не должен быть gated"
    assert "installer/dist/*.dmg" in _with_text(unsigned)
    assert "if-no-files-found: error" in _with_text(unsigned)
    # mac.yml: portable-набор включает этот тест, yaml для него ставится pip'ом
    mac_text = _read(MAC)
    assert "tests/test_release_signing.py" in mac_text
    assert "python -m pip install --disable-pip-version-check pyyaml" in mac_text

    win, win_on = _load(WINDOWS)
    assert "workflow_dispatch" in win_on
    assert isinstance(win_on["push"], dict) and win_on["push"].get("tags")
    win_steps = _steps(win, "windows-release")
    win_names = [_name(s) for s in win_steps]
    assert any("Build installer" in n for n in win_names)
    upload = win_steps[_index(win_names, "Upload installer artifact")]
    assert "installer/dist/Slate-Setup.exe" in _with_text(upload)
    assert "if-no-files-found: error" in _with_text(upload)
    assert "runs-on: windows-latest" in _read(WINDOWS)

    tests_cfg = yaml.safe_load(_read(TESTS_WF))
    assert tests_cfg["jobs"]["test"]["runs-on"] == "windows-latest"
    tests_text = _read(TESTS_WF)
    assert "python -m pip install --disable-pip-version-check pyyaml" in tests_text


def test_mac_signing_gated_and_ordered():
    data, _ = _load(MAC)
    steps = _steps(data, "mac")
    names = [_name(s) for s in steps]
    by_name = {}
    for key in ("Build DMG (hdiutil)", "Upload DMG artifact",
                "Notice - macOS signing skipped (no APPLE_CERT_P12)",
                "Validate macOS signing secrets",
                "Import Developer ID Application certificate",
                "Codesign DMG (Developer ID, hardened runtime, timestamp)",
                "Notarize DMG (App Store Connect API key)",
                "Notarize DMG (Apple ID app-specific password)",
                "Staple notarization ticket",
                "Verify signed DMG (codesign/spctl)",
                "Recompute DMG SHA256 after signing",
                "Upload signed DMG artifact",
                "Remove temporary signing keychain"):
        by_name[key] = _index(names, key)
    order = [
        "Build DMG (hdiutil)",
        "Upload DMG artifact",
        "Notice - macOS signing skipped (no APPLE_CERT_P12)",
        "Import Developer ID Application certificate",
        "Codesign DMG (Developer ID, hardened runtime, timestamp)",
        "Notarize DMG (App Store Connect API key)",
        "Notarize DMG (Apple ID app-specific password)",
        "Staple notarization ticket",
        "Verify signed DMG (codesign/spctl)",
        "Recompute DMG SHA256 after signing",
        "Upload signed DMG artifact",
    ]
    assert order == sorted(order, key=lambda k: by_name[k]), \
        "порядок шагов подписи/сборки нарушен: " + repr(by_name)

    notice = steps[by_name["Notice - macOS signing skipped (no APPLE_CERT_P12)"]]
    assert notice["if"] == "env.APPLE_CERT_P12 == ''"
    notice_run = notice["run"]
    assert "::notice" in notice_run and "unsigned" in notice_run

    gate = "env.APPLE_CERT_P12 != ''"
    for key in ("Import Developer ID Application certificate",
                "Codesign DMG (Developer ID, hardened runtime, timestamp)",
                "Verify signed DMG (codesign/spctl)",
                "Recompute DMG SHA256 after signing"):
        expr = steps[by_name[key]].get("if", "")
        assert gate in expr, key + ": " + expr
        assert "github.event_name != 'pull_request'" in expr, \
            key + " должен не запускаться на PR"

    notary_api = steps[by_name["Notarize DMG (App Store Connect API key)"]]
    for token in ("notarytool submit", "--wait", "--key", "--key-id",
                  "--issuer"):
        assert token in notary_api["run"], token
    for secret in ("APPLE_API_KEY_P8", "APPLE_API_KEY_ID", "APPLE_API_ISSUER"):
        assert f"env.{secret} != ''" in notary_api["if"], secret

    notary_id = steps[by_name["Notarize DMG (Apple ID app-specific password)"]]
    for token in ("--apple-id", "--password", "--team-id", "--wait"):
        assert token in notary_id["run"], token
    for secret in ("APPLE_ID", "APPLE_APP_PASSWORD", "APPLE_TEAM_ID"):
        assert f"env.{secret} != ''" in notary_id["if"], secret

    codesign = steps[by_name["Codesign DMG (Developer ID, hardened runtime, timestamp)"]]
    for token in ("codesign", "--deep", "--options runtime", "--timestamp",
                  "--sign", "--verify", "--display"):
        assert token in codesign["run"], token
    assert "SLATE_SIGN_IDENTITY" in codesign["run"]

    staple = steps[by_name["Staple notarization ticket"]]
    assert "stapler staple" in staple["run"]
    assert "stapler validate" in staple["run"]
    assert by_name["Staple notarization ticket"] > by_name[
        "Notarize DMG (App Store Connect API key)"]

    verify = steps[by_name["Verify signed DMG (codesign/spctl)"]]
    assert "spctl -a -t open --context context:primary-signature" in verify["run"]

    rehash = steps[by_name["Recompute DMG SHA256 after signing"]]
    assert "shasum -a 256" in rehash["run"]
    assert by_name["Recompute DMG SHA256 after signing"] > by_name[
        "Codesign DMG (Developer ID, hardened runtime, timestamp)"]

    signed_upload = steps[by_name["Upload signed DMG artifact"]]
    assert signed_upload["with"].get("overwrite") is True
    assert signed_upload["with"].get("name") == "Slate-mac-dmg"
    assert gate in signed_upload["if"]

    cleanup = steps[by_name["Remove temporary signing keychain"]]
    assert cleanup["if"].startswith("always()")
    assert "security delete-keychain" in cleanup["run"]

    # секреты -> env job (иначе `if:` их не видит); на PR значения пустые
    job_env = data["jobs"]["mac"]["env"]
    for secret in APPLE_SECRETS:
        assert secret in job_env, secret
        assert f"secrets.{secret}" in job_env[secret], secret
        assert "github.event_name != 'pull_request'" in job_env[secret], secret

    # ограничение GitHub Actions: `secrets` нельзя использовать в `if:`
    for step in steps:
        if "if" in step:
            assert "secrets." not in step["if"], step.get("name")


def test_windows_release_signing_gated_and_ordered():
    data, _ = _load(WINDOWS)
    steps = _steps(data, "windows-release")
    names = [_name(s) for s in steps]
    order_keys = [
        "Install Inno Setup 6 (ISCC)",
        "Build installer (Inno Setup)",
        "Notice - Windows signing skipped (no WINDOWS_CERT_PFX_BASE64)",
        "Validate Windows signing secrets",
        "Sign installer (signtool, SHA256 + timestamp)",
        "Verify Authenticode signature",
        "Compute SHA256 manifest",
        "Upload installer artifact",
    ]
    idx = {key: _index(names, key) for key in order_keys}
    assert order_keys == sorted(order_keys, key=lambda k: idx[k]), repr(idx)

    build = steps[idx["Build installer (Inno Setup)"]]
    assert "installer/build-installer.ps1" in build["run"]
    assert "Slate-Setup.exe" in build["run"]

    iscc = steps[idx["Install Inno Setup 6 (ISCC)"]]
    assert "innosetup" in iscc["run"] and "ISCC" in iscc["run"]

    notice = steps[idx["Notice - Windows signing skipped (no WINDOWS_CERT_PFX_BASE64)"]]
    assert notice["if"] == "env.WINDOWS_CERT_PFX_BASE64 == ''"
    assert "::notice" in notice["run"] and "unsigned" in notice["run"]

    validate = steps[idx["Validate Windows signing secrets"]]
    assert "env.WINDOWS_CERT_PFX_BASE64 != ''" in validate["if"]
    assert "env.WINDOWS_CERT_PASSWORD == ''" in validate["if"]
    assert "::error" in validate["run"] and "exit 1" in validate["run"]

    sign = steps[idx["Sign installer (signtool, SHA256 + timestamp)"]]
    gate = "env.WINDOWS_CERT_PFX_BASE64 != ''"
    assert gate in sign["if"] and "env.WINDOWS_CERT_PASSWORD != ''" in sign["if"]
    for token in ("signtool sign", "/fd SHA256", "/tr", "/td SHA256",
                  "/f $pfx", "/p $env:WINDOWS_CERT_PASSWORD"):
        assert token in sign["run"], token
    assert "FromBase64String" in sign["run"]
    assert "Remove-Item $pfx" in sign["run"], "PFX должен удаляться"

    verify = steps[idx["Verify Authenticode signature"]]
    assert gate in verify["if"]
    assert "signtool verify /pa" in verify["run"]
    assert "Get-AuthenticodeSignature" in verify["run"]

    manifest = steps[idx["Compute SHA256 manifest"]]
    assert "Get-FileHash" in manifest["run"]
    assert idx["Compute SHA256 manifest"] > idx["Verify Authenticode signature"], \
        "SHA256 считается после подписи"

    job_env = data["jobs"]["windows-release"]["env"]
    assert set(job_env) == WINDOWS_SECRETS
    for secret in WINDOWS_SECRETS:
        assert f"secrets.{secret}" in job_env[secret]

    for step in steps:
        if "if" in step:
            assert "secrets." not in step["if"], step.get("name")


def test_docs_and_workflow_secret_names_match():
    found = set()
    for path in (MAC, WINDOWS):
        found |= set(re.findall(r"secrets\.([A-Z][A-Z0-9_]+)", _read(path)))
    assert found == APPLE_SECRETS | WINDOWS_SECRETS, sorted(found)

    doc = _read(DOC)
    documented = set(re.findall(r"gh secret set ((?:APPLE|WINDOWS)_[A-Z0-9_]+)", doc))
    assert documented == found, \
        "docs/SIGNING.md и workflow разошлись: " + repr(documented ^ found)
    for secret in found:
        assert f"gh secret set {secret}" in doc, secret


def test_docs_cover_verification_rotation_and_unsigned_status():
    doc = _read(DOC)
    for token in ("codesign -dv --verbose",
                  "codesign --verify",
                  "spctl -a -t open --context context:primary-signature",
                  "xcrun stapler validate",
                  "xcrun notarytool log",
                  "signtool verify /pa",
                  "Get-AuthenticodeSignature",
                  "gh secret set",
                  "Azure Trusted Signing",
                  "windows-release.yml"):
        assert token in doc, "docs/SIGNING.md: нет " + token
    low = doc.lower()
    for word in ("gatekeeper", "smartscreen", "unsigned", "ротация", "отзыв",
                 "developer id application", "app store connect api"):
        assert word in low, "docs/SIGNING.md: нет " + word
    # текущий статус: сборки не подписаны, секретов нет
    assert "не подписаны" in doc


def test_no_real_signing_or_network_calls_in_tests():
    text = _read(Path(__file__))
    # Иглы собираются динамически, чтобы guard не находил сам себя.
    forbidden = ("import " + "subprocess", "os." + "system",
                 "url" + "lib", "requ" + "ests.")
    for needle in forbidden:
        assert needle not in text, "тест не должен исполнять подпись/сеть: " + needle
    # workflow-тексты читаются как данные, hdiutil/codesign не исполняются
    assert "notarytool submit" in _read(MAC), "ожидаем команду в workflow"
    assert "signtool sign" in _read(WINDOWS)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("RELEASE SIGNING TESTS OK")