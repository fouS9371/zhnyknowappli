"""用已配置的对话模型，从本次检索到的片段里挖掘知识点。"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request

from app.config import Settings
from app.preferences import llm_target
from app.retrieval import focus_excerpt

log = logging.getLogger("zhny")

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def configured(settings: Settings) -> bool:
    return llm_target(settings) is not None


def _endpoint(base: str) -> str:
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _post(base: str, key: str, payload: dict) -> dict:
    request = urllib.request.Request(
        _endpoint(base),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        if key:
            detail = detail.replace(key, "[redacted]")
        log.warning("llm http %s", exc.code)
        raise RuntimeError(f"model http {exc.code}: {detail[:180]}") from exc
    except Exception as exc:
        message = str(exc).replace(key, "[redacted]") if key else str(exc)
        log.warning("llm request failed: %s", message[:180])
        raise RuntimeError("model request failed") from exc


def complete(settings: Settings, prompt: str) -> str:
    target = llm_target(settings)
    if target is None:
        raise RuntimeError("model is not configured")
    base, model, key = target
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 900,
        # 思考会占满回复额度，正文变成空字符串，挖掘就退回摘录。
        "thinking": {"type": "disabled"},
    }
    try:
        body = _post(base, key, payload)
    except RuntimeError as exc:
        if "thinking" in payload and str(exc).startswith("model http 400"):
            payload.pop("thinking")
            body = _post(base, key, payload)
        else:
            raise
    try:
        content = body["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("model reply was not readable") from exc
    if not str(content).strip():
        raise RuntimeError("model reply was empty")
    return content


def _loads(raw: str) -> dict:
    text = (raw or "").strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


_NUMBER = re.compile(r"\d+(?:\.\d+)?%?")


def _norm(text: str) -> str:
    folded = re.sub(r"\s+", " ", text or "").strip().lower()
    return re.sub(r"(\d)\s+%", r"\1%", folded)


def _evidence_supports(evidence: str, passage: str) -> bool:
    quote = _norm(evidence)
    source = _norm(passage)
    if len(quote) < 12 or not source:
        return False
    if quote in source:
        return True
    words = re.findall(r"[a-z][a-z0-9]{3,}", quote)
    if len(words) < 4:
        return False
    return sum(word in source for word in words) / len(words) >= 0.8


def _numbers_fit(claim: str, passage: str) -> bool:
    source = _norm(passage)
    return all(number in source for number in _NUMBER.findall(_norm(claim)))


def mine_findings(raw: str, hits: list[dict]) -> dict:
    """丢掉对不上本次检索原文的知识点。"""
    allowed = {int(hit["chunk_id"]): hit for hit in hits}
    data = _loads(raw)
    items = data.get("findings")
    if items is None:
        items = []
    if not isinstance(items, list):
        raise ValueError("findings was not a list")
    findings = []
    used: list[dict] = []
    seen: set[int] = set()
    seen_claims: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        claim = re.sub(r"\s+", " ", str(item.get("claim") or "")).strip()
        claim = re.sub(r"片段\s*\d+\s*(?:记载|提到|指出)?[，,]?\s*", "", claim)
        claim = claim.strip(" ，,。:：")
        if not claim:
            continue
        claim = claim[:400]
        evidence = re.sub(r"\s+", " ", str(item.get("evidence") or "")).strip()[:240]
        ids: list[int] = []
        for value in item.get("chunk_ids") or []:
            try:
                chunk_id = int(value)
            except (TypeError, ValueError):
                continue
            if chunk_id not in allowed or chunk_id in ids:
                continue
            passage = str(allowed[chunk_id].get("text") or allowed[chunk_id].get("excerpt") or "")
            if _evidence_supports(evidence, passage) and _numbers_fit(claim, passage):
                ids.append(chunk_id)
        if not ids:
            continue
        claim_key = _norm(claim)
        if claim_key in seen_claims:
            continue
        seen_claims.add(claim_key)
        sources = []
        for chunk_id in ids:
            hit = allowed[chunk_id]
            sources.append(
                {
                    "chunk_id": chunk_id,
                    "title": hit["title"],
                    "page_start": hit["page_start"],
                    "document_id": hit["document_id"],
                }
            )
            if chunk_id not in seen:
                seen.add(chunk_id)
                passage = str(hit.get("text") or hit.get("excerpt") or "")
                cited = {key: value for key, value in hit.items() if key not in {"keyword", "text"}}
                cited["excerpt"] = focus_excerpt(passage, evidence or claim)
                used.append(cited)
        findings.append({"claim": claim, "chunk_ids": ids, "sources": sources})
    if not findings:
        return {
            "answer": "检索到的片段里还挖不出可核对的知识点。下面如有材料，只是最接近的原文，不能当成结论。",
            "insufficient": True,
            "mode": "mined",
            "findings": [],
            "citations": [
                {key: value for key, value in hit.items() if key not in {"keyword", "text"}}
                for hit in hits[:3]
            ],
        }
    lines = ["下面是从本次检索到的原文里挖出的知识点。每条都能回到后面的摘录。"]
    for index, finding in enumerate(findings, start=1):
        lines.append(f"{index}. {finding['claim']}")
    return {
        "answer": "\n".join(lines),
        "insufficient": False,
        "mode": "mined",
        "findings": findings,
        "citations": used,
    }


def mine_prompt(question: str, passages: list[dict]) -> str:
    blocks = []
    for item in passages:
        blocks.append(
            "\n".join(
                [
                    f"片段 {item['chunk_id']}",
                    f"文献：{item['title']}",
                    f"页码：{item['page_start']}",
                    item["text"],
                ]
            )
        )
    return (
        "你在已检索到的文献片段上挖掘知识点。只写片段里直接写明的内容，不要补充片段里没有的数字、年份、方法或结论。\n"
        "每个知识点用一句中文，不要在句子里写「片段」或编号。\n"
        "evidence 必须是对应片段里连续出现的原文，至少十几个字符，不要翻译或改写。chunk_ids 只能填写下面给出的编号。\n"
        "片段里只要出现与问题相关的记载，就要写成知识点并附上原文短句，不要返回空数组。只有片段完全没有相关记载时，才返回 {\"findings\":[]}。\n"
        "能分开的发现分成多条，最多 4 条。同一意思不要重复。\n"
        "只返回 JSON，形如 {\"findings\":[{\"claim\":\"...\",\"chunk_ids\":[1],\"evidence\":\"...\"}]}\n\n"
        f"问题：{question}\n\n"
        + "\n\n".join(blocks)
    )
