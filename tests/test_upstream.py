"""Единый апстрим через провайдера Strata + 501 для llama-only ручек."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monitor"))
import slate  # noqa: E402


def test_upstream_switches():
    slate.PROVIDER_CFG = {"provider": "strata", "strata_port": 8081, "strata_exe": ""}
    assert slate.upstream()[:2] == ("127.0.0.1", 8081), slate.upstream()
    slate.PROVIDER_CFG = {"provider": "llama.cpp", "strata_port": 8081}
    assert slate.upstream()[:2] == (slate.CONF["upstream_host"], slate.CONF["upstream_port"])


def test_llama_only_501_when_strata():
    slate.PROVIDER_CFG = {"provider": "strata", "strata_port": 8081}
    assert slate.llama_only_blocked("/props") is True
    assert slate.llama_only_blocked("/slots") is True
    assert slate.llama_only_blocked("/v1/chat/completions") is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("OK")
