import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from tests.test_mvp import ALPHA, drain, publish, setup_admin, upload


@pytest.mark.case("EndNote 导出只含已发布文献，且不编造字段")
def test_endnote_export_is_published_metadata_only(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, ALPHA, "alpha.pdf")
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    client.patch(
        f"/api/documents/{document_id}",
        json={"title": "猪只活动与呼吸道", "authors": "Li, M.; Wang, Q.", "year": "2024", "tags": "猪, 活动"},
    )
    hidden = client.get("/api/export/endnote")
    assert hidden.status_code == 200
    before = ET.fromstring(hidden.text)
    assert before.find("records").findall("record") == []

    publish(client)
    second = upload(client, "A later note that is not published yet. UNPUBLISHEDPAPER stays out.", "later.pdf")
    drain(client.app.state.settings)
    exported = client.get("/api/export/endnote")
    assert exported.status_code == 200
    assert "zhnyknowappli-endnote.xml" in exported.headers["content-disposition"]
    root = ET.fromstring(exported.text)
    records = root.find("records").findall("record")
    assert len(records) == 1
    record = records[0]
    assert record.findtext("titles/title") == "猪只活动与呼吸道"
    authors = [node.text for node in record.findall("contributors/authors/author")]
    assert authors == ["Li, M.", "Wang, Q."]
    assert record.findtext("dates/year") == "2024"
    keywords = [node.text for node in record.findall("keywords/keyword")]
    assert keywords == ["猪", "活动"]
    note = record.findtext("notes/note")
    assert "没有期刊名、卷期和 DOI" in note
    assert "alpha.pdf" in note
    assert "UNPUBLISHEDPAPER" not in exported.text
    assert str(second["document"]["id"]) not in {record.findtext("rec-number")}
    assert str(client.app.state.settings.data_dir) not in exported.text
    assert "doi.org" not in exported.text.lower()
