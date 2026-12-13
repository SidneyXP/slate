"""Состояние Slate: активная модель только при живом движке.

Запуск: python tests\test_state.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate  # noqa: E402


def make_state():
    return slate.State(slate.CONF, None, None, None)


def test_active_path_empty_when_engine_down():
    st = make_state()
    st.reachable = False
    st.props = {"model_path": r"C:\llama\models\x.gguf"}
    assert st.active_path() == "", "выгруженная модель всё ещё считается активной"


def test_active_path_kept_when_reachable():
    st = make_state()
    st.reachable = True
    st.props = {"model_path": r"C:\llama\models\x.gguf"}
    assert st.active_path().endswith("x.gguf")


def test_active_path_ignores_none_and_exe():
    st = make_state()
    st.reachable = True
    for bad in ("", "none", r"C:\llama\bin\llama-server.exe"):
        st.props = {"model_path": bad}
        assert st.active_path() == "", bad


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
