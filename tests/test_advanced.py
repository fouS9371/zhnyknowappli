from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.import_folder import import_folder
from tests.test_mvp import ALPHA, add_user, drain, make_pdf, publish, setup_admin, upload


@pytest.mark.case("笔记只对作者本人可见")
def test_notes_stay_private(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA)
    drain(client.app.state.settings)
    publish(client)
    document_id = uploaded["document"]["id"]
    reader = add_user(client, "note_reader", "reader")
    created = reader.post(f"/api/documents/{document_id}/notes", json={"body": "写报告时回到活动量这段"})
    assert created.status_code == 200, created.text
    assert reader.get(f"/api/documents/{document_id}/notes").json()[0]["body"].startswith("写报告")
    assert client.get(f"/api/documents/{document_id}/notes").json() == []
    other = add_user(client, "note_other", "reader")
    assert other.get(f"/api/documents/{document_id}/notes").json() == []
    removed = client.delete(f"/api/notes/{created.json()['id']}")
    assert removed.status_code == 404


@pytest.mark.case("材料包保留摘录，文献撤下后仍可导出")
def test_material_pack_survives_withdraw(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA)
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    client.patch(
        f"/api/documents/{document_id}",
        json={"title": "猪只活动与呼吸道", "authors": "Li", "year": "2024"},
    )
    publish(client)
    session = client.post("/api/search-sessions").json()
    hits = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    pack = client.post("/api/packs", json={"title": "呼吸道报告", "purpose": "整理引用"}).json()
    saved = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"chunk_id": hits[0]["chunk_id"], "section": "症状"},
    )
    assert saved.status_code == 200, saved.text
    reader = add_user(client, "pack_reader", "reader")
    hidden = reader.get(f"/api/packs/{pack['id']}")
    assert hidden.status_code == 404
    client.post(f"/api/documents/{document_id}/withdraw")
    publish(client, "撤下后")
    client.patch(f"/api/documents/{document_id}", json={"title": "题名已改"})
    current = client.get(f"/api/packs/{pack['id']}").json()
    item = current["items"][0]
    assert "ALPHAMARKER" in item["excerpt"]
    assert item["authors"] == "Li"
    assert item["year"] == "2024"
    assert item["in_current_version"] is False
    assert item["title_changed"] is True
    exported = client.get(f"/api/packs/{pack['id']}/export")
    assert exported.status_code == 200
    text = exported.text
    assert "Li" in text
    assert "2024" in text
    assert "第 1 页" in text
    assert "ALPHAMARKER" in text
    assert "不在当前版本" in text
    assert "题名已改" in text
    assert str(client.app.state.settings.data_dir) not in text


@pytest.mark.case("编辑可以把文献放进专题")
def test_collection_assignment(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA)
    document_id = uploaded["document"]["id"]
    assigned = client.post(f"/api/documents/{document_id}/collections", json={"name": "呼吸道"})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["collections"] == ["呼吸道"]
    drain(client.app.state.settings)
    publish(client)
    reader = add_user(client, "topic_reader", "reader")
    visible = reader.get(f"/api/documents/{document_id}").json()
    assert visible["collections"] == ["呼吸道"]
    denied = reader.post(f"/api/documents/{document_id}/collections", json={"name": "另一个"})
    assert denied.status_code == 403


@pytest.mark.case("目录导入不自动发布")
def test_folder_import_stays_unpublished(client: TestClient, tmp_path: Path):
    setup_admin(client)
    folder = tmp_path / "incoming"
    folder.mkdir()
    (folder / "one.pdf").write_bytes(make_pdf(ALPHA))
    (folder / "notes.txt").write_text("ignore", encoding="utf-8")
    first = import_folder(folder, client.app.state.settings)
    second = import_folder(folder, client.app.state.settings)
    assert first["added"] == 1
    assert first["seen"] == 1
    assert second["duplicates"] == 1
    documents = client.get("/api/documents").json()
    assert len(documents) == 1
    assert documents[0]["status"] == "uploaded"
    assert client.get("/api/version").json()["snapshot_id"] is None
