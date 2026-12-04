from __future__ import annotations

import re
from typing import Any

from app import embeddings
from app.embeddings import cosine, embed

_WORD = re.compile(r"[A-Za-z0-9]{2,}")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_CITE = re.compile(r"(?i)doi\.org|\bdoi:|et al\.|https?://")


def _bibliography_like(text: str) -> bool:
    return len(_YEAR.findall(text)) >= 4 and len(_CITE.findall(text)) >= 2


def _keyword_score(query: str, text: str) -> float:
    query_norm = query.strip().lower()
    text_norm = text.lower()
    if len(query_norm) >= 2 and query_norm in text_norm:
        return 1.0
    tokens = [token.lower() for token in _WORD.findall(query)]
    cjk = re.findall(r"[\u4e00-\u9fff]", query)
    if len(cjk) >= 2:
        tokens.append("".join(cjk))
    if not tokens:
        return 0.0
    hits = 0
    for token in tokens:
        if token and token in text_norm:
            hits += 1
    return hits / len(tokens)


def usable_for_mining(text: str, is_reference: bool) -> bool:
    """参考文献和文献列表只适合当摘录，不拿去生成知识点。"""
    if is_reference or _bibliography_like(text or ""):
        return False
    return True


def focus_excerpt(text: str, probe: str, limit: int = 280) -> str:
    return _excerpt(text, probe, limit)


def passage_window(text: str, probes: list[str], limit: int = 700) -> str:
    """截取靠近问题用语的一段，避免只把片段开头交给模型。"""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    folded = cleaned.lower()
    index = -1
    for probe in probes:
        token = (probe or "").strip().lower()
        if len(token) < 3:
            continue
        found = folded.find(token)
        if found >= 0 and (index < 0 or found < index):
            index = found
    if index < 0:
        return cleaned[:limit]
    start = max(0, index - limit // 4)
    return cleaned[start : start + limit]


def _excerpt(text: str, query: str, limit: int = 220) -> str:
    folded = text.lower()
    probe = query.strip().lower()
    index = folded.find(probe) if len(probe) >= 2 else -1
    if index < 0:
        for token in _WORD.findall(probe):
            index = folded.find(token.lower())
            if index >= 0:
                break
    if index < 0:
        snippet = text.strip()
    else:
        start = max(0, index - 60)
        snippet = text.strip()[start : start + limit]
        if start > 0:
            snippet = "…" + snippet
    snippet = re.sub(r"\s+", " ", snippet).strip()
    if len(snippet) > limit:
        snippet = snippet[: limit - 1] + "…"
    return snippet


def search_chunks(
    chunks: list[dict[str, Any]],
    query: str,
    *,
    include_references: bool = False,
    limit: int = 8,
    model: str = "local-ngram",
) -> list[dict[str, Any]]:
    cleaned = query.strip()
    if not cleaned or not chunks:
        return []
    names = {str(chunk.get("embed_model") or "") for chunk in chunks}
    names.discard("")
    chosen = next(iter(names)) if len(names) == 1 else model
    if chosen not in embeddings.ALLOWED:
        chosen = embeddings.MODEL
    query_vector = embed(cleaned, chosen)
    ranked: list[dict[str, Any]] = []
    for chunk in chunks:
        keyword = _keyword_score(cleaned, chunk["text"])
        semantic = cosine(query_vector, chunk["embedding"] or b"")
        semantic = max(0.0, semantic)
        score = 0.45 * keyword + 0.55 * semantic
        if not include_references and (chunk["is_reference"] or _bibliography_like(chunk["text"])):
            score *= 0.2
        if score < 0.12:
            continue
        ranked.append(
            {
                "chunk_id": chunk["id"],
                "document_id": chunk["document_id"],
                "title": chunk["title"],
                "authors": chunk["authors"],
                "year": chunk["year"],
                "page_start": chunk["page_start"],
                "page_end": chunk["page_end"],
                "section": chunk["section"],
                "is_reference": bool(chunk["is_reference"]),
                "score": round(score, 4),
                "keyword": keyword > 0,
                "excerpt": _excerpt(chunk["text"], cleaned),
            }
        )
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[: max(1, min(limit, 30))]


def compose_excerpt_answer(question: str, hits: list[dict[str, Any]]) -> dict[str, Any]:
    useful = [hit for hit in hits if hit["keyword"] or hit["score"] >= 0.22]
    if not useful:
        return {
            "answer": "库内已发布文献里没有足够依据回答这个问题。下面如有材料，只是最接近的片段，不能当成结论。",
            "insufficient": True,
            "mode": "excerpt",
            "citations": [
                {key: value for key, value in hit.items() if key != "keyword"}
                for hit in hits[:3]
            ],
        }
    lines = ["以下内容整理自已发布文献的原文摘录，不是模型撰写的综述。"]
    citations = []
    for index, hit in enumerate(useful[:4], start=1):
        lines.append(f"[{index}] {hit['excerpt']}")
        citations.append({key: value for key, value in hit.items() if key != "keyword"})
    return {
        "answer": "\n".join(lines),
        "insufficient": False,
        "mode": "excerpt",
        "citations": citations,
    }
