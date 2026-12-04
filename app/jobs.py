from __future__ import annotations

import logging
import threading

from app.config import Settings
from app.db import connect, transaction
from app.service import finish_parse, finish_reembed, now

log = logging.getLogger("zhny")


def recover_jobs(settings: Settings) -> None:
    conn = connect(settings)
    try:
        conn.execute(
            """
            UPDATE jobs SET status = 'pending', updated_at = ?
            WHERE status = 'running'
            """,
            (now(),),
        )
    finally:
        conn.close()


def run_once(settings: Settings) -> bool:
    with transaction(settings) as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status = 'pending' ORDER BY id LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        moment = now()
        updated = conn.execute(
            """
            UPDATE jobs SET status = 'running', updated_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (moment, row["id"]),
        )
        if updated.rowcount != 1:
            return False
        if row["document_id"] is not None:
            conn.execute(
                """
                UPDATE documents SET status = 'processing', updated_at = ?
                WHERE id = ? AND status = 'uploaded'
                """,
                (moment, row["document_id"]),
            )
        job = dict(row)
    if job["type"] == "reembed":
        finish_reembed(settings, job)
        return True
    if job["type"] != "parse":
        log.error("unknown job %s", job["id"])
        with transaction(settings) as conn:
            conn.execute(
                "UPDATE jobs SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                ("无法识别的任务", now(), job["id"]),
            )
        return True
    finish_parse(settings, job)
    return True


def drain(settings: Settings, limit: int = 100) -> int:
    count = 0
    while count < limit and run_once(settings):
        count += 1
    return count


def worker_loop(settings: Settings, stop: threading.Event) -> None:
    recover_jobs(settings)
    while not stop.is_set():
        try:
            worked = run_once(settings)
        except Exception:
            log.exception("worker iteration failed")
            worked = False
        if not worked:
            stop.wait(0.4)
