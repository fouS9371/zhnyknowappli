"""把已发布文献写成 EndNote 可以导入的 XML。

这是给别人带去 EndNote 的交换件，不是本应用的库文件。只写已经保存的题名、作者、年份和标签。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from app import PRODUCT

_AND = re.compile(r"\s+and\s+", re.IGNORECASE)


def split_authors(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if ";" in text:
        parts = text.split(";")
    elif "；" in text:
        parts = text.split("；")
    elif _AND.search(text):
        parts = _AND.split(text)
    else:
        parts = [text]
    return [part.strip() for part in parts if part.strip()]


def split_tags(raw: str) -> list[str]:
    parts = re.split(r"[,，;；、]", raw or "")
    return [part.strip() for part in parts if part.strip()]


def render_endnote_xml(documents: list[dict], snapshot_id: int | None) -> str:
    root = ET.Element("xml")
    records = ET.SubElement(root, "records")
    version = str(snapshot_id) if snapshot_id is not None else "未发布"
    for document in documents:
        record = ET.SubElement(records, "record")
        database = ET.SubElement(record, "database", {"name": "zhnyknowappli.enl", "path": "zhnyknowappli.enl"})
        database.text = "zhnyknowappli.enl"
        source = ET.SubElement(record, "source-app", {"name": "zhnyknowappli", "version": "0.7.0"})
        source.text = "zhnyknowappli"
        number = ET.SubElement(record, "rec-number")
        number.text = str(document["id"])
        keys = ET.SubElement(record, "foreign-keys")
        ET.SubElement(keys, "key", {"app": "EN", "db-id": "zhnyknowappli"}).text = str(document["id"])
        ET.SubElement(record, "ref-type", {"name": "Journal Article"}).text = "17"
        authors = split_authors(document.get("authors") or "")
        if authors:
            contributors = ET.SubElement(record, "contributors")
            author_list = ET.SubElement(contributors, "authors")
            for name in authors:
                ET.SubElement(author_list, "author").text = name
        titles = ET.SubElement(record, "titles")
        ET.SubElement(titles, "title").text = document.get("title") or "未命名文献"
        year = (document.get("year") or "").strip()
        if year:
            ET.SubElement(ET.SubElement(record, "dates"), "year").text = year
        tags = split_tags(", ".join(part for part in (document.get("keywords"), document.get("tags")) if part))
        if tags:
            keywords = ET.SubElement(record, "keywords")
            for tag in tags:
                ET.SubElement(keywords, "keyword").text = tag
        doi = (document.get("doi") or "").strip()
        if doi:
            ET.SubElement(record, "electronic-resource-num").text = doi
        held = "题名、作者、年份、标签和 DOI" if doi else "题名、作者、年份和标签"
        missing = "没有期刊名和卷期" if doi else "没有期刊名、卷期和 DOI"
        note = f"来自{PRODUCT}已发布版本 #{version}。此条目只含{held}，{missing}。"
        original = (document.get("original_name") or "").strip()
        if original:
            note += f" 原文文件名：{original}。"
        ET.SubElement(ET.SubElement(record, "notes"), "note").text = note
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)
