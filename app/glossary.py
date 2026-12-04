"""提问按原句检索。

这里不再内置某一学科的中英词表。跨语言相近交给嵌入模型。
"""

from __future__ import annotations

_PAIRS: list[tuple[str, str]] = []


def expand_query(query: str) -> tuple[str, list[str]]:
    cleaned = query.strip()
    if not cleaned or not _PAIRS:
        return cleaned, []
    occupied = [False] * len(cleaned)
    terms: list[str] = []
    pairs = sorted(_PAIRS, key=lambda item: len(item[0]), reverse=True)
    for phrase, english in pairs:
        start = 0
        while True:
            index = cleaned.find(phrase, start)
            if index < 0:
                break
            end = index + len(phrase)
            if any(occupied[index:end]):
                start = index + 1
                continue
            for cursor in range(index, end):
                occupied[cursor] = True
            if english.lower() not in cleaned.lower() and english not in terms:
                terms.append(english)
            start = end
    if not terms:
        return cleaned, []
    return f"{cleaned} {' '.join(terms)}", terms
