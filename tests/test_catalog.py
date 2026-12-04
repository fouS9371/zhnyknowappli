import pytest
from fastapi.testclient import TestClient

from app.catalog import profile_from_text
from tests.test_mvp import drain, setup_admin, upload


def test_profile_reads_keywords_and_skips_the_doi_line():
    text = """
https://doi.org/10.1000/demo
Academic Editor: Dana Example
Swine activity sensors for respiratory health
Keywords:
swine
activity
respiratory
Abstract
The barn study recorded hourly movement.
"""
    profile = profile_from_text(text, "notes.pdf")
    assert profile.title.startswith("Swine activity")
    assert "doi" not in profile.title.lower()
    assert profile.category == ""
    assert profile.kind == "论文"
    assert profile.direction == ""
    assert profile.keywords[:3] == ["swine", "activity", "respiratory"]
    assert profile.doi == "10.1000/demo"


def test_review_filename_confirmed_by_the_paper_text():
    text = "https://doi.org/10.1000/demo\nA review of swine housing systems and welfare\n"
    profile = profile_from_text(text, "9-A review of swine housing systems and welfare.pdf")
    assert profile.kind == "综述"
    assert profile.category == ""
    assert profile.title.startswith("A review of swine housing")


@pytest.mark.case("解析后按正文写入材料和关键词，不猜测学科")
def test_parsed_document_keeps_catalog_fields(client: TestClient):
    setup_admin(client)
    text = (
        "Swine activity sensors for respiratory health. "
        "Keywords: swine, activity, respiratory. "
        "ALPHAMARKER hourly activity in the barn."
    )
    uploaded = upload(client, text, "swine-activity.pdf")
    drain(client.app.state.settings)
    document = client.get(f"/api/documents/{uploaded['document']['id']}").json()
    assert document["category"] == ""
    assert document["direction"] == ""
    assert document["kind"] == "论文"
    assert "activity" in document["keywords"]
    assert "doi.org" not in document["title"]
