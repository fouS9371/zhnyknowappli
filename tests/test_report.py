import pytest
from fastapi.testclient import TestClient

from app.embeddings import embed
from app.retrieval import search_chunks
from tests.test_mvp import ALPHA, BETA, add_user, drain, publish, setup_admin, upload


@pytest.mark.case("中文提问按原句检索，不套用学科词表")
def test_chinese_query_is_not_rewritten(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA, "alpha.pdf")
    upload(client, BETA, "beta.pdf")
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    untouched = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "猪只活动"},
    )
    assert untouched.status_code == 200, untouched.text
    assert untouched.json()["expanded_terms"] == []

    found = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "hourly activity"},
    )
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["expanded_terms"] == []
    assert body["results"]
    assert "ALPHAMARKER" in body["results"][0]["excerpt"]
    assert "BETAMARKER" not in body["results"][0]["excerpt"]

    asked = client.post("/api/qa-sessions").json()
    answer = client.post(
        f"/api/qa-sessions/{asked['id']}/messages",
        json={"question": "hourly activity"},
    ).json()
    assert answer["insufficient"] is False
    assert answer["expanded_terms"] == []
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
    assert "这份报告草稿只整理材料包里已经收集的摘录和已放入的内容" in text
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


@pytest.mark.case("问答摘录由人放入后报告只保留这条")
def test_qa_excerpt_is_saved_only_when_requested(client: TestClient):
    setup_admin(client)
    upload(client, ALPHA)
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    hits = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    pack = client.post("/api/packs", json={"title": "问答材料", "purpose": ""}).json()
    saved = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"chunk_id": hits[0]["chunk_id"], "section": "问答"},
    )
    assert saved.status_code == 200, saved.text
    report = client.get(f"/api/packs/{pack['id']}/report").text
    assert "## 问答" in report
    assert "ALPHAMARKER" in report
    assert "本研究首次证明" not in report


@pytest.mark.case("对不上正文的摘录不会放进材料包")
def test_pack_keeps_only_text_from_the_chunk_and_a_user_note(client: TestClient):
    setup_admin(client)
    upload(client, "https://doi.org/10.1000/example " + ALPHA)
    drain(client.app.state.settings)
    publish(client)
    session = client.post("/api/search-sessions").json()
    hits = client.post(
        f"/api/search-sessions/{session['id']}/query",
        json={"q": "ALPHAMARKER"},
    ).json()["results"]
    pack = client.post("/api/packs", json={"title": "章节笔记", "purpose": ""}).json()
    invented = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"chunk_id": hits[0]["chunk_id"], "section": "问答", "quote": "本研究首次证明活动下降"},
    )
    assert invented.status_code == 200, invented.text
    kept = invented.json()["items"][0]
    assert "本研究首次证明" not in kept["excerpt"]
    assert "ALPHAMARKER" in kept["excerpt"]
    assert not kept["excerpt"].startswith("https://")

    quoted = client.post(
        f"/api/packs/{pack['id']}/items",
        json={
            "chunk_id": hits[0]["chunk_id"],
            "section": "摘录",
            "quote": "ALPHAMARKER was recorded from hourly activity sensors",
        },
    )
    assert quoted.status_code == 200, quoted.text
    exact = quoted.json()["items"][-1]
    assert exact["excerpt"] == "ALPHAMARKER was recorded from hourly activity sensors"

    blank = client.patch(
        f"/api/packs/{pack['id']}/items/{exact['id']}",
        json={"section": "   "},
    )
    assert blank.status_code == 400
    updated = client.patch(
        f"/api/packs/{pack['id']}/items/{exact['id']}",
        json={"section": "方法", "note": "写报告时先核对此句"},
    )
    assert updated.status_code == 200, updated.text
    changed = next(item for item in updated.json()["items"] if item["id"] == exact["id"])
    assert changed["section"] == "方法"
    assert changed["note"] == "写报告时先核对此句"
    assert changed["excerpt"] == exact["excerpt"]
    report = client.get(f"/api/packs/{pack['id']}/report").text
    assert "## 方法" in report
    assert "笔记：写报告时先核对此句" in report
    assert "本研究首次证明" not in report
    other = add_user(client, "note_other", "reader")
    hidden = other.patch(
        f"/api/packs/{pack['id']}/items/{exact['id']}",
        json={"note": "别人的笔记"},
    )
    assert hidden.status_code == 404
