import json

import pytest
from fastapi.testclient import TestClient

from app.llm import mine_findings
from app.retrieval import passage_window
from tests.test_mvp import ALPHA, drain, publish, setup_admin, upload


_PASSAGE = "Coughing and fever were associated with reduced movement during hourly activity."


def _hit(**extra):
    hit = {
        "chunk_id": 7,
        "document_id": 1,
        "title": "Swine notes",
        "authors": "",
        "year": "2024",
        "page_start": 2,
        "page_end": 2,
        "section": "",
        "is_reference": False,
        "score": 0.8,
        "excerpt": "activity fell",
        "text": _PASSAGE,
    }
    hit.update(extra)
    return hit


def test_unknown_chunk_ids_are_dropped():
    raw = json.dumps(
        {
            "findings": [
                {
                    "claim": "片段7记载，活动量下降和发热一起出现。",
                    "chunk_ids": [7, 99],
                    "evidence": "Coughing and fever were associated with reduced movement",
                },
                {"claim": "这条没有依据。", "chunk_ids": [404], "evidence": "not in the passage at all"},
            ]
        }
    )
    mined = mine_findings(raw, [_hit()])
    assert mined["insufficient"] is False
    assert len(mined["findings"]) == 1
    assert mined["findings"][0]["chunk_ids"] == [7]
    assert "片段" not in mined["findings"][0]["claim"]
    assert mined["findings"][0]["claim"].startswith("活动量下降")
    assert [item["chunk_id"] for item in mined["citations"]] == [7]
    assert "reduced movement" in mined["citations"][0]["excerpt"]
    assert "99" not in mined["answer"]


def test_ungrounded_numbers_duplicates_and_bad_shape_are_rejected():
    raw = json.dumps(
        {
            "findings": [
                {
                    "claim": "活动量下降，p < 0.002。",
                    "chunk_ids": [7],
                    "evidence": "Coughing and fever were associated with reduced movement",
                },
                {
                    "claim": "发热和活动量下降一起出现。",
                    "chunk_ids": [7],
                    "evidence": "Coughing and fever were associated with reduced movement",
                },
                {
                    "claim": "发热和活动量下降一起出现。",
                    "chunk_ids": [7],
                    "evidence": "Coughing and fever were associated with reduced movement",
                },
            ]
        }
    )
    mined = mine_findings(raw, [_hit()])
    assert [item["claim"] for item in mined["findings"]] == ["发热和活动量下降一起出现"]
    with pytest.raises(ValueError):
        mine_findings(json.dumps({"findings": {"claim": "坏的"}}), [_hit()])


def test_passage_window_keeps_the_matching_sentence():
    text = ("intro " * 200) + "Coughing marked respiratory disease in swine." + (" tail " * 40)
    window = passage_window(text, ["respiratory"], limit=90)
    assert "respiratory disease" in window
    assert not window.startswith("intro intro")


def test_reference_lists_skip_the_model(monkeypatch: pytest.MonkeyPatch):
    from app.service import _answer_from_hits

    def fail_if_called(_settings, _prompt):
        raise AssertionError("reference list should not be mined")

    monkeypatch.setattr("app.service.configured", lambda _settings: True)
    monkeypatch.setattr("app.llm.complete", fail_if_called)
    bibliography = (
        "Smith et al. 2019 doi.org/10.1000/a. Jones et al. 2020 https://example.test. "
        "Lee et al. 2021 doi:10.1000/b. Chen et al. 2022 doi.org/10.1000/c."
    )
    hit = _hit(excerpt=bibliography[:80], text=bibliography, is_reference=False, keyword=True)
    answered = _answer_from_hits(None, "activity", [hit], [{"id": 7, "text": bibliography}])
    assert answered["mode"] == "excerpt"
    assert answered["findings"] == []


@pytest.mark.case("配了模型时只保留检索得到的知识点")
def test_answer_uses_mined_findings_and_falls_back(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    setup_admin(client)
    upload(client, ALPHA)
    drain(client.app.state.settings)
    publish(client)
    client.put(
        "/api/settings",
        json={"llm_base_url": "https://api.example.com/v1", "llm_model": "fake", "llm_api_key": "sk-test-secret-value"},
    )
    session = client.post("/api/qa-sessions").json()
    assert session["mode"] == "agent"
    plans = {"n": 0}

    def fake_complete(_settings, prompt: str) -> str:
        assert "sk-test-secret-value" not in prompt
        if "evidence" not in prompt:
            plans["n"] += 1
            if plans["n"] == 1:
                return json.dumps({"action": "search", "query": "hourly activity sensors"})
            return json.dumps({"action": "finish"})
        assert "ALPHAMARKER" in prompt
        assert "evidence" in prompt
        chunk_id = int(prompt.split("片段 ", 1)[1].split()[0])
        return json.dumps(
            {
                "findings": [
                    {
                        "claim": "栏舍里的活动记录出现了 ALPHAMARKER。",
                        "chunk_ids": [chunk_id, 999],
                        "evidence": "ALPHAMARKER was recorded from hourly activity sensors",
                    },
                    {
                        "claim": "活动量下降的显著性是 p < 0.99。",
                        "chunk_ids": [chunk_id],
                        "evidence": "ALPHAMARKER was recorded from hourly activity sensors",
                    },
                ]
            }
        )

    monkeypatch.setattr("app.llm.complete", fake_complete)
    answered = client.post(
        f"/api/qa-sessions/{session['id']}/messages",
        json={"question": "ALPHAMARKER hourly activity"},
    ).json()
    assert answered["mode"] == "agent"
    assert [step["query"] for step in answered["searches"]] == [
        "ALPHAMARKER hourly activity",
        "hourly activity sensors",
    ]
    assert answered["insufficient"] is False
    assert answered["findings"][0]["claim"].startswith("栏舍")
    assert answered["findings"][0]["chunk_ids"] == [answered["citations"][0]["chunk_id"]]
    assert 999 not in answered["findings"][0]["chunk_ids"]
    assert len(answered["findings"]) == 1
    assert "0.99" not in json.dumps(answered["findings"])
    assert "hourly activity" in answered["citations"][0]["excerpt"]
    assert client.get("/api/meta").json()["llm_enabled"] is True
    assert client.get("/api/version").json()["llm_enabled"] is True
    assert "sk-test-secret-value" not in json.dumps(answered)

    def broken(_settings, _prompt: str) -> str:
        raise RuntimeError("model http 401: invalid key sk-test-secret-value")

    monkeypatch.setattr("app.llm.complete", broken)
    fallback = client.post(
        f"/api/qa-sessions/{session['id']}/messages",
        json={"question": "ALPHAMARKER hourly activity"},
    ).json()
    assert fallback["mode"] == "excerpt"
    assert "原文摘录" in fallback["answer"]
    assert "sk-test-secret-value" not in json.dumps(fallback)
