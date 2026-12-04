"""嵌入：默认可离线的字符片段，也可以换用 BAAI/bge-m3。

换模型时只新增片段，不改已经发布的向量。
"""

from __future__ import annotations

import hashlib
import os
import struct

MODEL = "local-ngram"
BGE = "BAAI/bge-m3"
ALLOWED = (MODEL, BGE)
DIM = 256

_bge = None


def tokenize(text: str) -> list[str]:
    compact = "".join(text.lower().split())
    if len(compact) < 2:
        return [compact] if compact else []
    return [compact[index : index + 2] for index in range(len(compact) - 1)]


def embed_texts(texts: list[str], model: str = MODEL) -> list[bytes]:
    if model == MODEL:
        return [_ngram(text) for text in texts]
    if model == BGE:
        return _bge_encode(texts)
    raise ValueError(model)


def embed(text: str, model: str = MODEL) -> bytes:
    return embed_texts([text], model)[0]


def cosine(left: bytes, right: bytes) -> float:
    if len(left) != len(right) or len(left) % 4:
        return 0.0
    left_values = struct.unpack(f"<{len(left) // 4}f", left)
    right_values = struct.unpack(f"<{len(right) // 4}f", right)
    dot = sum(a * b for a, b in zip(left_values, right_values))
    left_norm = sum(value * value for value in left_values) ** 0.5
    right_norm = sum(value * value for value in right_values) ** 0.5
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def _ngram(text: str) -> bytes:
    vector = [0.0] * DIM
    for token in tokenize(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        slot = int.from_bytes(digest[:4], "little") % DIM
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[slot] += sign
    norm = sum(value * value for value in vector) ** 0.5 or 1.0
    return struct.pack(f"<{DIM}f", *(value / norm for value in vector))


def _bge_encode(texts: list[str]) -> list[bytes]:
    global _bge
    if _bge is None:
        os.environ.setdefault("USE_TF", "0")
        os.environ.setdefault("USE_FLAX", "0")
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RuntimeError("bge-m3 还没有安装") from exc
        device = os.environ.get("EMBEDDING_DEVICE", "").strip()
        if not device:
            device = "cpu"
            try:
                import torch
                if torch.cuda.is_available():
                    device = "cuda"
            except Exception:
                device = "cpu"
        _bge = SentenceTransformer(BGE, device=device)
        _bge.max_seq_length = 512
    rows = _bge.encode(
        [text or " " for text in texts],
        normalize_embeddings=True,
        batch_size=8,
        show_progress_bar=False,
    )
    packed: list[bytes] = []
    for row in rows:
        values = [float(value) for value in row]
        packed.append(struct.pack(f"<{len(values)}f", *values))
    return packed
