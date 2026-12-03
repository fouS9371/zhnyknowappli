import pytest
from fastapi.testclient import TestClient

from app.embeddings import embed
from app.retrieval import search_chunks
from tests.test_mvp import ALPHA, BETA, add_user, drain, publish, setup_admin, upload


@pytest.mark.case("中文问题能对上英文论文用语")
def test_chinese_query_reaches_english_paper(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA, "alpha.pdf")
    upload(client, BETA, "beta.pdf")
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    found = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "猪只活动"},
    )
    assert found.status_code == 200, found.text
    body = found.json()
    assert "swine" in body["expanded_terms"]
    assert "activity" in body["expanded_terms"]
    assert body["results"]
    assert "ALPHAMARKER" in body["results"][0]["excerpt"]
    assert "BETAMARKER" not in body["results"][0]["excerpt"]

    asked = client.post("/api/qa-sessions").json()
    answer = client.post(
        f"/api/qa-sessions/{asked['id']}/messages",
        json={"question": "猪只活动"},
    ).json()
    assert answer["insufficient"] is False
    assert "swine" in answer["expanded_terms"]
    assert "ALPHAMARKER" in answer["answer"]
    assert "不是模型撰写的综述" in answer["answer"]


@pytest.mark.case("文献列表片段排在正文之后")
def test_bibliography_chunks_rank_below_body():
    body = "Hourly activity of swine in the finishing barn fell when coughing increased."
    bibliography = (
        "Smith et al. 2019. Swine activity sensors. https://doi.org/10.1000/a. "
        "Jones et al. 2020. Activity of swine. https://doi.org/10.1000/b. "
        "Lee et al. 2021. Swine barns. https://doi.org/10.1000/c. "
        "Kim et al. 2022. Activity monitoring. https://doi.org/10.1000/d."
    )
    hits = search_chunks(
        [
            _chunk(1, bibliography),
            _chunk(2, body),
        ],
        "swine activity",
    )
    assert hits
    assert hits[0]["chunk_id"] == 2
    assert "finishing barn" in hits[0]["excerpt"]


def _chunk(chunk_id: int, text: str) -> dict:
    return {
        "id": chunk_id,
        "document_id": 1,
        "title": "样例",
        "authors": "",
        "year": "",
        "page_start": 1,
        "page_end": 1,
        "section": "",
        "is_reference": 0,
        "text": text,
        "embedding": embed(text),
    }


@pytest.mark.case("报告草稿只汇编材料包摘录")
def test_report_draft_uses_only_saved_excerpts(client: TestClient):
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
    empty = client.post("/api/packs", json={"title": "空包", "purpose": ""}).json()
    blank = client.get(f"/api/packs/{empty['id']}/report")
    assert blank.status_code == 200
    assert "还没有摘录" in blank.text
    assert "本研究首次证明" not in blank.text

    pack = client.post("/api/packs", json={"title": "活动量草稿", "purpose": "整理引用"}).json()
    saved = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"chunk_id": hits[0]["chunk_id"], "section": "活动"},
    )
    assert saved.status_code == 200, saved.text
    report = client.get(f"/api/packs/{pack['id']}/report")
    assert report.status_code == 200
    text = report.text
    assert "这份报告草稿只整理材料包里已经收集的原文摘录" in text
    assert "ALPHAMARKER" in text
    assert "Li" in text
    assert "2024" in text
    assert "第 1 页" in text
    assert "## 参考文献" in text
    assert "本研究首次证明" not in text
    assert str(client.app.state.settings.data_dir) not in text
    other = add_user(client, "report_other", "reader")
    hidden = other.get(f"/api/packs/{pack['id']}/report")
    assert hidden.status_code == 404
