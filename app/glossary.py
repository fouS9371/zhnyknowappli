"""把中文提问里的领域说法对应到这批英文论文常用词。

这是在换上多语言嵌入模型之前的检索桥。只补充文献里会出现的英文词，不改写原文。
"""

from __future__ import annotations

# 较长的说法放前面，避免「猪」先吃掉「猪只」。
_PAIRS: list[tuple[str, str]] = [
    ("精准畜牧", "precision livestock"),
    ("温室气体", "greenhouse gas"),
    ("机器学习", "machine learning"),
    ("可穿戴", "wearable"),
    ("活动量", "activity"),
    ("呼吸道", "respiratory"),
    ("物联网", "iot sensor"),
    ("传感器", "sensor"),
    ("猪只", "swine"),
    ("生猪", "swine"),
    ("奶牛", "dairy cow"),
    ("项圈", "collar"),
    ("摄像头", "camera"),
    ("异常", "anomaly"),
    ("监测", "monitoring"),
    ("行为", "behavior"),
    ("活动", "activity"),
    ("健康", "health"),
    ("疫病", "disease"),
    ("疾病", "disease"),
    ("福利", "welfare"),
    ("视觉", "vision"),
    ("跟踪", "tracking"),
    ("发热", "fever"),
    ("发烧", "fever"),
    ("咳嗽", "cough"),
    ("声音", "sound"),
    ("叫声", "vocalization"),
    ("综述", "review"),
    ("诊断", "diagnosis"),
    ("养殖", "farm"),
    ("牧场", "farm"),
    ("特征", "feature"),
    ("猪", "pig"),
    ("牛", "cattle"),
]


def expand_query(query: str) -> tuple[str, list[str]]:
    cleaned = query.strip()
    if not cleaned:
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
