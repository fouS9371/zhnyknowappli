"""从一篇文献的正文里抽出可核对的内容。对不上原文的条目丢掉，不改片段。"""

from __future__ import annotations

import re

from app.llm import _evidence_supports, _loads, _numbers_fit
from app.retrieval import usable_for_mining

KINDS = ("question", "method", "data", "result", "claim")
LABELS = {
    "question": "研究问题",
    "method": "方法",
    "data": "数据",
    "result": "结果",
    "claim": "主张",
}


def select_passages(chunks: list[dict]) -> list[dict]:
    """取正文里分散的几段，跳过参考文献。模型只看到节选，核对用整段。"""
    body = []
    for chunk in chunks:
        text = str(chunk.get("text") or "").strip()
        if not usable_for_mining(text, bool(chunk.get("is_reference"))):
            continue
        body.append(chunk)
    if not body:
        return []
    count = len(body)
    indexes = sorted({0, count // 3, (2 * count) // 3, count - 1})
    passages = []
    for index in indexes:
        chunk = body[index]
        full = str(chunk["text"])
        passages.append(
            {
                "page_start": int(chunk["page_start"]),
                "full": full,
                "window": re.sub(r"\s+", " ", full).strip()[:900],
            }
        )
    return passages


def understand_prompt(passages: list[dict]) -> str:
    blocks = []
    for item in passages:
        blocks.append(f"第 {item['page_start']} 页\n{item['window']}")
    joined = "\n\n".join(blocks)
    return (
        "你在整理一篇论文里能够回到原文的内容。只能使用下面片段中的原句。\n"
        "每条用中文写 text，不要夹进英文句子；缩写可以保留。evidence 抄一段连续原文。\n"
        "kind 只能是 question、method、data、result、claim，每种最多一条。\n"
        "question 是研究问题，method 是方法，data 是数据或样本，result 是结果，claim 是主张。\n"
        "片段里对不上的项目不要写，不要编数字，不要出现「片段」。\n"
        "能对应上的项目要写出来。只有这些片段里确实没有上述内容时才返回空数组。\n"
        '只返回 JSON：{"items":[{"kind":"question","text":"...","evidence":"..."}]}\n\n'
        f"{joined}"
    )


def accept_understanding(raw: str, passages: list[dict]) -> list[dict]:
    """只留下 evidence 和数字都能在某一段正文里对上的条目。"""
    data = _loads(raw)
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("items was not a list")
    kept: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or len(kept) >= len(KINDS):
            continue
        kind = str(item.get("kind") or "").strip()
        if kind not in KINDS or kind in seen:
            continue
        text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        text = re.sub(r"片段\s*\d+\s*(?:记载|提到|指出)?[，,]?\s*", "", text)
        text = text.strip(" ，,。:：")[:200]
        evidence = re.sub(r"\s+", " ", str(item.get("evidence") or "")).strip()[:240]
        if not text or not evidence:
            continue
        match = _matching_passage(evidence, text, passages)
        if match is None:
            continue
        seen.add(kind)
        kept.append(
            {
                "kind": kind,
                "text": text,
                "evidence": evidence,
                "page": match["page_start"],
            }
        )
    return kept


def _matching_passage(evidence: str, text: str, passages: list[dict]) -> dict | None:
    for passage in passages:
        source = passage["full"]
        if _evidence_supports(evidence, source) and _numbers_fit(text, source):
            return passage
    return None
