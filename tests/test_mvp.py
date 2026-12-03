import fitz
import pytest
from fastapi.testclient import TestClient

from app.embeddings import cosine, embed
from app.jobs import drain

ALPHA = (
    "Precision livestock notes on swine respiratory health. "
    "ALPHAMARKER was recorded from hourly activity sensors in the finishing barn. "
    "Coughing and fever were associated with reduced movement."
)
BETA = (
    "A separate note on dairy housing. "
    "BETAMARKER tracked grazing time and rumination in a pasture trial. "
    "The collar study does not discuss swine fever."
)


def make_pdf(text: str) -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_textbox(fitz.Rect(64, 72, 540, 760), text, fontsize=12)
    data = document.tobytes()
    document.close()
    return data


def empty_pdf() -> bytes:
    document = fitz.open()
    document.new_page()
    data = document.tobytes()
    document.close()
    return data


def encrypted_pdf() -> bytes:
    document = fitz.open()
    page = document.new_page()
    page.insert_textbox(fitz.Rect(64, 72, 540, 760), ALPHA, fontsize=12)
    data = document.tobytes(
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw="secret",
        owner_pw="owner-secret",
    )
    document.close()
    return data


def setup_admin(client: TestClient, username: str = "keeper", password: str = "password123") -> dict:
    response = client.post("/api/setup", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def add_user(client: TestClient, username: str, role: str) -> TestClient:
    created = client.post(
        "/api/users",
        json={"username": username, "password": "password123", "role": role},
    )
    assert created.status_code == 200, created.text
    other = TestClient(client.app)
    logged = other.post("/api/login", json={"username": username, "password": "password123"})
    assert logged.status_code == 200, logged.text
    return other


def upload(client: TestClient, text: str, name: str = "paper.pdf"):
    response = client.post(
        "/api/documents",
        files={"file": (name, make_pdf(text), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def process(client: TestClient) -> None:
    assert drain(client.app.state.settings) >= 1


def publish(client: TestClient, note: str = "发布") -> dict:
    version = client.get("/api/version").json()
    response = client.post(
        "/api/publish",
        json={"base_snapshot_id": version["snapshot_id"], "note": note},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.case("语义相近的文本比无关文本更接近")
def test_embedding_ranks_related_text():
    related = cosine(
        embed("swine fever coughing hourly activity"),
        embed("hourly activity of swine with fever and coughing"),
    )
    unrelated = cosine(
        embed("swine fever coughing hourly activity"),
        embed("dairy collar accelerometer grazing pasture"),
    )
    assert related > unrelated


@pytest.mark.case("未登录不能读取文献")
def test_unauthenticated_cannot_read(client: TestClient):
    response = client.get("/api/documents")
    assert response.status_code == 401
    assert response.json()["error"] == "unauthorized"


@pytest.mark.case("只能创建一次管理员")
def test_setup_once(client: TestClient):
    setup_admin(client)
    again = client.post("/api/setup", json={"username": "other", "password": "password123"})
    assert again.status_code == 409
    assert again.json()["error"] == "conflict"


@pytest.mark.case("读者不能上传，编辑可以改正元数据")
def test_roles_and_metadata(client: TestClient):
    setup_admin(client)
    reader = add_user(client, "reader1", "reader")
    denied = reader.post(
        "/api/documents",
        files={"file": ("a.pdf", make_pdf(ALPHA), "application/pdf")},
    )
    assert denied.status_code == 403
    uploaded = upload(client, ALPHA)
    process(client)
    patched = client.patch(
        f"/api/documents/{uploaded['document']['id']}",
        json={"title": "猪只呼吸道活动监测", "authors": "Li", "year": "2024", "tags": "猪, 活动量"},
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["title"] == "猪只呼吸道活动监测"
    assert body["authors"] == "Li"
    assert body["tags"] == "猪, 活动量"


@pytest.mark.case("重复文件不产生第二份原文")
def test_duplicate_upload(client: TestClient):
    setup_admin(client)
    data = make_pdf(ALPHA)
    first = client.post("/api/documents", files={"file": ("a.pdf", data, "application/pdf")})
    second = client.post("/api/documents", files={"file": ("b.pdf", data, "application/pdf")})
    assert first.json()["duplicate"] is False
    assert second.json()["duplicate"] is True
    assert second.json()["document"]["id"] == first.json()["document"]["id"]
    assert len(client.get("/api/documents").json()) == 1


@pytest.mark.case("非 PDF 被拒绝，空文本和加密文件失败且不互相挡住")
def test_bad_files_do_not_block_good_ones(client: TestClient, tmp_path):
    setup_admin(client)
    rejected = client.post("/api/documents", files={"file": ("note.txt", b"not a pdf", "text/plain")})
    assert rejected.status_code == 400
    assert rejected.json()["error"] == "invalid_input"
    upload(client, ALPHA, "good.pdf")
    empty = client.post("/api/documents", files={"file": ("empty.pdf", empty_pdf(), "application/pdf")})
    locked = client.post("/api/documents", files={"file": ("locked.pdf", encrypted_pdf(), "application/pdf")})
    assert empty.status_code == 200
    assert locked.status_code == 200
    drain(client.app.state.settings)
    rows = {item["original_name"]: item for item in client.get("/api/documents").json()}
    assert rows["good.pdf"]["status"] == "pending_publish"
    assert rows["empty.pdf"]["status"] == "failed"
    assert "文本层" in rows["empty.pdf"]["error"]
    assert rows["locked.pdf"]["status"] == "failed"
    assert "加密" in rows["locked.pdf"]["error"]
    blob = client.get("/api/documents").text + client.get("/api/jobs").text
    assert str(tmp_path) not in blob
    assert "secret.key" not in blob


@pytest.mark.case("超过大小上限的文件不会入库")
def test_oversized_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "big"))
    monkeypatch.setenv("APP_SECRET", "test-secret")
    monkeypatch.setenv("ZHNY_WORKER", "0")
    monkeypatch.setenv("BCRYPT_ROUNDS", "4")
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    from app.config import load_settings
    from app.main import create_app

    app = create_app(load_settings())
    with TestClient(app) as client:
        setup_admin(client)
        payload = b"%PDF-" + b"0" * (1024 * 1024 + 32)
        response = client.post("/api/documents", files={"file": ("big.pdf", payload, "application/pdf")})
        assert response.status_code == 400
        assert client.get("/api/documents").json() == []


@pytest.mark.case("读者在发布前看不到文献，发布后才能打开原文")
def test_reader_sees_only_published(client: TestClient):
    setup_admin(client)
    reader = add_user(client, "reader2", "reader")
    uploaded = upload(client, ALPHA)
    process(client)
    document_id = uploaded["document"]["id"]
    assert reader.get("/api/documents").json() == []
    hidden = reader.get(f"/api/documents/{document_id}")
    assert hidden.status_code == 404
    assert hidden.json()["error"] == "not_found"
    denied = reader.post("/api/publish", json={"base_snapshot_id": None, "note": "no"})
    assert denied.status_code == 403
    publish(client)
    visible = reader.get("/api/documents").json()
    assert [item["id"] for item in visible] == [document_id]
    opened = reader.get(f"/api/documents/{document_id}/file")
    assert opened.status_code == 200
    assert opened.content.startswith(b"%PDF")
    assert str(client.app.state.settings.data_dir) not in opened.headers.get("content-disposition", "")


@pytest.mark.case("检索能命中已发布片段并带页码")
def test_search_returns_page(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA)
    upload(client, BETA)
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    found = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER", "limit": 5},
    )
    assert found.status_code == 200
    results = found.json()["results"]
    assert results
    assert results[0]["page_start"] >= 1
    assert "ALPHAMARKER" in results[0]["excerpt"]
    assert "BETAMARKER" not in results[0]["excerpt"]


@pytest.mark.case("已打开的检索不混入之后发布的文献")
def test_pinned_snapshot_ignores_later_publish(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA, "alpha.pdf")
    drain(client.app.state.settings)
    publish(client, "第一版")
    first = client.post("/api/search-sessions").json()
    upload(client, BETA, "beta.pdf")
    drain(client.app.state.settings)
    publish(client, "第二版")
    old = client.post(
        f"/api/search-sessions/{first['id']}/query",
        json={"q": "BETAMARKER"},
    ).json()["results"]
    assert old == []
    still = client.post(
        f"/api/search-sessions/{first['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    assert still
    latest = client.post("/api/search-sessions").json()
    newer = client.post(
        f"/api/search-sessions/{latest['id']}/query",
        json={"q": "BETAMARKER"},
    ).json()["results"]
    assert newer
    assert newer[0]["document_id"] != still[0]["document_id"]


@pytest.mark.case("同时基于同一版本发布时只有一次成功")
def test_publish_conflict(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA)
    drain(client.app.state.settings)
    version = client.get("/api/version").json()
    first = client.post("/api/publish", json={"base_snapshot_id": version["snapshot_id"], "note": "甲"})
    second = client.post("/api/publish", json={"base_snapshot_id": version["snapshot_id"], "note": "乙"})
    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["error"] == "conflict"
    snapshots = client.get("/api/snapshots").json()
    assert len(snapshots) == 1
    assert snapshots[0]["current"] is True


@pytest.mark.case("回滚后新会话回到旧版本，旧会话保持不变")
def test_rollback_and_old_session(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA, "alpha.pdf")
    drain(client.app.state.settings)
    first = publish(client, "只有甲")
    session = client.post("/api/search-sessions").json()
    upload(client, BETA, "beta.pdf")
    drain(client.app.state.settings)
    publish(client, "加上乙")
    current = client.get("/api/version").json()
    rolled = client.post(
        "/api/rollback",
        json={"snapshot_id": first["snapshot_id"], "base_snapshot_id": current["snapshot_id"]},
    )
    assert rolled.status_code == 200
    fresh = client.post("/api/search-sessions").json()
    hidden = client.post(
        f"/api/search-sessions/{fresh['id']}/query",
        json={"q": "BETAMARKER"},
    ).json()["results"]
    assert hidden == []
    kept = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    assert kept


@pytest.mark.case("撤下文献后，旧检索仍能引用，新版本不再命中")
def test_withdraw_keeps_old_session(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA)
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    withdrawn = client.post(f"/api/documents/{uploaded['document']['id']}/withdraw")
    assert withdrawn.json()["status"] == "withdrawn"
    publish(client, "撤下")
    old = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    new = client.post("/api/search-sessions").json()
    gone = client.post(
        f"/api/search-sessions/{new['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    assert old
    assert gone == []


@pytest.mark.case("问答只引用命中的片段，没有依据时明确说明")
def test_excerpt_answers_do_not_invent(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA)
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/qa-sessions").json()
    assert session["mode"] == "excerpt"
    answered = client.post(
        f"/api/qa-sessions/{session['id']}/messages",
        json={"question": "ALPHAMARKER hourly activity"},
    ).json()
    assert answered["mode"] == "excerpt"
    assert answered["insufficient"] is False
    assert answered["citations"]
    assert "不是模型撰写的综述" in answered["answer"]
    assert all(item["chunk_id"] and item["page_start"] >= 1 for item in answered["citations"])
    weak = client.post(
        f"/api/qa-sessions/{session['id']}/messages",
        json={"question": "zzzz-quantum-bagel-nomatch"},
    ).json()
    assert weak["insufficient"] is True
    assert "没有足够依据" in weak["answer"]


@pytest.mark.case("别人的问答会话不能打开")
def test_qa_session_is_private(client: TestClient):
    setup_admin(client)
    session = client.post("/api/qa-sessions").json()
    reader = add_user(client, "reader3", "reader")
    hidden = reader.post(f"/api/qa-sessions/{session['id']}/messages", json={"question": "猪只健康"})
    assert hidden.status_code == 404


@pytest.mark.case("界面由应用托管")
def test_application_shell(client: TestClient):
    response = client.get("/")
    if response.status_code == 503:
        pytest.skip("界面尚未构建")
    assert "智慧农业文献库" in response.text
