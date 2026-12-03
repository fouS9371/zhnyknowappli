"""在一次问答钉住的快照里多次检索，再交卷。不能访问网页或文件路径。"""

from __future__ import annotations

import logging
import re

from app.config import Settings
from app.glossary import expand_query
from app import llm
from app.retrieval import passage_window, search_chunks, usable_for_mining

log = logging.getLogger("zhny")

MAX_SEARCHES = 4
MAX_READS = 2
MAX_TURNS = 6


def parse_decision(raw: str) -> dict:
    """只接受检索、阅读或交卷。别的动作当作无法继续。"""
    data = llm._loads(raw)
    if "findings" in data and "action" not in data:
        return {"action": "finish"}
    action = str(data.get("action") or "").strip().lower()
    if action == "finish":
        return {"action": "finish"}
    if action == "search":
        query = re.sub(r"\s+", " ", str(data.get("query") or "")).strip()[:120]
        if not re.search(r"[\w\u4e00-\u9fff]", query):
            raise ValueError("empty search")
        return {"action": "search", "query": query}
    if action == "read":
        ids: list[int] = []
        for value in data.get("chunk_ids") or []:
            try:
                chunk_id = int(value)
            except (TypeError, ValueError):
                continue
            if chunk_id not in ids:
                ids.append(chunk_id)
        return {"action": "read", "chunk_ids": ids[:4]}
    raise ValueError("unknown action")


def planner_prompt(question: str, traces: list[dict], hits: list[dict], notes: list[str]) -> str:
    done = []
    for index, trace in enumerate(traces, start=1):
        titles = "、".join(item["title"] for item in trace["hits"][:4]) or "没有命中"
        done.append(f"{index}. {trace['query']} → {titles}")
    catalog = []
    ranked = sorted(hits, key=lambda item: item["score"], reverse=True)[:8]
    for hit in ranked:
        catalog.append(
            f"片段 {hit['chunk_id']}｜{hit['title']}｜第 {hit['page_start']} 页｜{hit['excerpt'][:160]}"
        )
    read = "\n\n".join(notes) if notes else "还没有阅读正文。"
    return (
        "你在本次问答钉住的文献版本里决定下一步。不能访问网页，不能索要文件路径，不能修改文献。\n"
        "只返回 JSON，不要写推理过程。\n"
        '继续检索：{"action":"search","query":"简短检索词"}\n'
        '阅读已经命中的片段：{"action":"read","chunk_ids":[1]}\n'
        '材料够了：{"action":"finish"}\n'
        "检索词不要重复。阅读的编号必须来自下面的命中列表。最多检索 4 次。\n\n"
        f"问题：{question}\n\n"
        "已经检索：\n"
        + ("\n".join(done) if done else "还没有")
        + "\n\n命中片段：\n"
        + ("\n".join(catalog) if catalog else "没有")
        + "\n\n已阅读：\n"
        + read
    )


def _read_note(chunk_ids: list[int], pool: dict[int, dict], chunks: list[dict]) -> str:
    text_of = {chunk["id"]: chunk["text"] for chunk in chunks}
    lines = []
    for chunk_id in chunk_ids:
        hit = pool.get(chunk_id)
        if hit is None:
            lines.append(f"编号 {chunk_id} 不在这次检索结果里。")
            continue
        text = re.sub(r"\s+", " ", text_of.get(chunk_id, ""))
        if not usable_for_mining(text, bool(hit.get("is_reference"))):
            lines.append(f"编号 {chunk_id} 是参考文献列表，不展开。")
            continue
        window = passage_window(text, [hit.get("excerpt") or ""])
        lines.append(f"片段 {chunk_id}\n{hit['title']}\n第 {hit['page_start']} 页\n{window}")
    return "\n\n".join(lines)


def _public_trace(query: str, terms: list[str], hits: list[dict]) -> dict:
    seen: set[tuple] = set()
    public = []
    for hit in hits:
        key = (hit["document_id"], hit["page_start"], hit["title"])
        if key in seen:
            continue
        seen.add(key)
        public.append(
            {"title": hit["title"], "page_start": hit["page_start"], "document_id": hit["document_id"]}
        )
        if len(public) >= 4:
            break
    return {"query": query, "expanded_terms": terms, "hits": public}


def plan_searches(settings: Settings, question: str, chunks: list[dict]) -> tuple[list[dict], list[dict], list[str]]:
    """先按问题检索，再由模型决定是否换词或阅读。第 5 次检索不会执行。"""
    traces: list[dict] = []
    pool: dict[int, dict] = {}
    seen_queries: set[str] = set()
    notes: list[str] = []

    def do_search(query: str) -> bool:
        key = re.sub(r"\s+", " ", query).strip().lower()
        if not key or key in seen_queries or len(traces) >= MAX_SEARCHES:
            return False
        seen_queries.add(key)
        expanded, terms = expand_query(query)
        hits = search_chunks(chunks, expanded, limit=8, model=settings.embedding_model)
        for hit in hits:
            current = pool.get(hit["chunk_id"])
            if current is None or hit["score"] > current["score"]:
                pool[hit["chunk_id"]] = hit
        traces.append(_public_trace(query, terms, hits))
        return True

    do_search(question)
    turns = 0
    reads = 0
    while turns < MAX_TURNS and len(traces) < MAX_SEARCHES:
        turns += 1
        try:
            raw = llm.complete(settings, planner_prompt(question, traces, list(pool.values()), notes))
            decision = parse_decision(raw)
        except Exception:
            log.warning("research agent stopped planning")
            break
        if decision["action"] == "search":
            if not do_search(decision["query"]):
                break
        elif decision["action"] == "read" and reads < MAX_READS:
            reads += 1
            notes.append(_read_note(decision["chunk_ids"], pool, chunks))
        else:
            break
    terms: list[str] = []
    for trace in traces:
        for term in trace["expanded_terms"]:
            if term not in terms:
                terms.append(term)
    ranked = sorted(pool.values(), key=lambda item: item["score"], reverse=True)
    return traces, ranked, terms
