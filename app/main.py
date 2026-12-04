from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import PRODUCT
from app.api import router
from app.config import Settings, load_settings
from app.db import migrate
from app.errors import AppError
from app.jobs import worker_loop
from app.service import ensure_seed_admin

log = logging.getLogger("zhny")
DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    migrate(settings)
    ensure_seed_admin(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        thread: threading.Thread | None = None
        if app.state.settings.worker:
            thread = threading.Thread(
                target=worker_loop,
                args=(app.state.settings, stop),
                name="zhny-jobs",
                daemon=True,
            )
            thread.start()
        yield
        stop.set()
        if thread is not None:
            thread.join(timeout=2)

    app = FastAPI(title=PRODUCT, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.include_router(router)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError):
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request: Request, _exc: RequestValidationError):
        return JSONResponse({"error": "invalid_input", "message": "请求内容不正确"}, status_code=400)

    @app.exception_handler(Exception)
    async def handle_unexpected(_request: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(
            {"error": "task_failed", "message": "服务暂时无法完成这个操作"},
            status_code=500,
        )

    if (DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api"):
            return JSONResponse({"error": "not_found", "message": "没有找到"}, status_code=404)
        index = DIST / "index.html"
        if not index.is_file():
            return JSONResponse(
                {"error": "not_found", "message": "界面还没有构建"},
                status_code=503,
            )
        candidate = (DIST / full_path).resolve() if full_path else index
        if full_path and candidate.is_file() and DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index)

    return app
