# tests/test_strata_dense_gguf.py
"""Регрессия (item 37, фоллоу-по): Strata dense-экспорт qwen4exp классифицировался
как llama.cpp и запускался через llama-server с падением.

Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata: файл qwen-nvfp4-gptq-dense.gguf
имеет arch qwen4exp, PLE-тензоры (blk.N.ple_*) - но БЕЗ per_layer_token_embd.weight.
llama.cpp требует этот тензор жёстко (check_tensor_dims: tensor not found - падение
в server.log). engine_of смотрел только на arch/имя (qwen4exp, без .strata/-ple-)
и ставил метку llama.cpp: Models-страница врала, plan_model_load/apply/restart
вели файл в llama-server.

Полный qwen4exp-GGUF формата llama.cpp (Strata fingerprints: 23 тира, 1224 тензора)
всегда содержит per_layer_token_embd.weight, поэтому его отсутствие - надёжный
признак экспорта Strata: файл llama.cpp не открывает в принципе, маршрут - только
провайдер Strata.

Запуск: python tests\test_strata_dense_gguf.py
"""
import os
import shutil
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "monitor"))
import slate                     # noqa: E402
import slate_catalog as catalog  # noqa: E402


def _write_qwen4exp_gguf(path, per_layer=False):
    """Минимальный валидный GGUF с arch qwen4exp (KV-префикс qwen4exp.block_count).

    Тензоры: token_embd.weight + PLE (blk.0.ple_key/ple_value); per_layer=False -
    без per_layer_token_embd.weight (dense-экспорт Strata). Смещения чинятся по
    вычисленному data_start, поэтому Weights.ok == True (total > 0).
    """
    def s(t):
        b = t.encode("utf-8")
        return struct.pack("<Q", len(b)) + b
    kvs = (s("general.name") + struct.pack("<I", 8) + s("Qwen3.8-Flash-Next-NVFP4-GPTQ")
           + s("qwen4exp.block_count") + struct.pack("<I", 4) + struct.pack("<I", 1))
    names = ["token_embd.weight", "blk.0.ple_key.weight", "blk.0.ple_value.weight"]
    if per_layer:
        names.append("per_layer_token_embd.weight")
    tensor_start = 24 + len(kvs)          # magic+version+n_tensors+n_kv + KV-область
    body, offs_pos, pos = [], [], 0
    for n in names:
        t = s(n) + struct.pack("<I", 2) + struct.pack("<QQ", 4, 4) + struct.pack("<IQ", 0, 0)
        offs_pos.append(tensor_start + pos + len(t) - 8)
        body.append(t)
        pos += len(t)
    hdr = b"GGUF" + struct.pack("<IQQ", 3, len(names), 2) + kvs + b"".join(body)
    data_start = (len(hdr) + 31) // 32 * 32
    buf = bytearray(hdr)
    for i, p in enumerate(offs_pos):
        buf[p:p + 8] = struct.pack("<Q", data_start + i * 64)
    with open(path, "wb") as fh:
        fh.write(bytes(buf))
        fh.write(b"\0" * (data_start - len(hdr) + len(names) * 64))
    return path


class TestStrataDenseExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dense = _write_qwen4exp_gguf(
            os.path.join(self.tmp, "qwen-nvfp4-gptq-dense.gguf"), per_layer=False)
        self.full = _write_qwen4exp_gguf(
            os.path.join(self.tmp, "qwen-nvfp4-gptq-full.gguf"), per_layer=True)

    def _row(self, rows, path):
        for r in rows:
            if os.path.normcase(r["first_path"]) == os.path.normcase(path):
                return r
        self.fail("row not found: %s" % path)

    def test_engine_of_dense_export(self):
        # dense-экспорт: qwen4exp без per_layer_token_embd.weight -> strata
        assert catalog.engine_of("qwen-nvfp4-gptq-dense.gguf", "qwen4exp",
                                 has_per_layer_token_embd=False) == "strata"
        # полный формат llama.cpp: тензор есть -> llama.cpp
        assert catalog.engine_of("qwen-nvfp4-gptq-full.gguf", "qwen4exp",
                                 has_per_layer_token_embd=True) == "llama.cpp"
        # заголовок не разобран (None) - статус-кво, имя/арх без маркера
        assert catalog.engine_of("qwen-nvfp4-gptq-dense.gguf", "qwen4exp") == "llama.cpp"
        # другие архитектуры не затронуты
        assert catalog.engine_of("m-Q4_K_M.gguf", "qwen3moe",
                                 has_per_layer_token_embd=False) == "llama.cpp"
        # .strata-пак остаётся strata независимо от флага
        assert catalog.engine_of("Qwen.strata", "qwen4exp",
                                 has_per_layer_token_embd=True) == "strata"

    def test_weights_parses_flag(self):
        w = slate.Weights(self.dense)
        assert w.ok and w.arch == "qwen4exp"
        assert w.has_per_layer_token_embd is False
        w2 = slate.Weights(self.full)
        assert w2.ok and w2.arch == "qwen4exp"
        assert w2.has_per_layer_token_embd is True

    def test_scan_local_labels_strata(self):
        rows = catalog.scan_local(self.tmp, slate.Weights, "")
        dense = self._row(rows, self.dense)
        assert dense["engine"] == "strata"
        assert dense["runnable"] is False
        full = self._row(rows, self.full)
        assert full["engine"] == "llama.cpp"
        assert full["runnable"] is True

    def test_plan_model_load_routes_strata(self):
        assert slate.plan_model_load(self.dense)["engine"] == "strata"
        assert slate.plan_model_load(self.full)["engine"] == "llama.cpp"

    def test_model_path_problem(self):
        assert slate.model_path_problem(self.dense) == slate.STRATA_MODEL_PROBLEM
        assert slate.model_path_problem(self.full) == ""

    def test_is_strata_artifact(self):
        assert slate._is_strata_artifact(self.dense) is True
        assert slate._is_strata_artifact(self.full) is False


if __name__ == "__main__":
    unittest.main(verbosity=2)