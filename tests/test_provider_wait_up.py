# tests/test_provider_wait_up.py
"""Provider.wait_up: бюджет — время на стене, а не число итераций (живой регресс).

wait_up(300) при зависшем порту шёл >380 с: цикл был
`for _ in range(int(seconds*2))`, и каждая итерация = health() (до 1.5 с
socket timeout) + sleep(0.5), т.е. стена ~4x бюджета. Живые load-запросы
отменялись клиентом на 240/380 с, обработчик продолжал ждать. Здесь
фейковый Provider: health() спит и возвращает False/True; порты и сеть
не трогаются (urlopen подменён).
"""
import inspect
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "monitor"))
import slate_provider as provider  # noqa: E402


class _Base(provider.Provider):
    """Provider без exe поиска и без subprocess: только health/wait_up."""

    def __init__(self, cfg=None):
        super().__init__(cfg=cfg or {}, exe="")


def test_wait_up_bounds_wall_time_not_probe_iterations():
    """wait_up(2) при probe 1.2 с: стена ≤ 4 с; старый код шёл ~6.8 с."""
    class Slow(_Base):
        def __init__(self):
            _Base.__init__(self)
            self.calls = 0

        def health(self):
            self.calls += 1
            time.sleep(1.2)
            return False

    prov = Slow()
    started = time.monotonic()
    out = prov.wait_up(2)
    elapsed = time.monotonic() - started
    assert out is False, "порт не поднялся — wait_up обязан вернуть False"
    assert elapsed <= 4.0, (
        "wait_up(2) шёл %.1f с: бюджет считается итерациями, а не временем"
        % elapsed)
    # deadline, а не фиксированные int(seconds*2)=4 пробы: после 1.2+0.5
    # остаётся 0.3 с — третья проба уже не влезает
    assert prov.calls <= 3, prov.calls


def test_wait_up_returns_true_fast_when_health_up():
    class Up(_Base):
        def health(self):
            return True

    prov = Up()
    started = time.monotonic()
    assert prov.wait_up(30) is True
    assert time.monotonic() - started < 1.0, "первая же успешная проба — сразу True"


def test_wait_up_respects_deadline_when_probe_hangs():
    """health() «висит» 1.2 с (больше probe timeout): стена ≤ budget + 1 проба."""
    class Hanging(_Base):
        def __init__(self):
            _Base.__init__(self)
            self.calls = 0

        def health(self):
            self.calls += 1
            time.sleep(1.2)      # имитация socket timeout зависшего порта
            return False

    prov = Hanging()
    started = time.monotonic()
    assert prov.wait_up(1) is False
    elapsed = time.monotonic() - started
    assert elapsed <= 2.3, (
        "wait_up(1) шёл %.1f с: deadline не соблюдён (должно быть ≤ 1 + probe)"
        % elapsed)
    # старый код: int(1*2)=2 пробы по 1.7 с = 3.4 с; новый делает одну
    # пробу (1.2 с уже за дедлайном) — wall bound держит именно она
    assert prov.calls <= 2, prov.calls


def test_wait_up_signature_default_preserved():
    params = inspect.signature(provider.Provider.wait_up).parameters
    assert list(params) == ["self", "seconds"], list(params)
    assert params["seconds"].default == 90, params["seconds"].default


def test_health_short_local_timeout_and_false_on_error():
    seen = {}

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    orig = provider.urllib.request.urlopen

    def fake(req, timeout=None):
        seen["url"] = req if isinstance(req, str) else req.full_url
        seen["timeout"] = timeout
        return Resp()

    try:
        provider.urllib.request.urlopen = fake
        prov = _Base(cfg={"strata_port": 18081})   # порт не слушается: сеть не нужна
        assert prov.health() is True
    finally:
        provider.urllib.request.urlopen = orig
    assert seen["timeout"] == 1.0, seen
    assert str(seen["url"]).endswith("/health"), seen

    def boom(req, timeout=None):
        raise OSError("connection refused")

    try:
        provider.urllib.request.urlopen = boom
        assert prov.health() is False, "ошибка пробы по-прежнему -> False"
    finally:
        provider.urllib.request.urlopen = orig


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")