# tests/test_license_notice.py
"""Public licensing guard: project MIT + surviving upstream MIT attribution.

Legal requirement: MIT requires the upstream copyright + permission text to be
included in copies and substantial portions. The prose cleanup (Task 11) may
remove upstream names, but NOTICE and the about dialog must stay.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text(rel):
    return (ROOT / rel).read_text(encoding="utf-8-sig")


def test_project_license_mit():
    lic = _text("LICENSE")
    assert lic.startswith("MIT License"), lic[:40]
    assert "Copyright (c) 2026 SidneyXP" in lic, lic[:200]
    assert "Permission is hereby granted" in lic
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in lic


def test_notice_keeps_upstream_mit():
    notice = _text("NOTICE")
    assert "Copyright (c) 2026 Jesús Gulfo" in notice
    assert "MIT License" in notice
    assert "Permission is hereby granted" in notice
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in notice
    # fork scope is stated, not just a vague mention
    for asset in ("app.css", "app.js", "logs.js", "index.html",
                  "monitor.html", "monitor.js", "mark.svg"):
        assert asset in notice, asset


def test_notice_fonts_and_runtime_deps():
    notice = _text("NOTICE")
    assert "SIL Open Font License" in notice
    for dep in ("llama.cpp", "Strata", "Python", "pystray", "Pillow", "psutil",
                "nvidia-ml-py"):
        assert dep in notice, dep
    for rel in ("monitor/web/fonts/OFL.txt",
                "installer/payload/monitor/web/fonts/OFL.txt"):
        assert (ROOT / rel).is_file(), rel


def test_installer_shows_and_installs_license():
    iss = _text("installer/llama-stack.iss")
    assert "LicenseFile=..\\LICENSE" in iss
    assert 'Source: "..\\LICENSE"' in iss
    assert 'Source: "..\\NOTICE"' in iss


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("LICENSE/NOTICE OK")