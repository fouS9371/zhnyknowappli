"""从正文读取 DOI，并在本机没有原文时只接收开放获取 PDF。"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import quote, urlsplit

import httpx

from app.errors import invalid

_LABELED = re.compile(r"(?i)(?:doi\s*[:：]\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,9}/\S+)")
_BARE = re.compile(r"(?i)\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_DOI = re.compile(r"10\.\d{4,9}/\S+")


def normalize_doi(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    text = re.sub(r"(?i)^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"(?i)^doi\s*[:：]\s*", "", text)
    match = _BARE.search(text) or _DOI.search(text)
    if not match:
        return ""
    token = match.group(1).rstrip(".,;:)]}>\"'")
    while token.endswith(")") and token.count("(") < token.count(")"):
        token = token[:-1]
    if not re.fullmatch(r"10\.\d{4,9}/\S+", token):
        return ""
    if any(character.isspace() for character in token):
        return ""
    return token


def extract_doi(text: str) -> str:
    """只从正文里的 DOI 写法读取，不看文件名。"""
    labeled = _LABELED.search(text or "")
    if labeled:
        found = normalize_doi(labeled.group(1))
        if found:
            return found
    bare = _BARE.search(text or "")
    return normalize_doi(bare.group(1)) if bare else ""


def assert_public_https(url: str, resolve: Callable = socket.getaddrinfo) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").strip("[]")
    if parts.scheme != "https" or not host:
        raise invalid("只从公开的 HTTPS 地址获取原文")
    try:
        records = resolve(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise invalid("获取地址无法解析") from exc
    addresses = []
    for record in records:
        try:
            addresses.append(ipaddress.ip_address(record[4][0]))
        except ValueError as exc:
            raise invalid("获取地址无法解析") from exc
    if not addresses or any(
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        for ip in addresses
    ):
        raise invalid("不会从内网地址下载原文")


def _pdf_link(payload: dict) -> str:
    location = payload.get("best_oa_location") if isinstance(payload, dict) else None
    if not isinstance(location, dict):
        return ""
    url = location.get("url_for_pdf") or ""
    return url if isinstance(url, str) and url.startswith("https://") else ""


def _as_pdf(response: httpx.Response, max_bytes: int) -> bytes | None:
    data = response.content
    if len(data) > max_bytes:
        raise invalid("原文超过大小上限")
    if data.startswith(b"%PDF"):
        return data
    return None


def fetch_open_pdf(
    doi: str,
    *,
    email: str,
    max_bytes: int,
    client: httpx.Client | None = None,
    resolve: Callable = socket.getaddrinfo,
) -> bytes:
    """向开放获取来源要 PDF。网页、付费页和内网地址都不保存。"""
    cleaned = normalize_doi(doi)
    if not cleaned:
        raise invalid("DOI 需要是 10. 开头的标识")

    def guard(request: httpx.Request) -> None:
        assert_public_https(str(request.url), resolve)

    owns_client = client is None
    http = client or httpx.Client(timeout=30, follow_redirects=True, event_hooks={"request": [guard]})
    try:
        pdf_url = ""
        if email:
            try:
                looked = http.get(
                    f"https://api.unpaywall.org/v2/{quote(cleaned, safe='/')}?email={quote(email)}",
                    headers={"Accept": "application/json"},
                )
                if looked.status_code == 200:
                    pdf_url = _pdf_link(looked.json())
            except httpx.HTTPError as exc:
                raise invalid("没有连上开放获取查询") from exc
        if pdf_url:
            try:
                downloaded = http.get(pdf_url)
            except httpx.HTTPError as exc:
                raise invalid("开放获取文件没有下载完成") from exc
            found = _as_pdf(downloaded, max_bytes)
            if found:
                return found
        try:
            negotiated = http.get(
                f"https://doi.org/{quote(cleaned, safe='/')}",
                headers={"Accept": "application/pdf"},
            )
        except httpx.HTTPError as exc:
            raise invalid("没有连上 DOI 解析") from exc
        found = _as_pdf(negotiated, max_bytes)
        if found:
            return found
    finally:
        if owns_client:
            http.close()
    raise invalid(f"没有找到可直接下载的开放获取 PDF。可以打开 https://doi.org/{cleaned}")
