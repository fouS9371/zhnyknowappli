import pytest
from fastapi.testclient import TestClient

from app.service import refresh_catalog
from tests.test_mvp import ALPHA, add_user, drain, setup_admin, upload


@pytest.mark.case("来源只由人指定，不从文件名猜测")
def test_origin_is_manual_and_not_guessed(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA, "internal-swine-notes.pdf")
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    fresh = client.get(f"/api/documents/{document_id}").json()
    assert fresh["origin"] == ""
    listed = client.get("/api/documents").json()
    assert listed[0]["origin"] == ""

    saved = client.patch(f"/api/documents/{document_id}", json={"origin": "内部"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["origin"] == "internal"
    again = client.patch(f"/api/documents/{document_id}", json={"origin": "external"})
    assert again.json()["origin"] == "external"
    cleared = client.patch(f"/api/documents/{document_id}", json={"origin": "未标注"})
    assert cleared.json()["origin"] == ""

    rejected = client.patch(f"/api/documents/{document_id}", json={"origin": "公开"})
    assert rejected.status_code == 400
    assert rejected.json()["error"] == "invalid_input"

    reader = add_user(client, "origin_reader", "reader")
    hidden = reader.patch(f"/api/documents/{document_id}", json={"origin": "internal"})
    assert hidden.status_code == 403

    client.patch(f"/api/documents/{document_id}", json={"origin": "内部"})
    refresh_catalog(client.app.state.settings)
    kept = client.get(f"/api/documents/{document_id}").json()
    assert kept["origin"] == "internal"
    assert "internal-swine" not in kept["title"]
