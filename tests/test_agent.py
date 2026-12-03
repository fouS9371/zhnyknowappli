import json

import pytest
from fastapi.testclient import TestClient

from app.agent import parse_decision, plan_searches
from app.embeddings import MODEL, embed
from tests.test_mvp import setup_admin


def _settings():
    return type("Settings", (), {"embedding_model": "local-ngram"})()


def _chunks():
    text = "ALPHAMARKER was recorded from hourly activity sensors in the finishing barn."
    return [
        {
            "id": 7,
            "document_id": 3,
            "title": "Swine notes",
            "authors": "",
            "year": "2024",
            "page_start": 2,
            "page_end": 2,
            "section": "",
            "is_reference": False,
            "text": text,
            "embedding": embed(text, MODEL),
        }
    ]


@pytest.mark.case("空白或过长的问题不会检索")
def test_blank_and_long_questions_are_refused(client: TestClient):
    setup_admin(client)
    session = client.post("/api/qa-sessions").json()
    path = f"/api/qa-sessions/{session['id']}/messages"
    blank = client.post(path, json={"question": "  。。  "})
    assert blank.status_code == 400
    assert blank.json()["message"] == "请写下要查的内容"
    oversized = client.post(path, json={"question": "猪" * 2001})
    assert oversized.status_code == 400
    assert "2000" in oversized.json()["message"]


def test_unknown_agent_actions_are_rejected():
    assert parse_decision('{"action":"finish"}')["action"] == "finish"
    assert parse_decision('{"findings":[]}')["action"] == "finish"
    assert parse_decision('{"action":"search","query":"  pig cough  "}')["query"] == "pig cough"
    long = parse_decision('{"action":"search","query":"' + ("pig " * 80) + '"}')
    assert len(long["query"]) == 120
    with pytest.raises(ValueError):
        parse_decision('{"action":"search","query":"   "}')
    with pytest.raises(ValueError):
        parse_decision('{"action":"browse","url":"https://example.test/path"}')


def test_fifth_search_is_not_executed(monkeypatch: pytest.MonkeyPatch):
    calls = {"n": 0}

    def always_search(_settings, _prompt: str) -> str:
        calls["n"] += 1
        return json.dumps({"action": "search", "query": f"activity term {calls['n']}"})

    monkeypatch.setattr("app.llm.complete", always_search)
    traces, _hits, _terms = plan_searches(_settings(), "hourly activity", _chunks())
    queries = [step["query"] for step in traces]
    assert len(traces) == 4
    assert calls["n"] == 3
    assert "activity term 3" in queries
    assert "activity term 4" not in queries


def test_read_cannot_open_chunks_outside_the_search(monkeypatch: pytest.MonkeyPatch):
    prompts: list[str] = []

    def read_then_finish(_settings, prompt: str) -> str:
        prompts.append(prompt)
        if len(prompts) == 1:
            return json.dumps({"action": "read", "chunk_ids": [999, 7]})
        return json.dumps({"action": "finish"})

    monkeypatch.setattr("app.llm.complete", read_then_finish)
    traces, _hits, _terms = plan_searches(_settings(), "ALPHAMARKER hourly activity", _chunks())
    assert len(traces) == 1
    assert "不在这次检索结果里" in prompts[1]
    assert "hourly activity sensors" in prompts[1]
    assert "data/" not in prompts[1]
    assert "http://" not in prompts[1]
