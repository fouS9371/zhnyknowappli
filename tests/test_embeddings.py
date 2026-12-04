import struct

import pytest
from fastapi.testclient import TestClient

from app import embeddings
from app.db import connect
from tests.test_mvp import ALPHA, add_user, drain, publish, setup_admin, upload


@pytest.mark.case("换用 bge-m3 时保留旧向量并发布新版本")
def test_reembed_keeps_old_vectors(client: TestClient, monkeypatch):
    setup_admin(client)
    upload(client, ALPHA, "alpha.pdf")
    drain(client.app.state.settings)
    first = publish(client)
    conn = connect(client.app.state.settings)
    try:
        old = conn.execute(
            "SELECT id, embedding, embed_model FROM chunks WHERE active = 1"
        ).fetchone()
        old_id = old["id"]
        old_bytes = bytes(old["embedding"])
        assert old["embed_model"] == "local-ngram"
    finally:
        conn.close()
    old_session = client.post("/api/search-sessions").json()

    def fake(texts, model="local-ngram"):
        if model == embeddings.BGE:
            return [struct.pack("<4f", 0.2, 0.4, 0.6, 0.8) for _ in texts]
        return [embeddings._ngram(text) for text in texts]

    monkeypatch.setattr(embeddings, "embed_texts", fake)
    queued = client.post("/api/embeddings/rebuild", json={"model": embeddings.BGE})
    assert queued.status_code == 200, queued.text
    assert drain(client.app.state.settings) >= 1

    version = client.get("/api/version").json()
    assert version["snapshot_id"] != first["snapshot_id"]
    assert version["embedding_model"] == embeddings.BGE
    assert "bge-m3" in version["note"]

    conn = connect(client.app.state.settings)
    try:
        kept = conn.execute(
            "SELECT embedding, embed_model, active FROM chunks WHERE id = ?",
            (old_id,),
        ).fetchone()
        assert bytes(kept["embedding"]) == old_bytes
        assert kept["embed_model"] == "local-ngram"
        assert kept["active"] == 0
        fresh = conn.execute(
            "SELECT embed_model, length(embedding) AS size FROM chunks WHERE active = 1"
        ).fetchall()
        assert fresh
        assert all(row["embed_model"] == embeddings.BGE and row["size"] == 16 for row in fresh)
    finally:
        conn.close()

    old_hit = client.post(
        f"/api/search-sessions/{old_session['id']}/query",
        json={"q": "ALPHAMARKER"},
    )
    assert old_hit.status_code == 200, old_hit.text
    assert old_hit.json()["results"][0]["chunk_id"] == old_id

    new_session = client.post("/api/search-sessions").json()
    new_hit = client.post(
        f"/api/search-sessions/{new_session['id']}/query",
        json={"q": "ALPHAMARKER"},
    )
    assert new_hit.status_code == 200, new_hit.text
    body = new_hit.json()
    assert body["snapshot_id"] == version["snapshot_id"]
    assert body["results"]
    assert body["results"][0]["chunk_id"] != old_id

    editor = add_user(client, "scribe", "editor")
    denied = editor.post("/api/embeddings/rebuild", json={"model": embeddings.BGE})
    assert denied.status_code == 403
