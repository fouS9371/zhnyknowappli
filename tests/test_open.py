import pytest
from fastapi.testclient import TestClient

from app.bootstrap import prepare_library
from tests.test_mvp import ALPHA, make_pdf


def open_client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "open-library"))
    monkeypatch.setenv("APP_SECRET", "test-secret")
    monkeypatch.setenv("ZHNY_WORKER", "0")
    monkeypatch.setenv("BCRYPT_ROUNDS", "4")
    monkeypatch.setenv("AUTH_REQUIRED", "0")
    monkeypatch.setenv("ADMIN_USERNAME", "")
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    from app.config import load_settings
    from app.main import create_app

    return TestClient(create_app(load_settings()))


@pytest.mark.case("不登录也能检索文献库")
def test_open_without_password(tmp_path, monkeypatch):
    with open_client(tmp_path, monkeypatch) as client:
        documents = client.get("/api/documents")
        assert documents.status_code == 200
        me = client.get("/api/me")
        assert me.status_code == 200
        assert me.json()["role"] == "admin"
        meta = client.get("/api/meta")
        assert meta.json()["auth_required"] is False


@pytest.mark.case("提供的论文目录会解析并发布")
def test_prepare_library_publishes_folder(tmp_path, monkeypatch):
    folder = tmp_path / "papers"
    folder.mkdir()
    (folder / "swine.pdf").write_bytes(make_pdf(ALPHA))
    with open_client(tmp_path, monkeypatch) as client:
        result = prepare_library(client.app.state.settings, folder)
        assert result["added"] == 1
        assert result["published"] is True
        rows = client.get("/api/documents").json()
        assert rows[0]["status"] == "published"
        session = client.post("/api/search-sessions").json()
        found = client.post(
            f"/api/search-sessions/{session['id']}/query",
            json={"q": "ALPHAMARKER"},
        ).json()["results"]
        assert found
        again = prepare_library(client.app.state.settings, folder)
        assert again["duplicates"] == 1
        assert again["published"] is False
