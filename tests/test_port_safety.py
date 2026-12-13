# tests/test_port_safety.py
"""Task 8c: занятый порт — понятная ошибка, а не тихая смерть/ложный «Strata up».

Регрессии аудита: bind OSError в main() умирал молча в slate.out; Strata 8081
никогда не проверялся при смене конфига; чужой сервис на 8081 проходил health
и считался «Strata running» (load_model/_stop_strata_runtime/provider_state).
Все процессы фейковые, реальных запусков движка нет; busy-port создаётся
собственным сокетом теста на 127.0.0.1.
"""
import contextlib
import io
import os
import socket
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "monitor"))
import slate  # noqa: E402
import slate_provider as provider  # noqa: E402


def _busy_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_make_httpd_busy_port_clean_error():
    s, port = _busy_port()
    err = io.StringIO()
    try:
        args = dict(slate.CONF, listen_host="127.0.0.1", listen_port=port)
        with contextlib.redirect_stderr(err):
            httpd = slate._make_httpd(args)
        assert httpd is None, "занятый порт должен давать None, а не падение"
        msg = err.getvalue()
        assert str(port) in msg and "занят" in msg, msg
        assert "slate.py --port" in msg, msg  # подсказка про смену порта
    finally:
        s.close()


def test_make_httpd_free_port_ok():
    port = _free_port()
    args = dict(slate.CONF, listen_host="127.0.0.1", listen_port=port)
    httpd = slate._make_httpd(args)
    assert httpd is not None
    httpd.server_close()


def _stub_main_env(tmp, httpd_factory):
    """Лёгкие заглушки тяжёлых компонентов main(): без сети/движков/состояния."""
    noop = lambda *a, **k: None

    class FakeThreaded:
        def __init__(self, *a, **k):
            self.thread = noop

    class FakeState:
        def __init__(self, *a, **k):
            self.server_start = 0.0

    class FakeBcast:
        clients = []

    class FakePublisher:
        def __init__(self, *a, **k):
            pass
        start = noop

    class FakeHttpd:
        daemon_threads = False
        serve_forever = noop

    saved = {}
    patches = {
        "Metrics": FakeThreaded, "Hardware": FakeThreaded, "Logs": FakeThreaded,
        "Requests": lambda *a, **k: types.SimpleNamespace(),
        "Transcripts": lambda *a, **k: types.SimpleNamespace(),
        "State": FakeState, "Broadcaster": FakeBcast, "Publisher": FakePublisher,
        "Proxy": lambda *a, **k: types.SimpleNamespace(),
        "load_state": noop, "server_start_time": lambda: 0.0,
        "_make_httpd": httpd_factory,
        "PROVIDER_CFG": {"provider": "llama.cpp"},
        "APP": dict(slate.APP),
    }
    for k, v in patches.items():
        saved[k] = getattr(slate, k)
        setattr(slate, k, v)
    return saved


def _restore_main_env(saved):
    for k, v in saved.items():
        setattr(slate, k, v)


def test_main_returns_nonzero_on_bind_failure():
    with tempfile.TemporaryDirectory(prefix="slate-bind-") as tmp:
        saved = _stub_main_env(tmp, lambda args: None)
        try:
            rc = slate.main(["slate.py", "--port", "8090",
                             "--log-file", os.path.join(tmp, "server.log"),
                             "--models-dir", tmp])
            assert rc == 1, rc
        finally:
            _restore_main_env(saved)


def test_main_ok_with_fake_httpd():
    with tempfile.TemporaryDirectory(prefix="slate-bind-") as tmp:
        saved = _stub_main_env(tmp, lambda args: types.SimpleNamespace(daemon_threads=False, serve_forever=lambda: None))
        try:
            rc = slate.main(["slate.py", "--port", "8090",
                             "--log-file", os.path.join(tmp, "server.log"),
                             "--models-dir", tmp])
            assert rc == 0, rc
        finally:
            _restore_main_env(saved)


def _apply_with_tmp_cfg(obj):
    """provider_apply с provider.json во временной папке (не трогаем worktree state)."""
    with tempfile.TemporaryDirectory(prefix="slate-cfg-") as tmp:
        cfg_path = os.path.join(tmp, "provider.json")
        orig_cp = provider.config_path
        orig_cfg = slate.PROVIDER_CFG
        orig_key = (slate._provider_key_t, slate._provider_key)
        provider.config_path = lambda monitor_dir: cfg_path
        try:
            return slate.provider_apply(obj)
        finally:
            provider.config_path = orig_cp
            slate.PROVIDER_CFG = orig_cfg
            slate._provider_key_t, slate._provider_key = orig_key


def test_provider_apply_warns_on_busy_strata_port():
    s, port = _busy_port()
    try:
        st, res = _apply_with_tmp_cfg({"provider": "strata", "confirm": True, "strata_port": port})
        assert st == 200 and res.get("ok") is True, (st, res)  # не блокируем
        assert str(port) in res.get("warning", ""), res
    finally:
        s.close()


def test_provider_apply_free_port_no_warning():
    port = _free_port()
    st, res = _apply_with_tmp_cfg({"provider": "strata", "confirm": True, "strata_port": port})
    assert st == 200 and res.get("ok") is True, (st, res)
    assert not res.get("warning"), res


def _fake_mod(cli_running, health_up, status_model=""):
    calls = {"start": [], "stop": 0}

    class FakeProvider:
        def __init__(self, cfg=None, **kw):
            self.cfg = cfg or {}

        def status(self, timeout=20):
            return {"running": cli_running, "model": status_model, "port": 8081, "raw": {}}

        def health(self):
            return health_up

        def stop(self):
            calls["stop"] += 1
            return True

        def start(self, model=None):
            calls["start"].append(model)
            return True

    return types.SimpleNamespace(Provider=FakeProvider, find_exe=lambda cfg: ""), calls


def _strata_cfg():
    return {"provider": "strata", "strata_port": 18081, "strata_exe": "", "strata_args": []}


def _make_strata_model():
    tmp = tempfile.mkdtemp(prefix="slate-foreign-")
    path = os.path.join(tmp, "Model.strata")
    with open(path, "wb") as fh:
        fh.write(b"strata-dummy")
    return path


def test_load_model_foreign_port_clean_error():
    path = _make_strata_model()
    mod, calls = _fake_mod(cli_running=False, health_up=True)
    llama_stops = []
    cfg_sets = []
    orig = (slate.provider, slate._stop_llama_runtime, slate._set_provider_cfg, slate.PROVIDER_CFG)
    slate.provider = mod
    slate._stop_llama_runtime = lambda: llama_stops.append(1) or {"stopped": False, "mode": None}
    slate._set_provider_cfg = lambda name, patch=None: cfg_sets.append(name)
    slate.PROVIDER_CFG = _strata_cfg()
    try:
        res = slate.load_model(path, confirm=True)
    finally:
        (slate.provider, slate._stop_llama_runtime, slate._set_provider_cfg, slate.PROVIDER_CFG) = orig
    assert res["ok"] is False and res["status"] == "failed", res
    assert "сторонним" in res.get("error", ""), res
    assert "18081" in res.get("error", ""), res
    assert calls["stop"] == 0 and calls["start"] == [], calls
    assert llama_stops == [] and cfg_sets == [], "чужой порт: llama не останавливаем, конфиг не меняем"


def test_stop_strata_runtime_foreign_not_stopped():
    mod, calls = _fake_mod(cli_running=False, health_up=True)
    orig = (slate.provider, slate.PROVIDER_CFG)
    slate.provider = mod
    slate.PROVIDER_CFG = _strata_cfg()
    try:
        res = slate._stop_strata_runtime()
    finally:
        (slate.provider, slate.PROVIDER_CFG) = orig
    assert res["stopped"] is False, res
    assert res.get("foreign") is True or res.get("warning"), res
    assert calls["stop"] == 0, calls


def test_provider_state_foreign_up_false():
    mod, _calls = _fake_mod(cli_running=False, health_up=True)
    orig = (slate.provider, slate.PROVIDER_CFG)
    slate.provider = mod
    slate.PROVIDER_CFG = _strata_cfg()
    try:
        res = slate.provider_state()
    finally:
        (slate.provider, slate.PROVIDER_CFG) = orig
    assert res["name"] == "strata" and res["up"] is False, res
    assert res.get("warning"), res


def test_provider_state_normal_cli_running_unchanged():
    mod, _calls = _fake_mod(cli_running=True, health_up=True, status_model="M.strata")
    orig = (slate.provider, slate.PROVIDER_CFG)
    slate.provider = mod
    slate.PROVIDER_CFG = _strata_cfg()
    try:
        res = slate.provider_state()
    finally:
        (slate.provider, slate.PROVIDER_CFG) = orig
    assert res["up"] is True and res["model"] == "M.strata", res
    assert not res.get("warning"), res


def test_provider_status_foreign_running_false():
    mod, _calls = _fake_mod(cli_running=False, health_up=True)
    orig = (slate.provider, slate.PROVIDER_CFG)
    slate.provider = mod
    slate.PROVIDER_CFG = _strata_cfg()
    try:
        res = slate.provider_status()
    finally:
        (slate.provider, slate.PROVIDER_CFG) = orig
    assert res["running"] is False, res


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
