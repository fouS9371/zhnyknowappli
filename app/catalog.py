"""从论文前几页整理题名、类别、材料和方向。

文件名和页眉经常不可用。题名优先取正文，关键词优先取摘要后的 Keywords。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.doi import extract_doi

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_DOI = re.compile(r"(?i)https?://|doi\.org|\bdoi:\s*10\.|10\.\d{4,}/")
_STOP = re.compile(r"(?i)^(abstract|a b s t r a c t|summary|introduction|highlights|keywords?|key words|关键词)\b")
_JUNK = re.compile(
    r"(?i)^(academic editor|edited by|guest editor|received\b|revised\b|accepted\b|"
    r"available online|published\b|citation:|copyright|©|open access|correspondence|"
    r"type original|research paper|accepted manuscript|systematic review|"
    r"check for updates|advance access|contents lists available|"
    r"journal of |veterinary medicine|frontiers in |computers and electronics|"
    r"articles?\s+\d|www\.|http)"
)
_AUTHOR_LINE = re.compile(r"@|university|department|institute|\b[A-Z]\.\s*[A-Z]\.")
_PUBLISHED_LINE = re.compile(r"(?i)received|accepted|published|copyright|©")

_SPECIES = (
    ("猪只", ("swine", "pig", "pork", "piglet")),
    ("牛", ("dairy", "cattle", "cow")),
    ("家禽", ("poultry", "chicken", "broiler")),
    ("食物系统", ("hunger", "food demand", "food security")),
    ("畜牧", ("livestock", "animal", "farm")),
)
_DIRECTIONS = (
    ("声音监测", ("vocal", "acoustic", "sound-based", "sound based", "pig sound")),
    ("视觉监测", ("computer vision", "machine vision", "camera", "rgb-based", "rgb based")),
    ("可穿戴", ("wearable", "collar")),
    ("行为监测", ("activity", "behavior", "behaviour", "anomaly")),
    ("排放", ("greenhouse", "emission")),
    ("疫病健康", ("disease", "fever", "infectious", "illness", "diagnostic", "biosensor")),
    ("方法", ("feature selection", "shap")),
    ("精准畜牧", ("precision livestock", "internet of things", "iot")),
)
_REVIEW = ("systematic review", "meta-analysis", "meta analysis", "literature review", "review")


@dataclass
class PaperProfile:
    title: str
    year: str
    category: str
    kind: str
    direction: str
    keywords: list[str]
    doi: str = ""

    @property
    def keyword_text(self) -> str:
        return ", ".join(self.keywords)


def clean_filename(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"^\d+\s*[-_.]\s*", "", stem)
    stem = stem.replace("_", " ").replace("‑", "-").replace("−", "-")
    stem = re.sub(r"\s+", " ", stem).strip(" .-")
    return stem[:180]


def _lines(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]


def _junk(line: str) -> bool:
    if not line or len(line) < 4:
        return True
    if _DOI.search(line):
        return True
    if _JUNK.match(line.strip(" :.|")):
        return True
    if re.match(r"(?i)^(review|introduction|abstract|keywords?)\s*$", line):
        return True
    if re.search(r"\b(?:19|20)\d{2}\b.+\d", line) and len(line) < 110 and line.count(" ") < 12:
        return True
    return False


def _authorish(line: str) -> bool:
    if re.search(r",\s*\d+\b", line):
        return True
    words = [word for word in re.split(r"[\s,]+", line) if word]
    if not 2 <= len(words) <= 6 or len(line) > 70:
        return False
    capitals = [word for word in words if re.match(r"[A-Z]", word)]
    return len(capitals) >= 2 and "," in line


def _title_from_text(text: str) -> str:
    collected: list[str] = []
    for line in _lines(text):
        if not line:
            if collected:
                break
            continue
        if _STOP.match(line):
            break
        if _junk(line) or _JUNK.match(line):
            continue
        if collected and (_authorish(line) or _AUTHOR_LINE.search(line)):
            break
        line = re.split(r"\s+(?=[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2},\s*\d)", line)[0]
        line = re.split(r"(?i)\s+©|\s+academic editor", line)[0].strip()
        if not line or _junk(line):
            continue
        if len(line) > 180:
            line = line[:180].rsplit(" ", 1)[0]
        collected.append(line)
        if sum(len(part) for part in collected) > 160:
            break
    title = re.sub(r"\s+", " ", " ".join(collected)).strip(" .-")
    trimmed = re.sub(r"\s+(?:[A-Z][a-z]+\s+){1,3}[A-Z][a-z]+$", "", title)
    if _usable_title(trimmed):
        title = trimmed
    return title[:180]


def _usable_title(title: str) -> bool:
    if _DOI.search(title) or _JUNK.match(title):
        return False
    if re.search(r"(?i)academic editor|contents lists|advance access|citation:", title):
        return False
    words = re.findall(r"[A-Za-z]{2,}|[\u4e00-\u9fff]{2,}", title)
    return len(words) >= 4


def _filename_in_text(text: str, filename: str) -> str:
    cleaned = clean_filename(filename)
    words = re.findall(r"[A-Za-z]{4,}", cleaned)
    if len(words) < 4:
        return ""
    haystack = re.sub(r"[^a-z0-9]+", " ", text.lower())
    pattern = r"\s+".join(re.escape(word.lower()) for word in words[:5])
    if re.search(pattern, haystack):
        return cleaned
    return ""


def _messy(title: str) -> bool:
    return bool(
        re.search(
            r"(?i)all rights reserved|university|e-mail|et al\.|©|academic editor|contents lists|elsevier",
            title,
        )
        or re.match(r"(?i)^[A-Z]\.[A-Z]\.;", title)
        or re.match(r"^\d", title)
    )


def choose_title(text: str, filename: str) -> str:
    content = _title_from_text(text)
    from_file = clean_filename(filename)
    confirmed = _filename_in_text(text, filename)
    if _usable_title(content) and not _messy(content):
        return content
    if confirmed:
        return confirmed
    if _usable_title(from_file):
        return from_file
    return content or from_file or "未命名文献"


def extract_keywords(text: str) -> list[str]:
    match = re.search(r"(?is)(?:key\s*words?|关键词)\s*[:：]?\s*(.+)", text)
    if not match:
        return []
    tail = match.group(1)
    tail = re.split(
        r"(?i)\b(a b s t r a c t|abstract|introduction|highlights|graphical|copyright|received|1\.\s)\b",
        tail,
        maxsplit=1,
    )[0]
    found: list[str] = []
    for raw in tail.splitlines():
        line = raw.strip(" .;；|")
        if not line:
            if found:
                break
            continue
        if len(line) > 80 or _DOI.search(line):
            break
        parts = re.split(r"\s*[;,，；、]\s*|\s+[–—-]\s+", line) if re.search(r"[;,，；、–—]| - ", line) else [line]
        for part in parts:
            part = re.sub(r"[\x00-\x1f]", "", part).strip(" .()")
            if not 2 <= len(part) <= 48:
                continue
            if re.fullmatch(r"\d+", part):
                continue
            if re.search(r"(?i)a\s*b\s*s\s*t\s*r\s*a\s*c\s*t|open access|animals\s+20\d{2}|copyright", part):
                continue
            found.append(part)
        if len(found) >= 8:
            break
    unique: list[str] = []
    seen: set[str] = set()
    for item in found:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique[:8]


def _blob(*parts: str) -> str:
    return " " + " ".join(parts).lower() + " "


def _hit(blob: str, words: tuple[str, ...]) -> bool:
    return any(word in blob for word in words)


def classify(text: str, title: str, filename: str, keywords: list[str]) -> tuple[str, str, str]:
    del text
    focused = _blob(title, filename, " ".join(keywords))
    category = "综合"
    for label, words in _SPECIES:
        if _hit(focused, words):
            category = label
            break
    heading = _blob(title, filename)
    keyword_blob = _blob(" ".join(keywords))
    direction = "综合"
    for label, words in _DIRECTIONS:
        if _hit(heading, words) or _hit(keyword_blob, words):
            direction = label
            break
    kind = "综述" if any(word in heading for word in _REVIEW) or re.search(r"(?i)\breview\b", heading) else "论文"
    return category, kind, direction


def guess_publication_year(text: str, now_year: int | None = None) -> str:
    limit = (now_year or datetime.now().year) + 1
    preferred: list[int] = []
    others: list[int] = []
    for line in _lines(text):
        years = [int(item) for item in _YEAR.findall(line) if 1990 <= int(item) <= limit]
        if not years:
            continue
        if _PUBLISHED_LINE.search(line):
            preferred.extend(years)
        else:
            others.extend(years)
    chosen = preferred or others
    if not chosen:
        return ""
    return str(max(chosen))


def profile_from_text(text: str, filename: str = "") -> PaperProfile:
    keywords = extract_keywords(text)
    title = choose_title(text, filename)
    category, kind, direction = classify(text, title, filename, keywords)
    return PaperProfile(
        title=title,
        year=guess_publication_year(text),
        category=category,
        kind=kind,
        direction=direction,
        keywords=keywords,
        doi=extract_doi(text),
    )


def profile_from_pages(pages: list[tuple[int, str]], filename: str = "") -> PaperProfile:
    front = "\n".join(text for _, text in pages[:3])
    return profile_from_text(front, filename)
