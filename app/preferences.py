"""本机保存的生成模型配置。密钥只写入数据库，读出来时不返回原文。"""

from __future__ import annotations

import os
import re

from app.config import Settings
from app.db import connect, transaction
from app.embeddings import ALLOWED, MODEL
from app.errors import forbidden, invalid

_BASE = re.compile(r"https?://\S+")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _require_admin(actor: dict) -> None:
    if actor.get("role") != "admin":
        raise forbidden()


def _stored(settings: Settings) -> dict[str, str]:
    conn = connect(settings)
    try:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    finally:
        conn.close()
    return {row["key"]: row["value"] for row in rows}


def _hint(stored_key: str, env_key: str) -> str:
    if stored_key:
        tail = stored_key[-4:] if len(stored_key) >= 4 else ""
        return f"已保存在本机{f'，末四位 {tail}' if tail else ''}"
    if env_key:
        return "来自环境变量，页面上看不到"
    return ""


def llm_target(settings: Settings) -> tuple[str, str, str] | None:
    """返回接口、模型名和密钥。缺任何一项就不用模型。"""
    stored = _stored(settings)
    base = (stored.get("llm_base_url") or os.environ.get("LLM_BASE_URL", "")).strip().rstrip("/")
    model = (stored.get("llm_model") or os.environ.get("LLM_MODEL", "")).strip()
    key = (stored.get("llm_api_key") or os.environ.get("LLM_API_KEY", "")).strip()
    if not base or not model or not key:
        return None
    return base, model, key


def read_preferences(settings: Settings, actor: dict) -> dict:
    _require_admin(actor)
    stored = _stored(settings)
    env_key = os.environ.get("LLM_API_KEY", "").strip()
    stored_key = stored.get("llm_api_key", "")
    target = llm_target(settings)
    return {
        "llm_base_url": stored.get("llm_base_url") or os.environ.get("LLM_BASE_URL", "").strip(),
        "llm_model": stored.get("llm_model") or os.environ.get("LLM_MODEL", "").strip(),
        "llm_api_key_set": bool(stored_key or env_key),
        "llm_api_key_hint": _hint(stored_key, env_key),
        "contact_email": stored.get("contact_email", ""),
        "llm_enabled": target is not None,
    }


def contact_email(settings: Settings) -> str:
    return _stored(settings).get("contact_email", "").strip()


def save_preferences(settings: Settings, actor: dict, fields: dict) -> dict:
    _require_admin(actor)
    updates: dict[str, str] = {}
    if "llm_base_url" in fields:
        base = str(fields.get("llm_base_url") or "").strip()
        if base and not _BASE.fullmatch(base):
            raise invalid("接口地址需要以 http:// 或 https:// 开头")
        updates["llm_base_url"] = base[:300]
    if "llm_model" in fields:
        model = str(fields.get("llm_model") or "").strip()
        if len(model) > 80:
            raise invalid("模型名称过长")
        updates["llm_model"] = model
    if "contact_email" in fields:
        email = str(fields.get("contact_email") or "").strip()
        if email and not _EMAIL.fullmatch(email):
            raise invalid("联系邮箱格式不正确")
        updates["contact_email"] = email[:120]
    if "llm_api_key" in fields and fields["llm_api_key"] is not None:
        key = str(fields["llm_api_key"]).strip()
        if any(character in key for character in "\r\n"):
            raise invalid("密钥里不能换行")
        if len(key) > 300:
            raise invalid("密钥过长")
        updates["llm_api_key"] = key
    if not updates:
        raise invalid("没有可保存的设置")
    with transaction(settings) as conn:
        for key, value in updates.items():
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
    return read_preferences(settings, actor)


def embedding_choice(settings: Settings) -> str:
    stored = _stored(settings).get("embedding_model", "").strip()
    if stored in ALLOWED:
        return stored
    if settings.embedding_model in ALLOWED:
        return settings.embedding_model
    return MODEL


def save_embedding_model(settings: Settings, model: str) -> None:
    if model not in ALLOWED:
        raise invalid("这个嵌入模型还不能使用")
    with transaction(settings) as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES ('embedding_model', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (model,),
        )
