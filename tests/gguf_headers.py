# tests/gguf_headers.py
"""Фикстуры заголовков GGUF для тестов: файл с тензорами нужного типа.

Тесты предложения движка должны видеть ровно то, что видит Weights(): шапку
GGUF (general.name, general.architecture) и ggml-типы тензоров. Байты
собираются здесь, поэтому ни сеть, ни C:\\llama, ни настоящие модели не нужны.

Запуск напрямую не нужен: модуль импортируют тесты.
"""
import struct


def gguf_bytes(tensor_types=(142,), name="Ternary-Bonsai-2.5-27B-PQ2_0",
               arch="qwen35", tensors=None):
    """Байты минимального GGUF: метаданные + по тензору на каждый тип.

    tensor_types — ggml-типы тензоров (142 = PQ2_0 форка PrismML, 12 = Q4_K);
    tensors — явные (имя, тип) пары, если имена важны для теста.
    """
    def s(text):
        raw = str(text).encode("utf-8")
        return struct.pack("<Q", len(raw)) + raw

    def kv(key, value):
        return s(key) + struct.pack("<I", 8) + s(value)

    pairs = list(tensors or [("blk.0.attn_q.weight", int(t)) for t in tensor_types])
    meta = kv("general.name", name) + kv("general.architecture", arch)
    meta += kv("general.file_type", "0")
    body = b""
    for idx, (tensor_name, tensor_type) in enumerate(pairs):
        body += (s(tensor_name) + struct.pack("<I", 2) + struct.pack("<QQ", 5120, 248320)
                 + struct.pack("<I", int(tensor_type)) + struct.pack("<Q", idx * 4096))
    header = b"GGUF" + struct.pack("<IQQ", 3, len(pairs), 3)
    return header + meta + body + b"\0" * 64


def write_gguf(path, **kw):
    """Записать фикстуру в path и вернуть путь строкой (как ждёт Weights)."""
    with open(path, "wb") as fh:
        fh.write(gguf_bytes(**kw))
    return str(path)
