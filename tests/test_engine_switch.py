# tests/test_engine_switch.py
"""Переключение рабочего движка: конфигурация сервера, запреты, без частичных действий.

Запуск: python tests\\test_engine_switch.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate  # noqa: E402
import slate_components as components  # noqa: E402
import slate_engines as engines  # noqa: E402


def _home(tmp):
    home = Path(tmp)
    (home / "bin").mkdir()
    prism_exe = home / "bin" / "llama-server.exe"
    prism_exe.write_bytes(b"MZ")
    side = home / "engines" / "upstream"
    side.mkdir(parents=True)
    upstream_exe = side / "llama-server.exe"
    upstream_exe.write_bytes(b"MZ")
    bat = home / "start-engine.bat"
    bat.write_text('@echo off\r\n"%s" --model m.gguf\r\n' % prism_exe, encoding="utf-8")
    return home, bat, prism_exe, upstream_exe


def _state(**kw):
    base = {"installed": True, "version": "b12368", "pinned": "prism-b12368-cefef7c",
            "matches_pin": True, "ok": True, "exe": "", "dir": ""}
    base.update(kw)
    return base


class _Env(object):
    """Временный HOME + подмена пробы движков и процессов."""

    def __init__(self, home, states, pids=None):
        self.home = str(home)
        self.states = states
        self.pids = pids or {}

    def __enter__(self):
        self.saved = (slate.HOME, dict(slate.APP.get("conf") or {}),
                      components.engine_install_state, slate.engine_process_pids)
        slate.HOME = self.home
        conf = dict(slate.CONF)
        conf["start_bat"] = os.path.join(self.home, "start-engine.bat")
        conf["engine_exe"] = os.path.join(self.home, "bin", "llama-server.exe")
        slate.APP["conf"] = conf
        components.engine_install_state = lambda engine_id, home=None: dict(
            self.states.get(engine_id) or _state(installed=False, ok=False,
                                                 matches_pin=None, version="", pinned=""))
        slate.engine_process_pids = lambda engine_id: list(self.pids.get(engine_id) or [])
        return self

    def __exit__(self, *exc):
        slate.HOME, saved_conf, components.engine_install_state, slate.engine_process_pids = self.saved
        slate.APP["conf"] = saved_conf
        return False


def _bat_text(path):
    from slate_settings import read_bat_text
    return read_bat_text(str(path))[0]


def test_switch_updates_configuration_and_bat():
    with tempfile.TemporaryDirectory(prefix="slate-switch-") as tmp:
        home, bat, prism_exe, upstream_exe = _home(tmp)
        states = {"prism": _state(exe=str(prism_exe)),
                  "upstream": _state(version="b13265", pinned="b13265",
                                     exe=str(upstream_exe))}
        with _Env(home, states):
            assert slate.current_engine_id() == "prism"
            res = slate.switch_engine("upstream")
            assert res["ok"] is True, res
            assert slate.current_engine_id() == "upstream", slate.current_engine_id()
            assert str(upstream_exe) in _bat_text(bat), _bat_text(bat)
            assert slate.APP["conf"]["engine_exe"] == str(upstream_exe)


def test_switch_to_current_is_noop():
    with tempfile.TemporaryDirectory(prefix="slate-switch-") as tmp:
        home, _bat, prism_exe, _side = _home(tmp)
        with _Env(home, {"prism": _state(exe=str(prism_exe))}):
            res = slate.switch_engine("prism")
            assert res["ok"] is True and res.get("already") is True, res


def test_switch_refused_while_engine_process_holds_files():
    with tempfile.TemporaryDirectory(prefix="slate-switch-") as tmp:
        home, bat, prism_exe, upstream_exe = _home(tmp)
        before = _bat_text(bat)
        states = {"prism": _state(exe=str(prism_exe)),
                  "upstream": _state(version="b13265", pinned="b13265",
                                     exe=str(upstream_exe))}
        with _Env(home, states, pids={"upstream": [4242]}):
            res = slate.switch_engine("upstream")
            assert res["ok"] is False and "остановите сервер" in res["error"], res
            assert res.get("code") == 409, res
            assert "4242" in res["error"], res
        assert _bat_text(bat) == before, "батник изменён при отказе"
        assert slate.current_engine_id() == "prism"


def test_switch_refused_for_build_that_does_not_match_pin():
    with tempfile.TemporaryDirectory(prefix="slate-switch-") as tmp:
        home, bat, prism_exe, upstream_exe = _home(tmp)
        before = _bat_text(bat)
        states = {"upstream": _state(version="b13146", pinned="b13265",
                                     matches_pin=False, ok=False, exe=str(upstream_exe))}
        with _Env(home, states):
            res = slate.switch_engine("upstream")
            assert res["ok"] is False and "не соответствует пину" in res["error"], res
            assert "b13146" in res["error"] and "b13265" in res["error"], res
        assert _bat_text(bat) == before


def test_switch_refused_when_engine_not_installed():
    with tempfile.TemporaryDirectory(prefix="slate-switch-") as tmp:
        home, _bat, _prism_exe, _side = _home(tmp)
        with _Env(home, {}):
            res = slate.switch_engine("upstream")
            assert res["ok"] is False and "не установлен" in res["error"], res


def test_engine_install_state_requires_pinned_build():
    with tempfile.TemporaryDirectory(prefix="slate-state-") as tmp:
        home = Path(tmp)
        (home / "bin").mkdir()
        (home / "bin" / "llama-server.exe").write_bytes(b"MZ")
        inst = home / "installer"
        inst.mkdir()
        (inst / "pins.json").write_text(
            (ROOT / "installer" / "pins.json").read_text(encoding="utf-8"), encoding="utf-8")
        saved = components._llama_version
        try:
            components._llama_version = lambda exe: "b13146"      # чужая сборка в bin/
            bad = components.engine_install_state("prism", str(home))
            assert bad["installed"] is True and bad["matches_pin"] is False, bad
            assert bad["ok"] is False, bad
            components._llama_version = lambda exe: "b12368"      # токен пина PrismML
            good = components.engine_install_state("prism", str(home))
            assert good["matches_pin"] is True and good["ok"] is True, good
            components._llama_version = lambda exe: ""            # версию не прочитать
            unknown = components.engine_install_state("prism", str(home))
            assert unknown["matches_pin"] is None and unknown["ok"] is False, unknown
        finally:
            components._llama_version = saved


def test_active_engine_comes_from_one_backend_function():
    """UI и защита удаления читают один current_engine_id (hook), а не гадают."""
    src = (ROOT / "monitor" / "slate.py").read_text(encoding="utf-8")
    assert "active_engine=current_engine_id" in src
    assert 'args["engine_exe"] = _bat_exe' in src, "переключение не переживает рестарт панели"
    comp = (ROOT / "monitor" / "slate_components.py").read_text(encoding="utf-8")
    assert 'item["engine_active"] = cid == active_engine_id(home)' in comp
    assert "def current_engine_id" in src


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("ENGINE SWITCH TESTS OK")
