from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import fitz

MIN_CHARS = 40
CHUNK_SIZE = 900
CHUNK_OVERLAP = 120

_REF_HEADING = re.compile(r"(?i)^(references|bibliography|参考文献)\s*$")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")


class IngestError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class ChunkDraft:
    ordinal: int
    page_start: int
    page_end: int
    text: str
    is_reference: bool
    text_hash: str


def extract_pages(path: Path) -> list[tuple[int, str]]:
    try:
        document = fitz.open(path)
    except Exception as exc:
        raise IngestError("无法打开这个 PDF") from exc
    try:
        if document.is_encrypted and not document.authenticate(""):
            raise IngestError("文件已加密，无法读取")
        pages: list[tuple[int, str]] = []
        for index, page in enumerate(document):
            pages.append((index + 1, page.get_text("text") or ""))
        return pages
    finally:
        document.close()


def usable_char_count(pages: list[tuple[int, str]]) -> int:
    return sum(len(re.sub(r"\s+", "", text)) for _, text in pages)


def guess_title(first_page: str, fallback: str) -> str:
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    for line in lines:
        if 12 <= len(line) <= 240 and not _REF_HEADING.match(line):
            return line
    cleaned = re.sub(r"\s+", " ", fallback).strip()
    return cleaned[:240] or "未命名文献"


def guess_year(first_page: str) -> str:
    match = _YEAR.search(first_page)
    return match.group(0) if match else ""


def _edge(text: str) -> tuple[str | None, str | None]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None, None
    return lines[0], lines[-1]


def strip_repeated_edges(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    if len(pages) < 3:
        return pages
    edges = [_edge(text) for _, text in pages]
    heads: Counter[str] = Counter()
    foots: Counter[str] = Counter()
    for head, foot in edges:
        if head and len(head) < 80:
            heads[head] += 1
        if foot and len(foot) < 80:
            foots[foot] += 1
    threshold = len(pages) / 2
    drop_heads = {line for line, count in heads.items() if count >= threshold}
    drop_foots = {line for line, count in foots.items() if count >= threshold}
    cleaned: list[tuple[int, str]] = []
    for (page_no, text), (head, foot) in zip(pages, edges):
        lines = text.splitlines()
        if head in drop_heads:
            removed = False
            kept = []
            for line in lines:
                if not removed and line.strip() == head:
                    removed = True
                    continue
                kept.append(line)
            lines = kept
        if foot in drop_foots and foot != head:
            for index in range(len(lines) - 1, -1, -1):
                if lines[index].strip() == foot:
                    del lines[index]
                    break
        cleaned.append((page_no, "\n".join(lines)))
    return cleaned


def chunk_pages(pages: list[tuple[int, str]]) -> list[ChunkDraft]:
    blocks: list[tuple[int, str, bool]] = []
    in_references = False
    for page_no, text in strip_repeated_edges(pages):
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        if not paragraphs and text.strip():
            paragraphs = [text.strip()]
        for paragraph in paragraphs:
            if _REF_HEADING.match(paragraph):
                in_references = True
                continue
            blocks.append((page_no, paragraph, in_references))

    drafts: list[ChunkDraft] = []
    buffer: list[tuple[int, str, bool]] = []
    size = 0

    def emit(keep_overlap: bool) -> None:
        nonlocal buffer, size
        if not buffer:
            return
        text = "\n\n".join(part for _, part, _ in buffer).strip()
        if text:
            drafts.append(
                ChunkDraft(
                    ordinal=len(drafts),
                    page_start=buffer[0][0],
                    page_end=buffer[-1][0],
                    text=text,
                    is_reference=all(flag for _, _, flag in buffer),
                    text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
        if keep_overlap and len(text) > CHUNK_OVERLAP and buffer:
            tail = buffer[-1]
            buffer = [tail]
            size = len(tail[1])
        else:
            buffer = []
            size = 0

    for block in blocks:
        paragraph = block[1]
        if size and size + len(paragraph) > CHUNK_SIZE:
            emit(True)
        buffer.append(block)
        size += len(paragraph)
    emit(False)
    return [draft for draft in drafts if draft.text]


def prepare(path: Path) -> tuple[list[ChunkDraft], str, str, int]:
    pages = extract_pages(path)
    count = usable_char_count(pages)
    if count < MIN_CHARS:
        raise IngestError(f"缺少可用文本层（抽出 {count} 个字符）")
    drafts = chunk_pages(pages)
    if not drafts:
        raise IngestError(f"缺少可用文本层（抽出 {count} 个字符）")
    first = pages[0][1] if pages else ""
    return drafts, guess_title(first, path.stem), guess_year(first), count
