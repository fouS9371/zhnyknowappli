from __future__ import annotations

import hashlib
import math
import re
import struct

MODEL = "local-ngram"
DIM = 256

_WORD = re.compile(r"[a-z0-9]{2,}")
_CJK = re.compile(r"[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    words = _WORD.findall(lowered)
    tokens = list(words)
    tokens.extend(f"{words[i]}_{words[i + 1]}" for i in range(len(words) - 1))
    chars = _CJK.findall(lowered)
    tokens.extend(chars)
    tokens.extend(chars[i] + chars[i + 1] for i in range(len(chars) - 1))
    return tokens


def embed(text: str, model: str = MODEL) -> bytes:
    if model != MODEL:
        raise ValueError(model)
    vector = [0.0] * DIM
    for token in tokenize(text):
        digest = hashlib.blake2s(token.encode("utf-8"), digest_size=8).digest()
        number = int.from_bytes(digest, "little")
        index = number % DIM
        sign = 1.0 if ((number >> 8) & 1) == 0 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return struct.pack(f"<{DIM}f", *(value / norm for value in vector))


def cosine(left: bytes, right: bytes) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    count = len(left) // 4
    a = struct.unpack(f"<{count}f", left)
    b = struct.unpack(f"<{count}f", right)
    return float(sum(x * y for x, y in zip(a, b)))
