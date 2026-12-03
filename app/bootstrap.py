"""把本机提供的论文导入并发布。库里已有待发布文献时才发布，避免每次启动都换版本。"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.db import connect
from app.import_folder import import_folder
from app.jobs import drain
from app.service import current_version, ensure_local_owner, publish, refresh_catalog


def prepare_library(settings: Settings, folder: Path | None = None) -> dict:
    folder = folder or (settings.root / "docmaterrial")
    actor = ensure_local_owner(settings)
    if not folder.is_dir():
        return {"folder": str(folder), "seen": 0, "added": 0, "published": False}
    print(f"正在读取论文目录：{folder.name}")
    imported = import_folder(folder, settings)
    print(f"看到 {imported['seen']} 个 PDF，新加入 {imported['added']}，重复 {imported['duplicates']}。")
    for item in imported["failed"]:
        print(item)
    processed = drain(settings, limit=500)
    if processed:
        print(f"已解析 {processed} 篇。")
    labeled = refresh_catalog(settings)
    if labeled:
        print(f"已按正文整理 {labeled} 篇文献的题名、关键词和 DOI。")
    conn = connect(settings)
    try:
        ready = conn.execute(
            """
            SELECT COUNT(*) AS n FROM documents
            WHERE status IN ('pending_publish', 'stale')
            """
        ).fetchone()["n"]
    finally:
        conn.close()
    if not ready:
        version = current_version(settings)
        return {
            "seen": imported["seen"],
            "added": imported["added"],
            "duplicates": imported["duplicates"],
            "failed": imported["failed"],
            "published": False,
            "snapshot_id": version["snapshot_id"],
        }
    version = current_version(settings)
    published = publish(settings, actor, version["snapshot_id"], "纳入提供的论文")
    print(f"已发布文献版本 #{published['snapshot_id']}，共 {published['document_count']} 篇。")
    return {
        "seen": imported["seen"],
        "added": imported["added"],
        "duplicates": imported["duplicates"],
        "failed": imported["failed"],
        "published": True,
        "snapshot_id": published["snapshot_id"],
        "document_count": published["document_count"],
    }
