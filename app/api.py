from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from app.errors import AppError
from app.preferences import embedding_choice, llm_target, read_preferences, save_preferences
from app.service import (
    ask_question,
    create_user,
    current_version,
    document_file,
    get_document,
    list_chunks,
    list_documents,
    list_jobs,
    list_snapshots,
    list_users,
    ensure_local_owner,
    login,
    logout,
    open_qa_session,
    open_search_session,
    publish,
    queue_reembed,
    query_search_session,
    retry_document,
    rollback,
    set_user_disabled,
    setup_admin,
    setup_status,
    extract_understanding,
    fetch_document_original,
    update_document,
    update_pack_item,
    upload_pdf,
    user_from_token,
    withdraw_document,
    add_pack_item,
    assign_collection,
    create_note,
    create_pack,
    delete_note,
    export_endnote,
    export_pack,
    render_report,
    get_pack,
    list_collections,
    list_notes,
    list_packs,
)

COOKIE = "zhny_session"
router = APIRouter(prefix="/api")


def settings_of(request: Request):
    return request.app.state.settings


def current_actor(request: Request) -> dict:
    settings = settings_of(request)
    if not settings.auth_required:
        return ensure_local_owner(settings)
    return user_from_token(settings, request.cookies.get(COOKIE))


def _json_error(exc: AppError) -> JSONResponse:
    return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)


class Credentials(BaseModel):
    username: str
    password: str


class NewUser(BaseModel):
    username: str
    password: str
    role: str


class UserState(BaseModel):
    disabled: bool


class DocumentPatch(BaseModel):
    title: str | None = None
    authors: str | None = None
    year: str | None = None
    tags: str | None = None
    origin: str | None = None
    doi: str | None = None


class PreferencesBody(BaseModel):
    llm_base_url: str = ""
    llm_model: str = ""
    contact_email: str = ""
    llm_api_key: str | None = None


class PublishBody(BaseModel):
    base_snapshot_id: int | None = None
    note: str = ""


class ReembedBody(BaseModel):
    model: str = "BAAI/bge-m3"


class RollbackBody(BaseModel):
    snapshot_id: int
    base_snapshot_id: int | None = None


class SearchBody(BaseModel):
    q: str = ""
    include_references: bool = False
    limit: int = Field(default=8, ge=1, le=30)


class QuestionBody(BaseModel):
    question: str


class NoteBody(BaseModel):
    body: str


class PackBody(BaseModel):
    title: str
    purpose: str = ""


class PackItemBody(BaseModel):
    chunk_id: int | None = None
    document_id: int | None = None
    kind: str | None = None
    section: str = "摘录"
    quote: str = ""


class PackItemPatch(BaseModel):
    section: str | None = None
    note: str | None = None


class CollectionBody(BaseModel):
    name: str


def _session_cookie(response: JSONResponse, token: str) -> JSONResponse:
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=14 * 24 * 3600,
        path="/",
    )
    return response


@router.get("/health")
def health() -> dict:
    return {"ok": True}


@router.get("/meta")
def meta(request: Request) -> dict:
    settings = settings_of(request)
    version = current_version(settings)
    return {
        "embedding_model": embedding_choice(settings),
        "llm_enabled": llm_target(settings) is not None,
        "auth_required": settings.auth_required,
        "snapshot_id": version["snapshot_id"],
        "published_at": version["published_at"],
        "note": version.get("note") or "",
    }


@router.get("/setup")
def get_setup(request: Request) -> dict:
    return setup_status(settings_of(request))


@router.post("/setup")
def post_setup(body: Credentials, request: Request):
    try:
        user = setup_admin(settings_of(request), body.username, body.password)
        user, token = login(settings_of(request), body.username, body.password)
    except AppError as exc:
        return _json_error(exc)
    return _session_cookie(JSONResponse(user), token)


@router.post("/login")
def post_login(body: Credentials, request: Request):
    try:
        user, token = login(settings_of(request), body.username, body.password)
    except AppError as exc:
        return _json_error(exc)
    return _session_cookie(JSONResponse(user), token)


@router.post("/logout")
def post_logout(request: Request):
    logout(settings_of(request), request.cookies.get(COOKIE))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path="/")
    return response


@router.get("/me")
def me(actor: dict = Depends(current_actor)) -> dict:
    return actor


@router.get("/users")
def get_users(request: Request, actor: dict = Depends(current_actor)):
    try:
        return list_users(settings_of(request), actor)
    except AppError as exc:
        return _json_error(exc)


@router.post("/users")
def post_users(body: NewUser, request: Request, actor: dict = Depends(current_actor)):
    try:
        return create_user(settings_of(request), actor, body.username, body.password, body.role)
    except AppError as exc:
        return _json_error(exc)


@router.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserState, request: Request, actor: dict = Depends(current_actor)):
    try:
        return set_user_disabled(settings_of(request), actor, user_id, body.disabled)
    except AppError as exc:
        return _json_error(exc)


@router.get("/documents")
def get_documents(request: Request, actor: dict = Depends(current_actor)):
    return list_documents(settings_of(request), actor)


@router.post("/documents")
async def post_document(
    request: Request,
    file: UploadFile = File(...),
    actor: dict = Depends(current_actor),
):
    data = await file.read()
    try:
        return upload_pdf(settings_of(request), actor, file.filename or "document.pdf", data)
    except AppError as exc:
        return _json_error(exc)


@router.get("/documents/{document_id}")
def get_one(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return get_document(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.patch("/documents/{document_id}")
def patch_document(
    document_id: int,
    body: DocumentPatch,
    request: Request,
    actor: dict = Depends(current_actor),
):
    fields = body.model_dump(exclude_unset=True)
    try:
        return update_document(settings_of(request), actor, document_id, fields)
    except AppError as exc:
        return _json_error(exc)


@router.post("/documents/{document_id}/withdraw")
def post_withdraw(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return withdraw_document(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.post("/documents/{document_id}/original")
def post_original(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return fetch_document_original(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.post("/documents/{document_id}/understand")
def post_understand(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return extract_understanding(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.get("/settings")
def get_settings(request: Request, actor: dict = Depends(current_actor)):
    try:
        return read_preferences(settings_of(request), actor)
    except AppError as exc:
        return _json_error(exc)


@router.put("/settings")
def put_settings(body: PreferencesBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return save_preferences(settings_of(request), actor, body.model_dump(exclude_unset=True))
    except AppError as exc:
        return _json_error(exc)


@router.post("/documents/{document_id}/retry")
def post_retry(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return retry_document(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.get("/documents/{document_id}/chunks")
def get_chunks(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return list_chunks(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.get("/documents/{document_id}/file")
def get_file(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        path, filename = document_file(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)
    return FileResponse(path, media_type="application/pdf", filename=filename, content_disposition_type="inline")


@router.get("/jobs")
def get_jobs(request: Request, actor: dict = Depends(current_actor)):
    try:
        return list_jobs(settings_of(request), actor)
    except AppError as exc:
        return _json_error(exc)


@router.get("/version")
def get_version(request: Request, actor: dict = Depends(current_actor)):
    settings = settings_of(request)
    body = current_version(settings)
    body["llm_enabled"] = llm_target(settings) is not None
    return body


@router.get("/snapshots")
def get_snapshots(request: Request, actor: dict = Depends(current_actor)):
    try:
        return list_snapshots(settings_of(request), actor)
    except AppError as exc:
        return _json_error(exc)


@router.post("/publish")
def post_publish(body: PublishBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return publish(settings_of(request), actor, body.base_snapshot_id, body.note)
    except AppError as exc:
        return _json_error(exc)


@router.post("/embeddings/rebuild")
def post_rebuild(body: ReembedBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return queue_reembed(settings_of(request), actor, body.model)
    except AppError as exc:
        return _json_error(exc)


@router.post("/rollback")
def post_rollback(body: RollbackBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return rollback(settings_of(request), actor, body.snapshot_id, body.base_snapshot_id)
    except AppError as exc:
        return _json_error(exc)


@router.post("/search-sessions")
def post_search_session(request: Request, actor: dict = Depends(current_actor)):
    return open_search_session(settings_of(request), actor)


@router.post("/search-sessions/{session_id}/query")
def post_query(
    session_id: str,
    body: SearchBody,
    request: Request,
    actor: dict = Depends(current_actor),
):
    try:
        return query_search_session(
            settings_of(request),
            actor,
            session_id,
            body.q,
            body.include_references,
            body.limit,
        )
    except AppError as exc:
        return _json_error(exc)


@router.post("/qa-sessions")
def post_qa_session(request: Request, actor: dict = Depends(current_actor)):
    return open_qa_session(settings_of(request), actor)


@router.get("/documents/{document_id}/notes")
def get_notes(document_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return list_notes(settings_of(request), actor, document_id)
    except AppError as exc:
        return _json_error(exc)


@router.post("/documents/{document_id}/notes")
def post_note(document_id: int, body: NoteBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return create_note(settings_of(request), actor, document_id, body.body)
    except AppError as exc:
        return _json_error(exc)


@router.delete("/notes/{note_id}")
def remove_note(note_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return delete_note(settings_of(request), actor, note_id)
    except AppError as exc:
        return _json_error(exc)


@router.get("/export/endnote")
def download_endnote(request: Request, actor: dict = Depends(current_actor)):
    text = export_endnote(settings_of(request), actor)
    return Response(
        content=text,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="zhnyknowappli-endnote.xml"'},
    )


@router.get("/packs")
def get_packs(request: Request, actor: dict = Depends(current_actor)):
    return list_packs(settings_of(request), actor)


@router.post("/packs")
def post_pack(body: PackBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return create_pack(settings_of(request), actor, body.title, body.purpose)
    except AppError as exc:
        return _json_error(exc)


@router.get("/packs/{pack_id}")
def one_pack(pack_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        return get_pack(settings_of(request), actor, pack_id)
    except AppError as exc:
        return _json_error(exc)


@router.post("/packs/{pack_id}/items")
def post_pack_item(pack_id: int, body: PackItemBody, request: Request, actor: dict = Depends(current_actor)):
    try:
        return add_pack_item(
            settings_of(request),
            actor,
            pack_id,
            body.chunk_id,
            body.section,
            body.document_id,
            body.kind,
            body.quote,
        )
    except AppError as exc:
        return _json_error(exc)


@router.patch("/packs/{pack_id}/items/{item_id}")
def patch_pack_item(
    pack_id: int,
    item_id: int,
    body: PackItemPatch,
    request: Request,
    actor: dict = Depends(current_actor),
):
    try:
        return update_pack_item(
            settings_of(request),
            actor,
            pack_id,
            item_id,
            body.model_dump(exclude_unset=True),
        )
    except AppError as exc:
        return _json_error(exc)


@router.get("/packs/{pack_id}/export")
def download_pack(pack_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        text = export_pack(settings_of(request), actor, pack_id)
    except AppError as exc:
        return _json_error(exc)
    return Response(content=text, media_type="text/markdown; charset=utf-8")


@router.get("/packs/{pack_id}/report")
def download_report(pack_id: int, request: Request, actor: dict = Depends(current_actor)):
    try:
        text = render_report(settings_of(request), actor, pack_id)
    except AppError as exc:
        return _json_error(exc)
    return Response(content=text, media_type="text/markdown; charset=utf-8")


@router.get("/collections")
def get_collections(request: Request, actor: dict = Depends(current_actor)):
    return list_collections(settings_of(request), actor)


@router.post("/documents/{document_id}/collections")
def post_collection(
    document_id: int,
    body: CollectionBody,
    request: Request,
    actor: dict = Depends(current_actor),
):
    try:
        return assign_collection(settings_of(request), actor, document_id, body.name)
    except AppError as exc:
        return _json_error(exc)


@router.post("/qa-sessions/{session_id}/messages")
def post_question(
    session_id: str,
    body: QuestionBody,
    request: Request,
    actor: dict = Depends(current_actor),
):
    try:
        return ask_question(settings_of(request), actor, session_id, body.question)
    except AppError as exc:
        return _json_error(exc)

