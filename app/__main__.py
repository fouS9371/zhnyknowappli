from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn

from app import PRODUCT
from app.bootstrap import prepare_library
from app.config import load_settings
from app.main import create_app

log = logging.getLogger("zhny")


def _free_port(host: str, start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
            except OSError:
                continue
            return port
    raise SystemExit("没有可用端口，文献库没有启动")


def _wait_until_ready(port: int) -> None:
    url = f"http://127.0.0.1:{port}/api/health"
    for _ in range(80):
        try:
            with urllib.request.urlopen(url, timeout=0.3) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.1)
    raise SystemExit("服务没有在预期时间内启动")


def _keep_streams() -> None:
    # pythonw 没有控制台，stdout/stderr 是 None，print 和日志会直接让进程退出。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def main() -> None:
    _keep_streams()
    parser = argparse.ArgumentParser(description=f"启动{PRODUCT}")
    parser.add_argument("--no-window", action="store_true", help="只启动服务，不打开窗口")
    args = parser.parse_args()
    settings = load_settings()
    index = settings.root / "web" / "dist" / "index.html"
    if not index.is_file():
        print("界面还没有构建。请先在 web 目录执行 npm install，再执行 npm run build。")
    port = _free_port(settings.host, settings.port)
    app = create_app(settings)
    prepare_library(settings)
    config = uvicorn.Config(app, host=settings.host, port=port, log_level="info")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="zhny-http")
    thread.start()
    _wait_until_ready(port)
    url = f"http://127.0.0.1:{port}/"
    log.info("%s已启动：%s", PRODUCT, url)
    if args.no_window:
        thread.join()
        return
    try:
        import webview

        webview.create_window(
            PRODUCT,
            url,
            width=1440,
            height=920,
            min_size=(1100, 720),
            background_color="#1b2822",
        )
        webview.start()
    except Exception:
        log.exception("无法打开应用窗口，改为使用浏览器")
        webbrowser.open(url)
        thread.join()
    server.should_exit = True


if __name__ == "__main__":
    main()
