import logging

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def quiet_logs():
    logging.getLogger("zhny").setLevel(logging.ERROR)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "library"))
    monkeypatch.setenv("APP_SECRET", "test-secret")
    monkeypatch.setenv("ZHNY_WORKER", "0")
    monkeypatch.setenv("BCRYPT_ROUNDS", "4")
    monkeypatch.setenv("AUTH_REQUIRED", "1")
    monkeypatch.setenv("ADMIN_USERNAME", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    from app.config import load_settings
    from app.main import create_app

    app = create_app(load_settings())
    with TestClient(app) as test_client:
        yield test_client


def pytest_runtest_logreport(report):
    if report.when != "call":
        return
    title = getattr(report, "case_title", None)
    if not title:
        return
    state = "通过" if report.passed else "失败"
    print(f"[{state}] {title}")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    mark = item.get_closest_marker("case")
    if mark:
        report.case_title = mark.args[0]
