"""把一个目录里的 PDF 导入文献库，但不发布。"""

from __future__ import annotations

import sys
from pathlib import Path

from app.config import load_settings
from app.db import connect, migrate
from app.errors import AppError
from app.service import ensure_seed_admin, public_user, upload_pdf


def import_folder(folder: Path, settings=None) -> dict:
    settings = settings or load_settings()
    migrate(settings)
    ensure_seed_admin(settings)
    conn = connect(settings)
    try:
        admin = conn.execute(
            "SELECT * FROM users WHERE role = 'admin' AND disabled = 0 ORDER BY id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if admin is None:
        raise SystemExit("还没有管理员。先打开应用创建账号，或设置 ADMIN_USERNAME 和 ADMIN_PASSWORD。")
    actor = public_user(admin)
    added = 0
    duplicates = 0
    failed: list[str] = []
    paths = sorted(path for path in folder.iterdir() if path.is_file() and path.suffix.lower() == ".pdf")
    for path in paths:
        try:
            result = upload_pdf(settings, actor, path.name, path.read_bytes())
        except AppError as exc:
            failed.append(f"{path.name}: {exc.message}")
            continue
        if result["duplicate"]:
            duplicates += 1
        else:
            added += 1
    return {"added": added, "duplicates": duplicates, "failed": failed, "seen": len(paths)}


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("用法: python -m app.import_folder <PDF目录>")
    folder = Path(sys.argv[1])
    if not folder.is_dir():
        raise SystemExit("没有找到这个目录")
    result = import_folder(folder)
    print(f"看到 {result['seen']} 个 PDF，新加入 {result['added']}，重复 {result['duplicates']}。")
    print("这些文献还没有发布。打开应用，确认解析完成后再发布。")
    for item in result["failed"]:
        print(item)


if __name__ == "__main__":
    main()
