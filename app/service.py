from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.doi import fetch_open_pdf, normalize_doi
from app.preferences import contact_email, embedding_choice, save_embedding_model
from app.db import connect, transaction
from app.catalog import profile_from_pages
from app import embeddings
from app.endnote import render_endnote_xml
from app.errors import AppError, conflict, forbidden, invalid, not_found, unauthorized
from app.glossary import expand_query
from app.agent import plan_searches
from app import llm
from app.llm import configured, mine_findings, mine_prompt
from app.ingest import IngestError, extract_pages, prepare
from app.retrieval import compose_excerpt_answer, passage_window, search_chunks, usable_for_mining
from app.security import hash_password, hash_token, verify_password

log = logging.getLogger("zhny")

SESSION_DAYS = 14
ROLES = {"reader", "editor", "admin"}
READY_STATUSES = {"pending_publish", "published", "stale"}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _later(days: int) -> str:
    moment = datetime.now(timezone.utc) + timedelta(days=days)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def public_user(row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "disabled": bool(row["disabled"]),
        "created_at": row["created_at"],
    }


def _file_present(settings: Settings, sha256: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        return False
    return _original_path(settings, sha256).is_file()


def public_document(row, settings: Settings | None = None) -> dict:
    sha256 = row["sha256"]
    return {
        "id": row["id"],
        "title": row["title"],
        "authors": row["authors"],
        "year": row["year"],
        "tags": row["tags"],
        "category": row["category"] if "category" in row.keys() else "",
        "kind": row["kind"] if "kind" in row.keys() else "",
        "direction": row["direction"] if "direction" in row.keys() else "",
        "keywords": row["keywords"] if "keywords" in row.keys() else "",
        "origin": row["origin"] if "origin" in row.keys() else "",
        "doi": row["doi"] if "doi" in row.keys() else "",
        "understanding": _public_understanding(row),
        "understanding_checked": bool(row["understanding"]) if "understanding" in row.keys() else False,
        "file_present": _file_present(settings, sha256) if settings is not None else True,
        "status": row["status"],
        "quality": row["quality"],
        "error": row["error"],
        "char_count": row["char_count"],
        "byte_size": row["byte_size"],
        "original_name": row["original_name"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "collections": [],
    }


def _public_understanding(row) -> list[dict]:
    if "understanding" not in row.keys() or not row["understanding"]:
        return []
    try:
        data = json.loads(row["understanding"])
    except json.JSONDecodeError:
        return []
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    cleaned = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in {"question", "method", "data", "result", "claim"}:
            continue
        cleaned.append(
            {
                "kind": item["kind"],
                "text": str(item.get("text") or ""),
                "evidence": str(item.get("evidence") or ""),
                "page": int(item.get("page") or 1),
            }
        )
    return cleaned


def ensure_local_owner(settings: Settings) -> dict:
    """本机直接使用时的管理员。不展示账号和密码。"""
    conn = connect(settings)
    try:
        existing = conn.execute(
            "SELECT * FROM users WHERE role = 'admin' AND disabled = 0 ORDER BY id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if existing is not None:
        return public_user(existing)
    with transaction(settings) as conn:
        return _insert_user(conn, settings, "local", secrets.token_urlsafe(18), "admin")


def ensure_seed_admin(settings: Settings) -> None:
    if not settings.admin_username or not settings.admin_password:
        return
    conn = connect(settings)
    try:
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if count:
            return
        _insert_user(conn, settings, settings.admin_username, settings.admin_password, "admin")
    finally:
        conn.close()


def _insert_user(conn, settings: Settings, username: str, password: str, role: str) -> dict:
    username = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{2,32}", username):
        raise invalid("账号需要 2 到 32 位，可使用中文、字母、数字")
    if len(password) < 8:
        raise invalid("密码至少 8 位")
    if role not in ROLES:
        raise invalid("未知的角色")
    exists = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if exists:
        raise conflict("这个账号已经存在")
    cur = conn.execute(
        """
        INSERT INTO users (username, password_hash, role, disabled, created_at)
        VALUES (?, ?, ?, 0, ?)
        """,
        (username, hash_password(password, settings.bcrypt_rounds), role, now()),
    )
    row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return public_user(row)


def setup_status(settings: Settings) -> dict:
    conn = connect(settings)
    try:
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    finally:
        conn.close()
    return {"needs_setup": count == 0}


def setup_admin(settings: Settings, username: str, password: str) -> dict:
    with transaction(settings) as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if count:
            raise conflict("管理员已经创建过了")
        user = _insert_user(conn, settings, username, password, "admin")
    return user


def create_user(settings: Settings, actor: dict, username: str, password: str, role: str) -> dict:
    if actor["role"] != "admin":
        raise forbidden()
    with transaction(settings) as conn:
        return _insert_user(conn, settings, username, password, role)


def list_users(settings: Settings, actor: dict) -> list[dict]:
    if actor["role"] != "admin":
        raise forbidden()
    conn = connect(settings)
    try:
        rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    finally:
        conn.close()
    return [public_user(row) for row in rows]


def set_user_disabled(settings: Settings, actor: dict, user_id: int, disabled: bool) -> dict:
    if actor["role"] != "admin":
        raise forbidden()
    if actor["id"] == user_id and disabled:
        raise invalid("不能停用当前正在使用的管理员")
    with transaction(settings) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise not_found()
        conn.execute(
            "UPDATE users SET disabled = ? WHERE id = ?",
            (1 if disabled else 0, user_id),
        )
        if disabled:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return public_user(updated)


def login(settings: Settings, username: str, password: str) -> tuple[dict, str]:
    conn = connect(settings)
    try:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            raise unauthorized("账号或密码不正确")
        if row["disabled"]:
            raise unauthorized("账号已停用")
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (hash_token(token), row["id"], _later(SESSION_DAYS)),
        )
        return public_user(row), token
    finally:
        conn.close()


def logout(settings: Settings, token: str | None) -> None:
    if not token:
        return
    conn = connect(settings)
    try:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))
    finally:
        conn.close()


def user_from_token(settings: Settings, token: str | None) -> dict:
    if not token:
        raise unauthorized()
    conn = connect(settings)
    try:
        row = conn.execute(
            """
            SELECT users.* FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (hash_token(token), now()),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise unauthorized()
    if row["disabled"]:
        raise unauthorized("账号已停用")
    return public_user(row)


def _require_editor(actor: dict) -> None:
    if actor["role"] not in {"editor", "admin"}:
        raise forbidden()


def _basename(filename: str) -> str:
    name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[\x00-\x1f]", "", name)
    return name[:180] or "未命名.pdf"


def _original_path(settings: Settings, sha256: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise not_found()
    return settings.originals_dir / f"{sha256}.pdf"


def upload_pdf(settings: Settings, actor: dict, filename: str, data: bytes) -> dict:
    _require_editor(actor)
    if len(data) > settings.max_upload_bytes:
        raise invalid("文件超过大小上限")
    if not data.startswith(b"%PDF"):
        raise invalid("目前只接收 PDF")
    sha256 = hashlib.sha256(data).hexdigest()
    settings.originals_dir.mkdir(parents=True, exist_ok=True)
    destination = _original_path(settings, sha256)
    if not destination.exists():
        temporary = settings.originals_dir / f".{sha256}.part"
        try:
            temporary.write_bytes(data)
            temporary.replace(destination)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            log.exception("store original failed")
            raise AppError("task_failed", "原文没有保存成功", 500) from exc
    created = now()
    with transaction(settings) as conn:
        existing = conn.execute("SELECT * FROM documents WHERE sha256 = ?", (sha256,)).fetchone()
        if existing:
            return {"document": public_document(existing, settings), "duplicate": True}
        title = re.sub(r"\.[Pp][Dd][Ff]$", "", _basename(filename)).strip() or "未命名文献"
        cur = conn.execute(
            """
            INSERT INTO documents (
                sha256, title, authors, year, tags, status, quality, error,
                char_count, byte_size, original_name, created_by, created_at, updated_at
            ) VALUES (?, ?, '', '', '', 'uploaded', '', '', 0, ?, ?, ?, ?, ?)
            """,
            (sha256, title[:240], len(data), _basename(filename), actor["id"], created, created),
        )
        document_id = cur.lastrowid
        conn.execute(
            """
            INSERT INTO jobs (type, document_id, status, error, created_by, created_at, updated_at)
            VALUES ('parse', ?, 'pending', '', ?, ?, ?)
            """,
            (document_id, actor["id"], created, created),
        )
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        return {"document": public_document(row, settings), "duplicate": False}


def list_documents(settings: Settings, actor: dict) -> list[dict]:
    conn = connect(settings)
    try:
        if actor["role"] == "reader":
            rows = conn.execute(
                """
                SELECT DISTINCT documents.* FROM documents
                JOIN chunks ON chunks.document_id = documents.id
                JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
                JOIN version_pointer ON version_pointer.snapshot_id = snapshot_chunks.snapshot_id
                WHERE version_pointer.id = 1
                ORDER BY documents.updated_at DESC, documents.id DESC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM documents ORDER BY updated_at DESC, id DESC"
            ).fetchall()
    finally:
        conn.close()
    documents = [public_document(row, settings) for row in rows]
    return _attach_collections(settings, documents)


def _load_document(conn, document_id: int):
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None:
        raise not_found()
    return row


def _reader_may_read(conn, document_id: int) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM chunks
        JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
        WHERE chunks.document_id = ?
        LIMIT 1
        """,
        (document_id,),
    ).fetchone()
    return row is not None


def get_document(settings: Settings, actor: dict, document_id: int) -> dict:
    conn = connect(settings)
    try:
        row = _load_document(conn, document_id)
        if actor["role"] == "reader" and not _reader_may_read(conn, document_id):
            raise not_found()
        document = public_document(row, settings)
    finally:
        conn.close()
    return _attach_collections(settings, [document])[0]


def document_file(settings: Settings, actor: dict, document_id: int) -> tuple[Path, str]:
    conn = connect(settings)
    try:
        row = _load_document(conn, document_id)
        if actor["role"] == "reader" and not _reader_may_read(conn, document_id):
            raise not_found()
        sha256 = row["sha256"]
        label = "-".join(
            part
            for part in (row["category"], row["kind"], row["direction"], row["title"])
            if part and part != "综合"
        )
    finally:
        conn.close()
    path = _original_path(settings, sha256)
    if not path.is_file():
        raise not_found("原文暂时不可用")
    safe = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", label).strip()[:90] or "document"
    return path, f"{safe}.pdf"


def fetch_document_original(settings: Settings, actor: dict, document_id: int) -> dict:
    """本机没有原文时，按 DOI 保存开放获取 PDF，并重新解析。已有文件则不下载。"""
    _require_editor(actor)
    conn = connect(settings)
    try:
        row = _load_document(conn, document_id)
    finally:
        conn.close()
    if _file_present(settings, row["sha256"]):
        document = public_document(row, settings)
        document["fetched"] = False
        return document
    doi = normalize_doi(row["doi"] if "doi" in row.keys() else "")
    if not doi:
        raise invalid("这篇文献没有 DOI，无法获取原文")
    data = fetch_open_pdf(doi, email=contact_email(settings), max_bytes=settings.max_upload_bytes)
    sha256 = hashlib.sha256(data).hexdigest()
    settings.originals_dir.mkdir(parents=True, exist_ok=True)
    destination = _original_path(settings, sha256)
    if not destination.exists():
        temporary = settings.originals_dir / f".{sha256}.part"
        try:
            temporary.write_bytes(data)
            temporary.replace(destination)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            log.exception("store fetched original failed")
            raise AppError("task_failed", "原文没有保存成功", 500) from exc
    moment = now()
    with transaction(settings) as conn:
        other = conn.execute(
            "SELECT id FROM documents WHERE sha256 = ? AND id != ?",
            (sha256, row["id"]),
        ).fetchone()
        if other:
            raise conflict("这份原文已经在库里的另一篇文献上")
        conn.execute(
            """
            UPDATE documents
            SET sha256 = ?, byte_size = ?, error = '', updated_at = ?
            WHERE id = ?
            """,
            (sha256, len(data), moment, row["id"]),
        )
        conn.execute(
            """
            INSERT INTO jobs (type, document_id, status, error, created_by, created_at, updated_at)
            VALUES ('parse', ?, 'pending', '', ?, ?, ?)
            """,
            (row["id"], actor["id"], moment, moment),
        )
        updated = conn.execute("SELECT * FROM documents WHERE id = ?", (row["id"],)).fetchone()
    document = public_document(updated, settings)
    document["fetched"] = True
    return document


def list_chunks(settings: Settings, actor: dict, document_id: int) -> list[dict]:
    conn = connect(settings)
    try:
        row = _load_document(conn, document_id)
        if actor["role"] == "reader" and not _reader_may_read(conn, document_id):
            raise not_found()
        if actor["role"] == "reader":
            chunks = conn.execute(
                """
                SELECT chunks.* FROM chunks
                JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
                JOIN version_pointer ON version_pointer.snapshot_id = snapshot_chunks.snapshot_id
                WHERE chunks.document_id = ? AND version_pointer.id = 1
                ORDER BY chunks.ordinal
                """,
                (document_id,),
            ).fetchall()
            if not chunks:
                chunks = conn.execute(
                    """
                    SELECT chunks.* FROM chunks
                    WHERE chunks.document_id = ? AND chunks.active = 1
                    ORDER BY chunks.ordinal
                    """,
                    (document_id,),
                ).fetchall()
        else:
            chunks = conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? AND active = 1 ORDER BY ordinal",
                (row["id"],),
            ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": chunk["id"],
            "ordinal": chunk["ordinal"],
            "page_start": chunk["page_start"],
            "page_end": chunk["page_end"],
            "section": chunk["section"],
            "text": chunk["text"],
            "is_reference": bool(chunk["is_reference"]),
        }
        for chunk in chunks
    ]


_ORIGINS = {"": "", "未标注": "", "internal": "internal", "external": "external", "内部": "internal", "外部": "external"}


def update_document(settings: Settings, actor: dict, document_id: int, fields: dict) -> dict:
    _require_editor(actor)
    allowed = {"title", "authors", "year", "tags", "origin", "doi"}
    incoming = {key: fields[key] for key in allowed if key in fields}
    if not incoming:
        raise invalid("没有可保存的内容")
    for key, value in incoming.items():
        if not isinstance(value, str):
            raise invalid("文献信息需要是文字")
        incoming[key] = value.strip()[:500]
    if "title" in incoming and not incoming["title"]:
        raise invalid("题名不能为空")
    if "origin" in incoming:
        if incoming["origin"] not in _ORIGINS:
            raise invalid("来源只能是内部、外部，或留空")
        incoming["origin"] = _ORIGINS[incoming["origin"]]
    if "doi" in incoming:
        cleaned = normalize_doi(incoming["doi"])
        if incoming["doi"] and not cleaned:
            raise invalid("DOI 需要是 10. 开头的标识")
        incoming["doi"] = cleaned
    with transaction(settings) as conn:
        row = _load_document(conn, document_id)
        assignments = []
        values: list = []
        for key, value in incoming.items():
            assignments.append(f"{key} = ?")
            values.append(value)
        if "title" in incoming:
            assignments.append("title_locked = 1")
        if "doi" in incoming:
            assignments.append("doi_locked = 1")
        assignments.append("updated_at = ?")
        values.append(now())
        values.append(row["id"])
        conn.execute(
            f"UPDATE documents SET {', '.join(assignments)} WHERE id = ?",
            values,
        )
        updated = conn.execute("SELECT * FROM documents WHERE id = ?", (row["id"],)).fetchone()
        return public_document(updated, settings)


def withdraw_document(settings: Settings, actor: dict, document_id: int) -> dict:
    _require_editor(actor)
    with transaction(settings) as conn:
        row = _load_document(conn, document_id)
        conn.execute(
            "UPDATE documents SET status = 'withdrawn', updated_at = ? WHERE id = ?",
            (now(), row["id"]),
        )
        updated = conn.execute("SELECT * FROM documents WHERE id = ?", (row["id"],)).fetchone()
        return public_document(updated, settings)


def retry_document(settings: Settings, actor: dict, document_id: int) -> dict:
    _require_editor(actor)
    with transaction(settings) as conn:
        row = _load_document(conn, document_id)
        if row["status"] != "failed":
            raise invalid("只有失败的文献可以重新解析")
        moment = now()
        conn.execute(
            """
            UPDATE documents
            SET status = 'uploaded', error = '', updated_at = ?
            WHERE id = ?
            """,
            (moment, row["id"]),
        )
        conn.execute(
            """
            INSERT INTO jobs (type, document_id, status, error, created_by, created_at, updated_at)
            VALUES ('parse', ?, 'pending', '', ?, ?, ?)
            """,
            (row["id"], actor["id"], moment, moment),
        )
        updated = conn.execute("SELECT * FROM documents WHERE id = ?", (row["id"],)).fetchone()
        return public_document(updated, settings)


def list_jobs(settings: Settings, actor: dict) -> list[dict]:
    _require_editor(actor)
    conn = connect(settings)
    try:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT 100"
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": row["id"],
            "type": row["type"],
            "document_id": row["document_id"],
            "status": row["status"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]


def current_version(settings: Settings) -> dict:
    conn = connect(settings)
    try:
        pointer = conn.execute("SELECT snapshot_id FROM version_pointer WHERE id = 1").fetchone()
        snapshot_id = pointer["snapshot_id"] if pointer else None
        if snapshot_id is None:
            return {"snapshot_id": None, "published_at": None, "note": "", "embedding_model": embedding_choice(settings)}
        snap = conn.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    finally:
        conn.close()
    return {
        "snapshot_id": snap["id"],
        "published_at": snap["created_at"],
        "note": snap["note"],
        "document_count": snap["document_count"],
        "chunk_count": snap["chunk_count"],
        "embedding_model": embedding_choice(settings),
    }


def refresh_catalog(settings: Settings) -> int:
    """用正文里的题名和关键词整理条目。手改过的题名保持不变，不发布新版本。"""
    conn = connect(settings)
    try:
        rows = conn.execute("SELECT * FROM documents").fetchall()
    finally:
        conn.close()
    updates: list[tuple] = []
    limit = datetime.now().year + 1
    for row in rows:
        path = _original_path(settings, row["sha256"])
        if not path.is_file():
            continue
        try:
            profile = profile_from_pages(extract_pages(path), row["original_name"])
        except IngestError:
            continue
        stored_year = (row["year"] or "").strip()
        if stored_year.isdigit() and 1990 <= int(stored_year) <= limit:
            year = stored_year
        else:
            year = profile.year or stored_year
        title = row["title"] if row["title_locked"] else profile.title
        keywords = profile.keyword_text
        doi = row["doi"] if row["doi_locked"] else (profile.doi or row["doi"])
        category = profile.category or (row["category"] or "")
        direction = profile.direction or (row["direction"] or "")
        if (
            title == row["title"]
            and year == row["year"]
            and row["category"] == category
            and row["kind"] == profile.kind
            and row["direction"] == direction
            and row["keywords"] == keywords
            and row["doi"] == doi
        ):
            continue
        updates.append((title, year, category, profile.kind, direction, keywords, doi, now(), row["id"]))
    if not updates:
        return 0
    with transaction(settings) as conn:
        conn.executemany(
            """
            UPDATE documents
            SET title = ?, year = ?, category = ?, kind = ?, direction = ?, keywords = ?, doi = ?, updated_at = ?
            WHERE id = ?
            """,
            updates,
        )
    return len(updates)


def export_endnote(settings: Settings, actor: dict) -> str:
    del actor
    version = current_version(settings)
    snapshot_id = version["snapshot_id"]
    conn = connect(settings)
    try:
        if snapshot_id is None:
            rows = []
        else:
            rows = conn.execute(
                """
                SELECT DISTINCT documents.* FROM documents
                JOIN chunks ON chunks.document_id = documents.id
                JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
                WHERE snapshot_chunks.snapshot_id = ?
                ORDER BY documents.id
                """,
                (snapshot_id,),
            ).fetchall()
    finally:
        conn.close()
    return render_endnote_xml([public_document(row) for row in rows], snapshot_id)


def list_snapshots(settings: Settings, actor: dict) -> list[dict]:
    if actor["role"] != "admin":
        raise forbidden()
    conn = connect(settings)
    try:
        pointer = conn.execute("SELECT snapshot_id FROM version_pointer WHERE id = 1").fetchone()
        current = pointer["snapshot_id"] if pointer else None
        rows = conn.execute("SELECT * FROM snapshots ORDER BY id DESC").fetchall()
    finally:
        conn.close()
    return [
        {
            "id": row["id"],
            "parent_id": row["parent_id"],
            "note": row["note"],
            "document_count": row["document_count"],
            "chunk_count": row["chunk_count"],
            "created_at": row["created_at"],
            "current": row["id"] == current,
        }
        for row in rows
    ]


def _pointer(conn) -> int | None:
    row = conn.execute("SELECT snapshot_id FROM version_pointer WHERE id = 1").fetchone()
    if row is None:
        conn.execute("INSERT INTO version_pointer (id, snapshot_id) VALUES (1, NULL)")
        return None
    return row["snapshot_id"]


def publish(settings: Settings, actor: dict, base_snapshot_id: int | None, note: str) -> dict:
    if actor["role"] != "admin":
        raise forbidden()
    note = (note or "").strip()[:300]
    with transaction(settings) as conn:
        current = _pointer(conn)
        if current != base_snapshot_id:
            raise conflict("已经有一个更新的文献版本，请基于最新版本再发布")
        rows = conn.execute(
            f"""
            SELECT chunks.id, chunks.document_id FROM chunks
            JOIN documents ON documents.id = chunks.document_id
            WHERE chunks.active = 1
              AND documents.status IN ({",".join("?" for _ in READY_STATUSES)})
            ORDER BY chunks.id
            """,
            tuple(READY_STATUSES),
        ).fetchall()
        document_ids = sorted({row["document_id"] for row in rows})
        moment = now()
        cur = conn.execute(
            """
            INSERT INTO snapshots (parent_id, note, chunk_count, document_count, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (current, note, len(rows), len(document_ids), actor["id"], moment),
        )
        snapshot_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO snapshot_chunks (snapshot_id, chunk_id) VALUES (?, ?)",
            [(snapshot_id, row["id"]) for row in rows],
        )
        if current is None:
            updated = conn.execute(
                "UPDATE version_pointer SET snapshot_id = ? WHERE id = 1 AND snapshot_id IS NULL",
                (snapshot_id,),
            )
        else:
            updated = conn.execute(
                "UPDATE version_pointer SET snapshot_id = ? WHERE id = 1 AND snapshot_id = ?",
                (snapshot_id, current),
            )
        if updated.rowcount != 1:
            raise conflict("已经有一个更新的文献版本，请基于最新版本再发布")
        if document_ids:
            conn.execute(
                f"""
                UPDATE documents SET status = 'published', updated_at = ?
                WHERE id IN ({",".join("?" for _ in document_ids)})
                """,
                (moment, *document_ids),
            )
        return {
            "snapshot_id": snapshot_id,
            "document_count": len(document_ids),
            "chunk_count": len(rows),
            "published_at": moment,
            "note": note,
        }


def queue_reembed(settings: Settings, actor: dict, model: str) -> dict:
    if actor["role"] != "admin":
        raise forbidden()
    if model not in embeddings.ALLOWED:
        raise invalid("这个嵌入模型还不能使用")
    try:
        embeddings.embed_texts(["document"], model)
    except (ValueError, RuntimeError):
        raise AppError("model_unavailable", "嵌入模型还不可用", 503)
    save_embedding_model(settings, model)
    moment = now()
    with transaction(settings) as conn:
        running = conn.execute(
            "SELECT id FROM jobs WHERE type = 'reembed' AND status IN ('pending', 'running')"
        ).fetchone()
        if running is not None:
            raise conflict("嵌入重建已经在进行")
        cur = conn.execute(
            """
            INSERT INTO jobs (type, document_id, status, error, created_by, created_at, updated_at)
            VALUES ('reembed', NULL, 'pending', '', ?, ?, ?)
            """,
            (actor["id"], moment, moment),
        )
        return {"job_id": cur.lastrowid, "model": model, "status": "pending"}


def finish_reembed(settings: Settings, job: dict) -> None:
    model = embedding_choice(settings)
    conn = connect(settings)
    try:
        pointer = conn.execute("SELECT snapshot_id FROM version_pointer WHERE id = 1").fetchone()
        snapshot_id = pointer["snapshot_id"] if pointer else None
        rows = []
        if snapshot_id is not None:
            rows = [
                dict(row)
                for row in conn.execute(
                    f"""
                    SELECT chunks.id, chunks.document_id, chunks.ordinal, chunks.page_start,
                           chunks.page_end, chunks.section, chunks.text, chunks.is_reference,
                           chunks.text_hash, chunks.embed_model
                    FROM chunks
                    JOIN documents ON documents.id = chunks.document_id
                    WHERE chunks.active = 1
                      AND documents.status IN ({",".join("?" for _ in READY_STATUSES)})
                    ORDER BY chunks.id
                    """,
                    tuple(READY_STATUSES),
                ).fetchall()
            ]
    finally:
        conn.close()
    if snapshot_id is None:
        _fail_job(settings, job["id"], None, "还没有已发布的文献，请先发布")
        return
    if not rows:
        _fail_job(settings, job["id"], None, "当前没有可以重建的正文片段")
        return
    if all(row["embed_model"] == model for row in rows):
        with transaction(settings) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'success', error = ?, updated_at = ? WHERE id = ?",
                ("当前版本已经使用这个嵌入模型", now(), job["id"]),
            )
        return
    try:
        vectors = embeddings.embed_texts([row["text"] for row in rows], model)
    except (ValueError, RuntimeError):
        _fail_job(settings, job["id"], None, "嵌入模型还不可用，已发布的文献没有改动")
        return
    except Exception:
        log.exception("reembed job %s", job["id"])
        _fail_job(settings, job["id"], None, "嵌入重建没有完成，已发布的文献没有改动")
        return
    moment = now()
    note = f"换用 {model}"
    try:
        with transaction(settings) as conn:
            current = _pointer(conn)
            if current != snapshot_id:
                raise conflict("文献版本已经变了")
            fresh: list[int] = []
            for row, vector in zip(rows, vectors):
                cur = conn.execute(
                    """
                    INSERT INTO chunks (
                        document_id, ordinal, page_start, page_end, section, text,
                        is_reference, active, text_hash, embedding, embed_model, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        row["document_id"],
                        row["ordinal"],
                        row["page_start"],
                        row["page_end"],
                        row["section"],
                        row["text"],
                        row["is_reference"],
                        row["text_hash"],
                        vector,
                        model,
                        moment,
                    ),
                )
                fresh.append(int(cur.lastrowid))
                conn.execute("UPDATE chunks SET active = 0 WHERE id = ?", (row["id"],))
            document_ids = sorted({row["document_id"] for row in rows})
            cur = conn.execute(
                """
                INSERT INTO snapshots (parent_id, note, chunk_count, document_count, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (current, note, len(fresh), len(document_ids), job["created_by"], moment),
            )
            new_id = int(cur.lastrowid)
            conn.executemany(
                "INSERT INTO snapshot_chunks (snapshot_id, chunk_id) VALUES (?, ?)",
                [(new_id, chunk_id) for chunk_id in fresh],
            )
            updated = conn.execute(
                "UPDATE version_pointer SET snapshot_id = ? WHERE id = 1 AND snapshot_id = ?",
                (new_id, current),
            )
            if updated.rowcount != 1:
                raise conflict("文献版本已经变了")
            conn.execute(
                f"""
                UPDATE documents SET status = 'published', updated_at = ?
                WHERE id IN ({",".join("?" for _ in document_ids)})
                """,
                (moment, *document_ids),
            )
            conn.execute(
                "UPDATE jobs SET status = 'success', error = ?, updated_at = ? WHERE id = ?",
                (note, moment, job["id"]),
            )
    except Exception:
        log.exception("save reembed job %s", job["id"])
        _fail_job(settings, job["id"], None, "嵌入重建没有保存，已发布的文献没有改动")


def rollback(settings: Settings, actor: dict, snapshot_id: int, base_snapshot_id: int | None) -> dict:
    if actor["role"] != "admin":
        raise forbidden()
    with transaction(settings) as conn:
        current = _pointer(conn)
        if current != base_snapshot_id:
            raise conflict("当前文献版本已经变了，请刷新后再回滚")
        target = conn.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        if target is None:
            raise not_found()
        if current is None:
            updated = conn.execute(
                "UPDATE version_pointer SET snapshot_id = ? WHERE id = 1 AND snapshot_id IS NULL",
                (snapshot_id,),
            )
        else:
            updated = conn.execute(
                "UPDATE version_pointer SET snapshot_id = ? WHERE id = 1 AND snapshot_id = ?",
                (snapshot_id, current),
            )
        if updated.rowcount != 1:
            raise conflict("当前文献版本已经变了，请刷新后再回滚")
        return {"snapshot_id": target["id"], "published_at": target["created_at"], "note": target["note"]}


def _snapshot_chunks(conn, snapshot_id: int | None) -> list[dict]:
    if snapshot_id is None:
        return []
    rows = conn.execute(
        """
        SELECT chunks.id, chunks.document_id, chunks.page_start, chunks.page_end,
               chunks.section, chunks.text, chunks.is_reference, chunks.embedding,
               chunks.embed_model, documents.title, documents.authors, documents.year
        FROM snapshot_chunks
        JOIN chunks ON chunks.id = snapshot_chunks.chunk_id
        JOIN documents ON documents.id = chunks.document_id
        WHERE snapshot_chunks.snapshot_id = ?
        """,
        (snapshot_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def open_search_session(settings: Settings, actor: dict) -> dict:
    version = current_version(settings)
    session_id = secrets.token_urlsafe(18)
    conn = connect(settings)
    try:
        conn.execute(
            "INSERT INTO search_sessions (id, user_id, snapshot_id, created_at) VALUES (?, ?, ?, ?)",
            (session_id, actor["id"], version["snapshot_id"], now()),
        )
    finally:
        conn.close()
    return {
        "id": session_id,
        "snapshot_id": version["snapshot_id"],
        "published_at": version["published_at"],
    }


def _owned_session(conn, table: str, session_id: str, user_id: int):
    if table not in {"search_sessions", "qa_sessions"}:
        raise not_found()
    row = conn.execute(
        f"SELECT * FROM {table} WHERE id = ? AND user_id = ?",
        (session_id, user_id),
    ).fetchone()
    if row is None:
        raise not_found()
    return row


def query_search_session(
    settings: Settings,
    actor: dict,
    session_id: str,
    query: str,
    include_references: bool,
    limit: int,
) -> dict:
    conn = connect(settings)
    try:
        session = _owned_session(conn, "search_sessions", session_id, actor["id"])
        chunks = _snapshot_chunks(conn, session["snapshot_id"])
    finally:
        conn.close()
    expanded, terms = expand_query(query)
    hits = search_chunks(
        chunks,
        expanded,
        include_references=include_references,
        limit=limit,
        model=embedding_choice(settings),
    )
    return {
        "snapshot_id": session["snapshot_id"],
        "expanded_terms": terms,
        "results": [{key: value for key, value in hit.items() if key != "keyword"} for hit in hits],
    }


def open_qa_session(settings: Settings, actor: dict) -> dict:
    version = current_version(settings)
    session_id = secrets.token_urlsafe(18)
    conn = connect(settings)
    try:
        conn.execute(
            "INSERT INTO qa_sessions (id, user_id, snapshot_id, created_at) VALUES (?, ?, ?, ?)",
            (session_id, actor["id"], version["snapshot_id"], now()),
        )
    finally:
        conn.close()
    return {
        "id": session_id,
        "snapshot_id": version["snapshot_id"],
        "published_at": version["published_at"],
        "mode": "agent" if configured(settings) else "excerpt",
    }


def _answer_from_hits(
    settings: Settings,
    question: str,
    hits: list[dict],
    chunks: list[dict],
    terms: list[str] | None = None,
) -> dict:
    excerpt = compose_excerpt_answer(question, hits)
    excerpt.setdefault("findings", [])
    if not configured(settings):
        return excerpt
    useful = [hit for hit in hits if hit["keyword"] or hit["score"] >= 0.22]
    if not useful:
        return excerpt
    probes = [term for term in (terms or []) if term]
    probes.extend(re.findall(r"[A-Za-z][A-Za-z0-9]{3,}", question))
    text_of = {chunk["id"]: chunk["text"] for chunk in chunks}
    passages = []
    grounded_hits = []
    for hit in useful:
        if len(passages) >= 4:
            break
        text = re.sub(r"\s+", " ", text_of.get(hit["chunk_id"], hit.get("excerpt") or ""))
        if not usable_for_mining(text, bool(hit.get("is_reference"))):
            continue
        passages.append(
            {
                "chunk_id": hit["chunk_id"],
                "title": hit["title"],
                "page_start": hit["page_start"],
                "text": passage_window(text, probes),
            }
        )
        enriched = dict(hit)
        enriched["text"] = text
        grounded_hits.append(enriched)
    if not grounded_hits:
        return excerpt
    try:
        raw = llm.complete(settings, mine_prompt(question, passages))
        mined = mine_findings(raw, grounded_hits)
    except Exception:
        log.warning("knowledge mining fell back to excerpts")
        excerpt["answer"] = "模型没有完成挖掘，下面仍是原文摘录。\n" + excerpt["answer"]
        return excerpt
    return mined


def ask_question(settings: Settings, actor: dict, session_id: str, question: str) -> dict:
    question = (question or "").strip()
    if not question or not re.search(r"[\w\u4e00-\u9fff]", question):
        raise invalid("请写下要查的内容")
    if len(question) > 2000:
        raise invalid("问题最多 2000 字")
    conn = connect(settings)
    try:
        session = _owned_session(conn, "qa_sessions", session_id, actor["id"])
        snapshot_id = session["snapshot_id"]
        chunks = _snapshot_chunks(conn, snapshot_id)
    finally:
        conn.close()
    if snapshot_id is None:
        payload = {
            "answer": "还没有已发布的文献，所以无法回答。",
            "insufficient": True,
            "mode": "excerpt",
            "citations": [],
        }
    else:
        if configured(settings):
            traces, hits, terms = plan_searches(settings, question, chunks)
            payload = _answer_from_hits(settings, question, hits, chunks, terms)
            payload["searches"] = traces
            if payload.get("mode") == "mined":
                payload["mode"] = "agent"
        else:
            expanded, terms = expand_query(question)
            hits = search_chunks(chunks, expanded, limit=8, model=embedding_choice(settings))
            payload = _answer_from_hits(settings, question, hits, chunks, terms)
        payload["expanded_terms"] = terms
        if terms and "已将中文问题对应为文献用语" not in payload["answer"]:
            payload["answer"] = "已将中文问题对应为文献用语：" + "、".join(terms) + "。\n" + payload["answer"]
    citations = payload["citations"]
    known_ids = {chunk["id"] for chunk in chunks}
    citations = [item for item in citations if item["chunk_id"] in known_ids]
    if not citations and not payload["insufficient"]:
        payload["insufficient"] = True
        payload["answer"] = "库内已发布文献里没有足够依据回答这个问题。"
    payload["citations"] = citations
    payload["snapshot_id"] = snapshot_id
    payload.setdefault("expanded_terms", [])
    payload.setdefault("findings", [])
    payload.setdefault("searches", [])
    if payload.get("mode") in {"mined", "agent"} and payload["findings"]:
        allowed = {item["chunk_id"] for item in citations}
        kept = []
        for finding in payload["findings"]:
            ids = [chunk_id for chunk_id in finding["chunk_ids"] if chunk_id in allowed]
            if not ids:
                continue
            finding["chunk_ids"] = ids
            finding["sources"] = [source for source in finding["sources"] if source["chunk_id"] in allowed]
            kept.append(finding)
        payload["findings"] = kept
        if not kept:
            payload["insufficient"] = True
            payload["answer"] = "检索到的片段里还挖不出可核对的知识点。"
    with transaction(settings) as conn:
        owned = _owned_session(conn, "qa_sessions", session_id, actor["id"])
        if owned["snapshot_id"] != snapshot_id:
            raise conflict("这次问答使用的文献版本已经变了")
        conn.execute(
            """
            INSERT INTO qa_messages (session_id, question, answer, insufficient, citations_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                question,
                payload["answer"],
                1 if payload["insufficient"] else 0,
                json.dumps(citations, ensure_ascii=False),
                now(),
            ),
        )
    return payload


def extract_understanding(settings: Settings, actor: dict, document_id: int) -> dict:
    """抽出可核对内容并记在文献上。失败时保留上一次的结果，不改片段。"""
    from app.understand import accept_understanding, select_passages, understand_prompt

    _require_editor(actor)
    if not configured(settings):
        raise AppError("model_unavailable", "还没有配齐生成模型，不能补写文献内容", 503)
    conn = connect(settings)
    try:
        row = _load_document(conn, document_id)
        chunks = conn.execute(
            "SELECT * FROM chunks WHERE document_id = ? AND active = 1 ORDER BY ordinal",
            (row["id"],),
        ).fetchall()
    finally:
        conn.close()
    passages = select_passages([dict(chunk) for chunk in chunks])
    if not passages:
        raise invalid("这篇文献还没有可核对的正文")
    try:
        raw = llm.complete(settings, understand_prompt(passages))
        items = accept_understanding(raw, passages)
    except Exception:
        log.warning("understanding failed for document %s", document_id)
        raise AppError("task_failed", "模型没有完成内容整理", 502)
    moment = now()
    with transaction(settings) as conn:
        current = conn.execute("SELECT id FROM documents WHERE id = ?", (document_id,)).fetchone()
        if current is None:
            raise not_found()
        conn.execute(
            "UPDATE documents SET understanding = ?, updated_at = ? WHERE id = ?",
            (json.dumps({"items": items}, ensure_ascii=False), moment, document_id),
        )
    return get_document(settings, actor, document_id)


def finish_parse(settings: Settings, job: dict) -> None:
    conn = connect(settings)
    try:
        document = conn.execute("SELECT * FROM documents WHERE id = ?", (job["document_id"],)).fetchone()
    finally:
        conn.close()
    if document is None:
        _fail_job(settings, job["id"], None, "文献不存在")
        return
    model = embedding_choice(settings)
    path = _original_path(settings, document["sha256"])
    if not path.is_file():
        _fail_job(settings, job["id"], document["id"], "原文暂时不可用")
        return
    try:
        drafts, title, year, char_count = prepare(path)
        profile = profile_from_pages(extract_pages(path), document["original_name"])
        vectors = embeddings.embed_texts([draft.text for draft in drafts], model)
    except IngestError as exc:
        _fail_job(settings, job["id"], document["id"], exc.message)
        return
    except (ValueError, RuntimeError):
        log.exception("embedding model unavailable: %s", model)
        _fail_job(settings, job["id"], document["id"], "当前配置的嵌入模型还不可用，这篇文献没有进入待发布")
        return
    except Exception:
        log.exception("parse document %s", document["id"])
        _fail_job(settings, job["id"], document["id"], "解析时出现内部错误")
        return
    moment = now()
    try:
        with transaction(settings) as conn:
            current = conn.execute(
                "SELECT status, title_locked, year, doi, doi_locked FROM documents WHERE id = ?",
                (document["id"],),
            ).fetchone()
            if current is None:
                raise not_found()
            conn.execute("UPDATE chunks SET active = 0 WHERE document_id = ?", (document["id"],))
            for draft, vector in zip(drafts, vectors):
                conn.execute(
                    """
                    INSERT INTO chunks (
                        document_id, ordinal, page_start, page_end, section, text,
                        is_reference, active, text_hash, embedding, embed_model, created_at
                    ) VALUES (?, ?, ?, ?, '', ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        document["id"],
                        draft.ordinal,
                        draft.page_start,
                        draft.page_end,
                        draft.text,
                        1 if draft.is_reference else 0,
                        draft.text_hash,
                        vector,
                        model,
                        moment,
                    ),
                )
            next_status = "stale" if current["status"] == "published" else "pending_publish"
            next_title = document["title"] if current["title_locked"] else profile.title or title
            next_year = current["year"] or profile.year or year
            next_doi = current["doi"] if current["doi_locked"] else (profile.doi or current["doi"])
            conn.execute(
                """
                UPDATE documents
                SET status = ?, title = ?, year = ?, category = ?, kind = ?, direction = ?, keywords = ?,
                    doi = ?, understanding = '', quality = 'ok', error = '', char_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_status,
                    next_title,
                    next_year,
                    profile.category,
                    profile.kind,
                    profile.direction,
                    profile.keyword_text,
                    next_doi,
                    char_count,
                    moment,
                    document["id"],
                ),
            )
            conn.execute(
                "UPDATE jobs SET status = 'success', error = '', updated_at = ? WHERE id = ?",
                (moment, job["id"]),
            )
    except Exception:
        log.exception("save parse document %s", document["id"])
        _fail_job(settings, job["id"], document["id"], "解析结果没有保存成功")


def _fail_job(settings: Settings, job_id: int, document_id: int | None, message: str) -> None:
    moment = now()
    with transaction(settings) as conn:
        conn.execute(
            "UPDATE jobs SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
            (message, moment, job_id),
        )
        if document_id is not None:
            conn.execute(
                """
                UPDATE documents
                SET status = 'failed', error = ?, updated_at = ?
                WHERE id = ?
                """,
                (message, moment, document_id),
            )


def _attach_collections(settings: Settings, documents: list[dict]) -> list[dict]:
    if not documents:
        return documents
    ids = [item["id"] for item in documents]
    conn = connect(settings)
    try:
        rows = conn.execute(
            f"""
            SELECT collection_documents.document_id, collections.name
            FROM collection_documents
            JOIN collections ON collections.id = collection_documents.collection_id
            WHERE collection_documents.document_id IN ({",".join("?" for _ in ids)})
            ORDER BY collections.name
            """,
            ids,
        ).fetchall()
    finally:
        conn.close()
    grouped: dict[int, list[str]] = {}
    for row in rows:
        grouped.setdefault(row["document_id"], []).append(row["name"])
    for item in documents:
        item["collections"] = grouped.get(item["id"], [])
    return documents


def _readable_document(conn, actor: dict, document_id: int):
    row = _load_document(conn, document_id)
    if actor["role"] == "reader" and not _reader_may_read(conn, document_id):
        raise not_found()
    return row


def list_notes(settings: Settings, actor: dict, document_id: int) -> list[dict]:
    conn = connect(settings)
    try:
        _readable_document(conn, actor, document_id)
        rows = conn.execute(
            """
            SELECT * FROM notes
            WHERE user_id = ? AND document_id = ?
            ORDER BY id DESC
            """,
            (actor["id"], document_id),
        ).fetchall()
    finally:
        conn.close()
    return [
        {"id": row["id"], "document_id": row["document_id"], "body": row["body"], "updated_at": row["updated_at"]}
        for row in rows
    ]


def create_note(settings: Settings, actor: dict, document_id: int, body: str) -> dict:
    body = (body or "").strip()
    if not body:
        raise invalid("笔记不能为空")
    if len(body) > 4000:
        raise invalid("笔记太长了")
    moment = now()
    with transaction(settings) as conn:
        _readable_document(conn, actor, document_id)
        cur = conn.execute(
            """
            INSERT INTO notes (user_id, document_id, chunk_id, body, created_at, updated_at)
            VALUES (?, ?, NULL, ?, ?, ?)
            """,
            (actor["id"], document_id, body, moment, moment),
        )
        return {"id": cur.lastrowid, "document_id": document_id, "body": body, "updated_at": moment}


def delete_note(settings: Settings, actor: dict, note_id: int) -> dict:
    with transaction(settings) as conn:
        row = conn.execute(
            "SELECT id FROM notes WHERE id = ? AND user_id = ?",
            (note_id, actor["id"]),
        ).fetchone()
        if row is None:
            raise not_found()
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    return {"ok": True}


def _public_pack(row, items: list[dict] | None = None) -> dict:
    payload = {
        "id": row["id"],
        "title": row["title"],
        "purpose": row["purpose"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if items is not None:
        payload["items"] = items
    return payload


def list_packs(settings: Settings, actor: dict) -> list[dict]:
    conn = connect(settings)
    try:
        rows = conn.execute(
            "SELECT * FROM material_packs WHERE user_id = ? ORDER BY updated_at DESC, id DESC",
            (actor["id"],),
        ).fetchall()
    finally:
        conn.close()
    return [_public_pack(row) for row in rows]


def create_pack(settings: Settings, actor: dict, title: str, purpose: str) -> dict:
    title = (title or "").strip()[:200]
    if not title:
        raise invalid("材料包需要一个标题")
    moment = now()
    with transaction(settings) as conn:
        cur = conn.execute(
            """
            INSERT INTO material_packs (user_id, title, purpose, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (actor["id"], title, (purpose or "").strip()[:500], moment, moment),
        )
        row = conn.execute("SELECT * FROM material_packs WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _public_pack(row, [])


def _owned_pack(conn, actor: dict, pack_id: int):
    row = conn.execute(
        "SELECT * FROM material_packs WHERE id = ? AND user_id = ?",
        (pack_id, actor["id"]),
    ).fetchone()
    if row is None:
        raise not_found()
    return row


def _items_for_pack(conn, pack_id: int) -> list[dict]:
    pointer = conn.execute("SELECT snapshot_id FROM version_pointer WHERE id = 1").fetchone()
    current = pointer["snapshot_id"] if pointer else None
    rows = conn.execute(
        "SELECT * FROM material_items WHERE pack_id = ? ORDER BY id",
        (pack_id,),
    ).fetchall()
    items = []
    for row in rows:
        in_current = False
        current_title = ""
        if row["document_id"] is not None and current is not None:
            found = conn.execute(
                """
                SELECT 1 FROM chunks
                JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
                WHERE chunks.document_id = ? AND snapshot_chunks.snapshot_id = ?
                LIMIT 1
                """,
                (row["document_id"], current),
            ).fetchone()
            in_current = found is not None
        if row["document_id"] is not None:
            document = conn.execute("SELECT title FROM documents WHERE id = ?", (row["document_id"],)).fetchone()
            current_title = document["title"] if document else ""
        items.append(
            {
                "id": row["id"],
                "section": row["section"],
                "excerpt": row["excerpt"],
                "page_start": row["page_start"],
                "page_end": row["page_end"],
                "title": row["title"],
                "authors": row["authors"],
                "year": row["year"],
                "chunk_id": row["chunk_id"],
                "snapshot_id": row["snapshot_id"],
                "document_id": row["document_id"],
                "in_current_version": in_current,
                "title_changed": bool(current_title and current_title != row["title"]),
                "current_title": current_title if current_title != row["title"] else "",
                "note": row["note"] if "note" in row.keys() else "",
            }
        )
    return items


def get_pack(settings: Settings, actor: dict, pack_id: int) -> dict:
    conn = connect(settings)
    try:
        row = _owned_pack(conn, actor, pack_id)
        return _public_pack(row, _items_for_pack(conn, pack_id))
    finally:
        conn.close()


def add_pack_item(
    settings: Settings,
    actor: dict,
    pack_id: int,
    chunk_id: int | None,
    section: str,
    document_id: int | None = None,
    kind: str | None = None,
    quote: str | None = None,
) -> dict:
    if document_id and kind:
        return _add_understanding_item(settings, actor, pack_id, document_id, kind, section)
    if not chunk_id:
        raise invalid("请选择一条摘录或一条已抽出的内容")
    section = (section or "摘录").strip()[:80] or "摘录"
    with transaction(settings) as conn:
        _owned_pack(conn, actor, pack_id)
        chunk = conn.execute(
            """
            SELECT chunks.*, documents.title, documents.authors, documents.year
            FROM chunks
            JOIN documents ON documents.id = chunks.document_id
            WHERE chunks.id = ?
            """,
            (chunk_id,),
        ).fetchone()
        if chunk is None:
            raise not_found()
        if actor["role"] == "reader" and not _reader_may_read(conn, chunk["document_id"]):
            raise not_found()
        hosted = conn.execute(
            """
            SELECT snapshot_id FROM snapshot_chunks
            WHERE chunk_id = ?
            ORDER BY snapshot_id DESC
            LIMIT 1
            """,
            (chunk_id,),
        ).fetchone()
        if hosted is None:
            raise not_found()
        excerpt = _kept_excerpt(chunk["text"], quote)
        moment = now()
        conn.execute(
            """
            INSERT INTO material_items (
                pack_id, section, excerpt, page_start, page_end, title, authors, year,
                chunk_id, snapshot_id, document_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pack_id,
                section,
                excerpt,
                chunk["page_start"],
                chunk["page_end"],
                chunk["title"],
                chunk["authors"],
                chunk["year"],
                chunk["id"],
                hosted["snapshot_id"],
                chunk["document_id"],
                moment,
            ),
        )
        conn.execute("UPDATE material_packs SET updated_at = ? WHERE id = ?", (moment, pack_id))
    return get_pack(settings, actor, pack_id)


def _add_understanding_item(
    settings: Settings,
    actor: dict,
    pack_id: int,
    document_id: int,
    kind: str,
    section: str,
) -> dict:
    from app.understand import LABELS

    if kind not in LABELS:
        raise invalid("这条内容不能放进材料包")
    section = (section or "").strip()[:80] or LABELS[kind]
    with transaction(settings) as conn:
        _owned_pack(conn, actor, pack_id)
        document = _load_document(conn, document_id)
        if actor["role"] == "reader" and not _reader_may_read(conn, document_id):
            raise not_found()
        hosted = conn.execute(
            """
            SELECT snapshot_chunks.snapshot_id
            FROM chunks
            JOIN snapshot_chunks ON snapshot_chunks.chunk_id = chunks.id
            WHERE chunks.document_id = ?
            ORDER BY snapshot_chunks.snapshot_id DESC
            LIMIT 1
            """,
            (document_id,),
        ).fetchone()
        if hosted is None:
            raise not_found()
        items = _public_understanding(document)
        chosen = next((item for item in items if item["kind"] == kind), None)
        if chosen is None:
            raise invalid("这条内容还没有抽出，不能放进材料包")
        excerpt = f"{chosen['text']}\n原文：{chosen['evidence']}"
        moment = now()
        conn.execute(
            """
            INSERT INTO material_items (
                pack_id, section, excerpt, page_start, page_end, title, authors, year,
                chunk_id, snapshot_id, document_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                pack_id,
                section,
                excerpt,
                chosen["page"],
                chosen["page"],
                document["title"],
                document["authors"],
                document["year"],
                hosted["snapshot_id"],
                document_id,
                moment,
            ),
        )
        conn.execute("UPDATE material_packs SET updated_at = ? WHERE id = ?", (moment, pack_id))
    return get_pack(settings, actor, pack_id)


_LINKISH = re.compile(r"^(https?://|doi[\.:]|10\.\d{4,}/)", re.IGNORECASE)


def _kept_excerpt(text: str, quote: str | None) -> str:
    """只保留片段里真有的文字。对不上的引文丢掉，也不把开头的链接当成摘录。"""
    from app.llm import _evidence_supports

    cleaned = re.sub(r"\s+", " ", text or "").strip()
    candidate = re.sub(r"\s+", " ", quote or "").strip().strip("… ")
    if len(candidate) >= 12 and _evidence_supports(candidate, cleaned):
        excerpt = candidate
    else:
        excerpt = _without_leading_links(cleaned)
    if len(excerpt) > 500:
        excerpt = excerpt[:499] + "…"
    return excerpt


def _without_leading_links(text: str) -> str:
    parts = text.split()
    index = 0
    while index < len(parts) and (_LINKISH.search(parts[index]) or parts[index] in {"|", "·"} or parts[index].isdigit()):
        index += 1
    remainder = " ".join(parts[index:]).lstrip(" |")
    return remainder or text


def update_pack_item(settings: Settings, actor: dict, pack_id: int, item_id: int, fields: dict) -> dict:
    """只改章节和笔记。摘录保持放入时的原文。"""
    with transaction(settings) as conn:
        _owned_pack(conn, actor, pack_id)
        item = conn.execute(
            "SELECT * FROM material_items WHERE id = ? AND pack_id = ?",
            (item_id, pack_id),
        ).fetchone()
        if item is None:
            raise not_found()
        section = fields["section"] if "section" in fields else item["section"]
        note = fields["note"] if "note" in fields else (item["note"] if "note" in item.keys() else "")
        section = str(section or "").strip()[:80]
        if not section:
            raise invalid("章节不能为空")
        note = str(note or "").strip()[:500]
        moment = now()
        conn.execute(
            "UPDATE material_items SET section = ?, note = ? WHERE id = ?",
            (section, note, item_id),
        )
        conn.execute("UPDATE material_packs SET updated_at = ? WHERE id = ?", (moment, pack_id))
    return get_pack(settings, actor, pack_id)


def export_pack(settings: Settings, actor: dict, pack_id: int) -> str:
    pack = get_pack(settings, actor, pack_id)
    lines = [f"# {pack['title']}", ""]
    if pack["purpose"]:
        lines.extend([pack["purpose"], ""])
    for item in pack["items"]:
        lines.append(f"## {item['section']}")
        lines.append("")
        lines.append(f"> {item['excerpt']}")
        lines.append("")
        if item.get("note"):
            lines.append(f"笔记：{item['note']}")
            lines.append("")
        citation = " ".join(
            part
            for part in [
                item["authors"],
                f"({item['year']})" if item["year"] else "",
                item["title"],
                f"第 {item['page_start']} 页" if item["page_start"] else "",
            ]
            if part
        )
        lines.append(citation)
        if not item["in_current_version"]:
            lines.append("该文献不在当前版本中。")
        if item["title_changed"]:
            lines.append(f"当前题名：{item['current_title']}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_report(settings: Settings, actor: dict, pack_id: int) -> str:
    pack = get_pack(settings, actor, pack_id)
    lines = [
        f"# {pack['title']}",
        "",
        "这份报告草稿只整理材料包里已经收集的摘录和已放入的内容，不补充之外的句子。",
        "",
    ]
    if pack["purpose"]:
        lines.extend([pack["purpose"], ""])
    if not pack["items"]:
        lines.append("还没有摘录。先在检索结果或文献的内容理解里放入。")
        lines.append("")
        return "\n".join(lines)
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for item in pack["items"]:
        section = item["section"] or "摘录"
        if section not in grouped:
            order.append(section)
            grouped[section] = []
        grouped[section].append(item)
    references: list[str] = []
    seen: set[tuple] = set()
    for section in order:
        lines.extend([f"## {section}", ""])
        for item in grouped[section]:
            lines.append(item["excerpt"])
            lines.append("")
            if item.get("note"):
                lines.append(f"笔记：{item['note']}")
                lines.append("")
            source = " ".join(
                part
                for part in [
                    item["authors"],
                    f"({item['year']})" if item["year"] else "",
                    item["title"],
                    f"第 {item['page_start']} 页" if item["page_start"] else "",
                ]
                if part
            )
            lines.append(f"来源：{source}")
            if not item["in_current_version"]:
                lines.append("该文献不在当前版本中。")
            lines.append("")
            key = (item["title"], item["authors"], item["year"])
            if key not in seen:
                seen.add(key)
                references.append(source)
    lines.extend(["## 参考文献", ""])
    for index, source in enumerate(references, start=1):
        lines.append(f"{index}. {source}")
    lines.append("")
    return "\n".join(lines)


def list_collections(settings: Settings, actor: dict) -> list[dict]:
    del actor
    conn = connect(settings)
    try:
        rows = conn.execute("SELECT * FROM collections ORDER BY name").fetchall()
    finally:
        conn.close()
    return [{"id": row["id"], "name": row["name"], "description": row["description"]} for row in rows]


def assign_collection(settings: Settings, actor: dict, document_id: int, name: str) -> dict:
    _require_editor(actor)
    name = (name or "").strip()[:80]
    if not name:
        raise invalid("专题需要一个名称")
    with transaction(settings) as conn:
        _load_document(conn, document_id)
        found = conn.execute("SELECT * FROM collections WHERE name = ?", (name,)).fetchone()
        if found is None:
            cur = conn.execute(
                "INSERT INTO collections (name, description, created_at) VALUES (?, '', ?)",
                (name, now()),
            )
            collection_id = cur.lastrowid
        else:
            collection_id = found["id"]
        conn.execute(
            "INSERT OR IGNORE INTO collection_documents (collection_id, document_id) VALUES (?, ?)",
            (collection_id, document_id),
        )
    return get_document(settings, actor, document_id)
