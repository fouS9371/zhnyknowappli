import httpx
import pytest
from fastapi.testclient import TestClient

from app.catalog import profile_from_text
from app.doi import assert_public_https, extract_doi, fetch_open_pdf
from app.errors import AppError
from app.service import refresh_catalog
from tests.test_mvp import drain, make_pdf, publish, setup_admin, upload


def test_doi_comes_from_the_text_not_the_filename():
    assert extract_doi("see https://doi.org/10.1000/demo). Next") == "10.1000/demo"
    profile = profile_from_text("Swine notes without an identifier.\n", "doi-10.1000-internal.pdf")
    assert profile.doi == ""


@pytest.mark.case("正文里的 DOI 会记下，手改后不被覆盖")
def test_parsed_doi_stays_when_edited(client: TestClient):
    setup_admin(client)
    uploaded = upload(
        client,
        "https://doi.org/10.1000/demo\nSwine activity sensors for respiratory health\n",
        "notes.pdf",
    )
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    stored = client.get(f"/api/documents/{document_id}")
    assert stored.json()["doi"] == "10.1000/demo"
    assert stored.json()["file_present"] is True
    edited = client.patch(f"/api/documents/{document_id}", json={"doi": "10.9999/kept"})
    assert edited.status_code == 200
    refresh_catalog(client.app.state.settings)
    again = client.get(f"/api/documents/{document_id}")
    assert again.json()["doi"] == "10.9999/kept"
    rejected = client.patch(f"/api/documents/{document_id}", json={"doi": "不是标识"})
    assert rejected.status_code == 400


@pytest.mark.case("本机没有原文时才按 DOI 保存开放获取 PDF")
def test_missing_original_is_fetched_once(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    setup_admin(client)
    uploaded = upload(client, "https://doi.org/10.1000/demo\nSwine activity sensors\n", "notes.pdf")
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    for path in client.app.state.settings.originals_dir.glob("*.pdf"):
        path.unlink()
    missing = client.get(f"/api/documents/{document_id}")
    assert missing.json()["file_present"] is False
    calls = {"n": 0}

    def fake_fetch(*_args, **_kwargs):
        calls["n"] += 1
        return make_pdf("Open access copy of the swine note.")

    monkeypatch.setattr("app.service.fetch_open_pdf", fake_fetch)
    fetched = client.post(f"/api/documents/{document_id}/original")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["fetched"] is True
    assert fetched.json()["file_present"] is True
    assert calls["n"] == 1
    again = client.post(f"/api/documents/{document_id}/original")
    assert again.json()["fetched"] is False
    assert calls["n"] == 1


def test_publisher_html_is_not_stored():
    def handler(request: httpx.Request) -> httpx.Response:
        if "unpaywall.org" in str(request.url):
            return httpx.Response(200, json={"best_oa_location": {"url_for_pdf": ""}})
        return httpx.Response(200, content=b"<html>paywall</html>")

    def resolve(host, port, *args, **kwargs):
        del host, args, kwargs
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as http:
        with pytest.raises(AppError) as caught:
            fetch_open_pdf("10.1000/demo", email="reader@example.com", max_bytes=1000, client=http, resolve=resolve)
    assert "开放获取" in caught.value.message


def test_private_download_address_is_refused():
    def resolve(host, port, *args, **kwargs):
        del host, args, kwargs
        return [(2, 1, 6, "", ("127.0.0.1", port))]

    with pytest.raises(AppError):
        assert_public_https("https://doi.org/10.1000/demo", resolve)


@pytest.mark.case("模型密钥只保存在本机，接口不回传")
def test_settings_hide_the_api_key(client: TestClient):
    setup_admin(client)
    from tests.test_mvp import add_user

    reader = add_user(client, "guest", "reader")
    assert reader.get("/api/settings").status_code == 403
    secret = "sk-test-secret-value"
    saved = client.put(
        "/api/settings",
        json={"llm_base_url": "https://api.example.com/v1", "llm_model": "later", "llm_api_key": secret, "contact_email": "reader@example.com"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.text
    assert secret not in body
    assert saved.json()["llm_api_key_set"] is True
    assert saved.json()["llm_enabled"] is True
    assert "末四位" in saved.json()["llm_api_key_hint"]
    kept = client.put("/api/settings", json={"llm_base_url": "https://api.example.com/v1", "llm_model": "later"})
    assert kept.json()["llm_api_key_set"] is True
    cleared = client.put("/api/settings", json={"llm_api_key": ""})
    assert cleared.json()["llm_api_key_set"] is False
    assert secret not in cleared.text


@pytest.mark.case("EndNote 只写出库里已有的 DOI")
def test_endnote_includes_a_stored_doi(client: TestClient):
    setup_admin(client)
    uploaded = upload(client, "ALPHAMARKER swine activity note without a link.\n", "alpha.pdf")
    drain(client.app.state.settings)
    document_id = uploaded["document"]["id"]
    client.patch(f"/api/documents/{document_id}", json={"doi": "https://doi.org/10.1000/demo"})
    publish(client)
    exported = client.get("/api/export/endnote")
    assert exported.status_code == 200
    assert ">10.1000/demo<" in exported.text
    assert "doi.org" not in exported.text.lower()
