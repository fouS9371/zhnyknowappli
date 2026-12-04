import json

import pytest
from fastapi.testclient import TestClient

from app.service import finish_parse
from tests.test_mvp import ALPHA, add_user, process, publish, setup_admin, upload


@pytest.mark.case("没配模型时不编造文献内容")
def test_unconfigured_understanding_stays_blank(client: TestClient):
    setup_admin(client)
    document = upload(client, ALPHA)["document"]
    process(client)
    response = client.post(f"/api/documents/{document['id']}/understand")
    assert response.status_code == 503
    assert response.json()["error"] == "model_unavailable"
    stored = client.get(f"/api/documents/{document['id']}").json()
    assert stored["understanding"] == []
    assert stored["understanding_checked"] is False


@pytest.mark.case("对不上正文的内容不会留下，原文片段不改")
def test_ungrounded_understanding_is_dropped_and_chunks_stay(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    setup_admin(client)
    document = upload(client, ALPHA)["document"]
    process(client)
    client.put(
        "/api/settings",
        json={"llm_base_url": "https://api.example.com/v1", "llm_model": "fake", "llm_api_key": "sk-test-secret-value"},
    )
    before = client.get(f"/api/documents/{document['id']}/chunks").json()

    def fake_complete(_settings, prompt: str) -> str:
        assert "sk-test-secret-value" not in prompt
        assert "ALPHAMARKER" in prompt
        return json.dumps(
            {
                "items": [
                    {
                        "kind": "question",
                        "text": "栏舍里的活动记录出现了 ALPHAMARKER。",
                        "evidence": "ALPHAMARKER was recorded from hourly activity sensors",
                    },
                    {
                        "kind": "result",
                        "text": "活动下降的比例达到 99%。",
                        "evidence": "ALPHAMARKER was recorded from hourly activity sensors",
                    },
                    {
                        "kind": "claim",
                        "text": "论文写了库外的结论。",
                        "evidence": "this sentence was never printed in the barn note",
                    },
                ]
            }
        )

    monkeypatch.setattr("app.llm.complete", fake_complete)
    extracted = client.post(f"/api/documents/{document['id']}/understand")
    assert extracted.status_code == 200, extracted.text
    body = extracted.json()
    assert [item["kind"] for item in body["understanding"]] == ["question"]
    assert body["understanding"][0]["page"] >= 1
    assert "99%" not in json.dumps(body["understanding"])
    assert body["understanding_checked"] is True

    after = client.get(f"/api/documents/{document['id']}/chunks").json()
    assert [chunk["text"] for chunk in after] == [chunk["text"] for chunk in before]
    assert "栏舍里的活动记录" not in after[0]["text"]

    reader = add_user(client, "reader-one", "reader")
    refused = reader.post(f"/api/documents/{document['id']}/understand")
    assert refused.status_code == 403

    finish_parse(client.app.state.settings, {"id": 0, "document_id": document["id"]})
    cleared = client.get(f"/api/documents/{document['id']}").json()
    assert cleared["understanding"] == []
    assert cleared["understanding_checked"] is False


@pytest.mark.case("抽出的内容要人手放入材料包，报告不另写句子")
def test_saved_understanding_stays_in_the_pack_after_reparse(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    setup_admin(client)
    document = upload(client, ALPHA)["document"]
    process(client)
    client.put(
        "/api/settings",
        json={"llm_base_url": "https://api.example.com/v1", "llm_model": "fake", "llm_api_key": "sk-test-secret-value"},
    )

    def fake_complete(_settings, prompt: str) -> str:
        assert "ALPHAMARKER" in prompt
        return json.dumps(
            {
                "items": [
                    {
                        "kind": "question",
                        "text": "栏舍里的活动记录出现了 ALPHAMARKER。",
                        "evidence": "ALPHAMARKER was recorded from hourly activity sensors",
                    }
                ]
            }
        )

    monkeypatch.setattr("app.llm.complete", fake_complete)
    extracted = client.post(f"/api/documents/{document['id']}/understand")
    assert extracted.status_code == 200, extracted.text
    pack = client.post("/api/packs", json={"title": "理解材料", "purpose": ""}).json()
    unpublished = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"document_id": document["id"], "kind": "question", "section": "研究问题"},
    )
    assert unpublished.status_code == 404

    publish(client)
    missing = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"document_id": document["id"], "kind": "method"},
    )
    assert missing.status_code == 400
    saved = client.post(
        f"/api/packs/{pack['id']}/items",
        json={"document_id": document["id"], "kind": "question", "section": "研究问题"},
    )
    assert saved.status_code == 200, saved.text
    finish_parse(client.app.state.settings, {"id": 0, "document_id": document["id"]})
    cleared = client.get(f"/api/documents/{document['id']}").json()
    assert cleared["understanding"] == []
    report = client.get(f"/api/packs/{pack['id']}/report")
    assert report.status_code == 200
    assert "栏舍里的活动记录出现了 ALPHAMARKER" in report.text
    assert "ALPHAMARKER was recorded from hourly activity sensors" in report.text
    assert "本研究首次证明" not in report.text
    assert "研究问题" in report.text
