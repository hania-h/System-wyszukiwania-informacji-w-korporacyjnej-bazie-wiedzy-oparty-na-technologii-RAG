import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, rag, worker
from app.auth import ServiceError, admin_user, current_user, require_collection
from app.config import settings
from app.db import AsyncSessionLocal, AuditLog, Collection, Document, DocumentImage, Grant, User, get_db, init_db
from app.ingest import SUPPORTED_EXTENSIONS

logging.basicConfig(level=logging.DEBUG if settings.DEBUG else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
api = APIRouter(prefix="/api")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if len(settings.JWT_SECRET_KEY) < 32:
        raise RuntimeError("Ustaw JWT_SECRET_KEY (min. 32 znaki) w .env")
    await init_db()
    yield


app = FastAPI(title="firmowyGPT", lifespan=lifespan, redoc_url=None,
              docs_url="/api/docs" if settings.DOCS_ENABLED else None,
              openapi_url="/api/openapi.json" if settings.DOCS_ENABLED else None)
if settings.CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(ServiceError)
async def _service_error(_: Request, e: ServiceError):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=e.status, content={"detail": e.message})


class LoginIn(BaseModel):
    email: str
    password: str


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


class ConfirmIn(BaseModel):
    password: str = Field(description="hasło zalogowanego użytkownika (potwierdzenie operacji nieodwracalnej)")


def _confirm(user: User, data: ConfirmIn) -> None:
    if not auth.verify_password(data.password, user.hashed_password):
        raise HTTPException(403, "Nieprawidłowe hasło potwierdzenia")


@api.post("/auth/login", tags=["auth"])
async def login(data: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    await auth.check_login_rate(ip)
    user = (await db.execute(select(User).where(User.email == data.email.strip().lower()))).scalar_one_or_none()
    if user is None or not auth.verify_password(data.password, user.hashed_password):
        raise HTTPException(401, "Nieprawidłowy e-mail lub hasło")
    if not user.is_active:
        raise HTTPException(403, "Konto jest nieaktywne")
    user.last_login = datetime.now(timezone.utc)
    await db.commit()
    await auth.check_login_rate(ip, success=True)
    return {"access_token": auth.create_token(user), "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60}


@api.post("/auth/change-password", tags=["auth"])
async def change_password(data: PasswordIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not auth.verify_password(data.current_password, user.hashed_password):
        raise HTTPException(403, "Nieprawidłowe obecne hasło")
    await auth.set_password(db, user, data.new_password)
    await db.commit()
    return {"access_token": auth.create_token(user), "token_type": "bearer"}   # stare tokeny przestają działać


@api.get("/me", tags=["auth"])
async def me(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    levels = await auth.collection_levels(db, user)
    cols = (await db.execute(select(Collection).where(Collection.id.in_(levels)).order_by(Collection.name))).scalars()
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "is_admin": user.is_admin,
            "collections": [{"id": c.id, "name": c.name, "level": levels[c.id]} for c in cols]}



class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    collection_ids: list[str] | None = Field(default=None, description="brak = wszystkie dostępne kolekcje")


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@api.post("/ask", tags=["chat"], response_class=StreamingResponse,
          responses={200: {"content": {"text/event-stream": {}}}})
async def ask(data: AskIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """SSE: `sources` (lista źródeł), `token` (wiele razy), na końcu `done` albo `error`."""
    allowed = set(await auth.allowed_collections(db, user))
    if data.collection_ids is not None:
        if not set(data.collection_ids) <= allowed:
            raise HTTPException(403, "Brak dostępu do części wskazanych kolekcji")
        allowed = set(data.collection_ids)
    if not allowed:
        raise HTTPException(403, "Nie masz dostępu do żadnej kolekcji")
    log.info("ask user=%s q=%r", user.email, data.question[:80])

    async def stream():
        yield ": ping\n\n"
        async with AsyncSessionLocal() as sdb:   # sesja z Depends jest zamknięta w trakcie streamingu
            async for kind, payload in rag.answer(sdb, data.question, sorted(allowed)):
                if kind == "error":
                    yield _sse("error", {"message": payload})
                    return
                yield _sse(kind, {"text": payload} if kind == "token" else payload)
        yield _sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})



class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class GrantIn(BaseModel):
    user: str = Field(description="id lub e-mail")
    level: str = Field(pattern="^(read|review)$")


@api.get("/collections", tags=["collections"])
async def list_collections(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    levels = await auth.collection_levels(db, user)
    if not levels:
        return []
    cols = (await db.execute(select(Collection).where(Collection.id.in_(levels)).order_by(Collection.name))).scalars()
    counts: dict[str, dict] = {}
    for cid, status, n in await db.execute(select(Document.collection_id, Document.status, func.count())
                                           .where(Document.collection_id.in_(levels))
                                           .group_by(Document.collection_id, Document.status)):
        counts.setdefault(cid, {})[status] = n
    return [{"id": c.id, "name": c.name, "level": levels[c.id], "documents": counts.get(c.id, {})} for c in cols]


@api.post("/collections", tags=["collections"], status_code=201)
async def create_collection(data: NameIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    col = await auth.create_collection(db, data.name)
    auth.audit(db, admin, "collection.create", col.name, col.id)
    await db.commit()
    return {"id": col.id, "name": col.name}


class RenameIn(ConfirmIn):
    name: str = Field(min_length=1, max_length=255)


@api.patch("/collections/{collection_id}", tags=["collections"])
async def rename_collection(collection_id: str, data: RenameIn, admin: User = Depends(admin_user),
                            db: AsyncSession = Depends(get_db)):
    """Zmiana nazwy (wymaga hasła). Chunki są powiązane przez id, więc indeks się nie zmienia."""
    col = await require_collection(db, admin, collection_id, "review")
    _confirm(admin, data)
    name, old = data.name.strip(), col.name
    if not name:
        raise HTTPException(400, "Nazwa kolekcji nie może być pusta")
    if await db.scalar(select(func.count()).select_from(Collection).where(
            Collection.name == name, Collection.id != col.id)):
        raise HTTPException(409, "Kolekcja o tej nazwie już istnieje")
    col.name = name
    auth.audit(db, admin, "collection.rename", f"{old} → {name}", col.id)
    await db.commit()
    return {"id": col.id, "name": col.name}


@api.delete("/collections/{collection_id}", tags=["collections"], status_code=204)
async def delete_collection(collection_id: str, data: ConfirmIn, admin: User = Depends(admin_user),
                            db: AsyncSession = Depends(get_db)):
    """Wymaga hasła w body: {"password": "..."}. Usuwa też dokumenty, indeks i uprawnienia."""
    col = await require_collection(db, admin, collection_id, "review")
    _confirm(admin, data)
    docs = await db.scalar(select(func.count()).select_from(Document).where(Document.collection_id == col.id))
    auth.audit(db, admin, "collection.delete", col.name, col.id, {"documents": docs})
    await db.delete(col)  # kaskadowo: dokumenty, chunki, obrazy, uprawnienia
    await db.commit()


@api.post("/collections/{collection_id}/reindex", tags=["collections"])
async def reindex(collection_id: str, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    """Przelicza embeddingi gotowych dokumentów z zapisanych bloków (bez ponownego review)."""
    col = await require_collection(db, admin, collection_id, "review")
    docs = (await db.execute(select(Document).where(Document.collection_id == collection_id,
                                                    Document.status == "ready"))).scalars().all()
    jobs = [(d.id, worker.new_job(d, "embedding", "Reindeks")) for d in docs]
    auth.audit(db, admin, "collection.reindex", col.name, col.id, {"documents": len(jobs)})
    await db.commit()
    for doc_id, job_id in jobs:
        worker.dispatch(doc_id, job_id, "embedding")
    return {"queued": [d for d, _ in jobs]}


@api.get("/collections/{collection_id}/grants", tags=["access"])
async def list_grants(collection_id: str, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, admin, collection_id, "review")
    rows = await db.execute(select(Grant.user_id, User.email, Grant.level).join(User, User.id == Grant.user_id)
                            .where(Grant.collection_id == collection_id).order_by(User.email))
    return [{"user_id": uid, "email": email, "level": level} for uid, email, level in rows]


@api.put("/collections/{collection_id}/grants", tags=["access"])
async def set_grant(collection_id: str, data: GrantIn, admin: User = Depends(admin_user),
                    db: AsyncSession = Depends(get_db)):
    col = await require_collection(db, admin, collection_id, "review")
    user = await auth.find_user(db, data.user)
    await auth.set_grant(db, col, user, data.level)
    auth.audit(db, admin, "grant.set", f"{user.email}: {data.level}", col.id)
    await db.commit()
    return {"user_id": user.id, "email": user.email, "level": data.level}


@api.delete("/collections/{collection_id}/grants/{user_id}", tags=["access"], status_code=204)
async def revoke_grant(collection_id: str, user_id: str, admin: User = Depends(admin_user),
                       db: AsyncSession = Depends(get_db)):
    col = await require_collection(db, admin, collection_id, "review")
    user = await auth.find_user(db, user_id)
    if not await auth.revoke_grant(db, col, user):
        raise HTTPException(404, "Ten użytkownik nie ma dostępu do kolekcji")
    auth.audit(db, admin, "grant.revoke", user.email, col.id)
    await db.commit()


def _doc_out(d: Document, pending_images: int | None = None) -> dict:
    out = {"id": d.id, "collection_id": d.collection_id, "filename": d.filename, "size_bytes": d.size_bytes,
           "status": d.status, "step": d.step, "error": d.error, "chunk_count": d.chunk_count,
           "created_at": d.created_at, "updated_at": d.updated_at}
    if pending_images is not None:
        out["pending_images"] = pending_images
    return out


async def _document(db: AsyncSession, user: User, doc_id: str, need: str) -> Document:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Dokument nie istnieje")
    await require_collection(db, user, doc.collection_id, need)
    return doc


async def _pending_images(db: AsyncSession, doc_id: str) -> int:
    return await db.scalar(select(func.count()).select_from(DocumentImage).where(
        DocumentImage.document_id == doc_id, DocumentImage.status == "pending"))


@api.get("/collections/{collection_id}/documents", tags=["documents"])
async def list_documents(collection_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, user, collection_id, "read")
    pending = (select(func.count()).select_from(DocumentImage)
               .where(DocumentImage.document_id == Document.id, DocumentImage.status == "pending").scalar_subquery())
    rows = await db.execute(select(Document, pending).where(Document.collection_id == collection_id)
                            .order_by(Document.created_at.desc()))
    return [_doc_out(d, p) for d, p in rows]


@api.post("/collections/{collection_id}/documents", tags=["documents"], status_code=201)
async def upload(collection_id: str, files: list[UploadFile] = File(...), user: User = Depends(current_user),
                 db: AsyncSession = Depends(get_db)):
    """Wiele plików naraz. Plik o nazwie dokumentu ze statusem `failed` zastępuje go (`replaced`);
    pliki z innym błędem trafiają do `rejected`, reszta do kolejki."""
    col = await require_collection(db, user, collection_id, "review")
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    created, rejected, replaced, jobs = [], [], [], []
    for f in files:
        name = os.path.basename((f.filename or "").replace("\\", "/")).strip()[:255]
        if os.path.splitext(name)[1].lower() not in SUPPORTED_EXTENSIONS:
            rejected.append({"filename": f.filename, "reason": "Nieobsługiwany format"})
            continue
        data = await f.read(limit + 1)
        if len(data) > limit:
            rejected.append({"filename": name, "reason": f"Plik większy niż {settings.MAX_UPLOAD_MB} MB"})
            continue
        existing = (await db.execute(select(Document).where(
            Document.collection_id == collection_id, Document.filename == name).with_for_update())).scalar_one_or_none()
        if existing is not None:
            if existing.status != "failed":
                rejected.append({"filename": name, "reason": "Dokument o tej nazwie już jest w kolekcji"})
                continue
            await db.delete(existing)      # nieudany dokument: nowy plik zajmuje jego miejsce
            await db.flush()
            replaced.append(name)
        doc = Document(collection_id=collection_id, filename=name, size_bytes=len(data), data=data,
                       uploaded_by=user.id)
        jobs.append((doc, worker.new_job(doc, "queued", "W kolejce")))
        db.add(doc)
        created.append(doc)
        auth.audit(db, user, "document.upload", name, col.id, {"replaced": True} if name in replaced else None)
    await db.commit()
    for doc, job_id in jobs:
        worker.dispatch(doc.id, job_id, "queued")
    return {"created": [_doc_out(d) for d in created], "rejected": rejected, "replaced": replaced}


@api.get("/documents/{document_id}", tags=["documents"])
async def get_document(document_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await _document(db, user, document_id, "read")
    return _doc_out(doc, await _pending_images(db, doc.id))


@api.delete("/documents/{document_id}", tags=["documents"], status_code=204)
async def delete_document(document_id: str, data: ConfirmIn, user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)):
    """Wymaga hasła w body: {"password": "..."}. Usuwa dokument z chunkami i obrazami.
    Działa też w trakcie przetwarzania (= zatrzymanie): worker kończy bieżący krok bez zapisu."""
    doc = await _document(db, user, document_id, "review")
    _confirm(user, data)
    await db.execute(select(Document.id).where(Document.id == doc.id).with_for_update())
    auth.audit(db, user, "document.delete", doc.filename, doc.collection_id, {"status": doc.status})
    await db.delete(doc)
    await db.commit()


@api.post("/documents/{document_id}/retry", tags=["documents"])
async def retry(document_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Wznawia nieudane przetwarzanie od właściwego etapu (po ekstrakcji: bez ponownego review)."""
    doc = await _document(db, user, document_id, "review")
    if doc.status not in ("failed", "queued"):
        raise HTTPException(409, f"Ponowienie możliwe tylko dla statusu failed/queued (jest: {doc.status})")
    has_blocks = await db.scalar(select(Document.blocks.isnot(None)).where(Document.id == doc.id))
    if not has_blocks:
        status, step = "queued", "W kolejce"
    elif await _pending_images(db, doc.id):
        status, step = "awaiting_review", "Obrazy do opisania"
    else:
        status, step = "embedding", "W kolejce do indeksowania"
    job_id = worker.new_job(doc, status, step)
    auth.audit(db, user, "document.retry", doc.filename, doc.collection_id)
    await db.commit()
    if status != "awaiting_review":
        worker.dispatch(doc.id, job_id, status)
    return _doc_out(doc)


REVIEWABLE = ("awaiting_review", "ready", "failed")


class ReviewIn(BaseModel):
    description: str | None = Field(default=None, max_length=20000)
    skip: bool = False


class ReviewItemIn(ReviewIn):
    image_id: str


class ReviewBatchIn(BaseModel):
    items: list[ReviewItemIn] = Field(min_length=1, max_length=500)


def _image_out(img: DocumentImage, doc: Document) -> dict:
    return {"id": img.id, "document_id": doc.id, "filename": doc.filename, "page_num": img.page_num,
            "origin": img.origin, "width": img.width, "height": img.height, "status": img.status,
            "ai_suggestion": img.ai_suggestion, "description": img.description}


async def _image(db: AsyncSession, user: User, image_id: str) -> tuple[DocumentImage, Document]:
    img = await db.get(DocumentImage, image_id)
    if img is None:
        raise HTTPException(404, "Obraz nie istnieje")
    return img, await _document(db, user, img.document_id, "review")


def _check_review(data: ReviewIn, doc: Document) -> str:
    if doc.status not in REVIEWABLE:
        raise HTTPException(409, f"„{doc.filename}” jest w trakcie przetwarzania ({doc.status}), spróbuj za chwilę")
    description = (data.description or "").strip()
    if not data.skip and not description:
        raise HTTPException(400, f"Podaj opis albo pomiń obraz („{doc.filename}”)")
    return description


def _apply_review(db: AsyncSession, img: DocumentImage, doc: Document, user: User,
                  data: ReviewIn, description: str) -> bool:
    """Zapisuje opis lub pominięcie; zwraca True, jeśli coś się zmieniło."""
    new_state = ("skipped", None) if data.skip else ("approved", description)
    changed = (img.status, img.description) != new_state
    img.status, img.description = new_state
    img.reviewed_by, img.reviewed_at = user.id, datetime.now(timezone.utc)
    auth.audit(db, user, "image.skip" if data.skip else "image.approve",
               f"{doc.filename}, str. {img.page_num}", doc.collection_id)
    return changed


async def _start_embedding_if_ready(db: AsyncSession, doc: Document, changed: bool) -> str | None:
    """Po review: gdy dokument nie ma już obrazów do opisania, zleca embedding (zwraca job_id)."""
    if await _pending_images(db, doc.id):
        return None
    # Blokada wiersza: przy równoległych review dokładnie jedno żądanie uruchomi indeksowanie.
    await db.refresh(doc, with_for_update=True)
    if doc.status == "awaiting_review" or (changed and doc.status in ("ready", "failed")):
        return worker.new_job(doc, "embedding", "W kolejce do indeksowania")
    return None


@api.get("/collections/{collection_id}/review", tags=["review"])
async def review_queue(collection_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, user, collection_id, "review")
    rows = await db.execute(
        select(DocumentImage, Document).join(Document, Document.id == DocumentImage.document_id)
        .where(Document.collection_id == collection_id, Document.status == "awaiting_review",
               DocumentImage.status == "pending")
        .order_by(Document.created_at, DocumentImage.page_num))
    return [_image_out(img, doc) for img, doc in rows]


@api.post("/collections/{collection_id}/review", tags=["review"])
async def review_batch(collection_id: str, data: ReviewBatchIn, user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    """Zbiorcze zatwierdzenie: {"items": [{"image_id": "...", "description": "..."} | {"image_id": "...", "skip": true}]}.
    Wszystko albo nic: przy błędzie w którymkolwiek obrazie nic nie jest zapisywane."""
    await require_collection(db, user, collection_id, "review")
    ids = [i.image_id for i in data.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "Ten sam obraz występuje kilka razy")
    rows = (await db.execute(select(DocumentImage, Document).join(Document, Document.id == DocumentImage.document_id)
                             .where(DocumentImage.id.in_(ids), Document.collection_id == collection_id))).all()
    found = {img.id: (img, doc) for img, doc in rows}
    if missing := [i for i in ids if i not in found]:
        raise HTTPException(404, f"Obrazy nie istnieją w tej kolekcji: {', '.join(missing)}")
    checked = [(item, *found[item.image_id], _check_review(item, found[item.image_id][1])) for item in data.items]

    docs: dict[str, tuple[Document, bool]] = {}
    for item, img, doc, description in checked:
        changed = _apply_review(db, img, doc, user, item, description)
        docs[doc.id] = (doc, docs.get(doc.id, (doc, False))[1] or changed)
    await db.flush()
    jobs = [(doc.id, job) for doc, changed in docs.values()
            if (job := await _start_embedding_if_ready(db, doc, changed))]
    await db.commit()
    for doc_id, job_id in jobs:
        worker.dispatch(doc_id, job_id, "embedding")
    return {"updated": len(checked), "documents": [
        {"id": doc.id, "filename": doc.filename, "status": doc.status,
         "pending_images": await _pending_images(db, doc.id)} for doc, _ in docs.values()]}


@api.get("/images/{image_id}/file", tags=["review"])
async def image_file(image_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await _image(db, user, image_id)
    data = await db.scalar(select(DocumentImage.data).where(DocumentImage.id == image_id))
    return Response(content=data, media_type="image/png")


@api.post("/images/{image_id}", tags=["review"])
async def review_image(image_id: str, data: ReviewIn, user: User = Depends(current_user),
                       db: AsyncSession = Depends(get_db)):
    """Zatwierdza opis albo pomija jeden obraz. Po ostatnim obrazie dokument sam idzie do indeksowania.
    Zmiana opisu w gotowym dokumencie przelicza tylko ten dokument."""
    img, doc = await _image(db, user, image_id)
    description = _check_review(data, doc)
    changed = _apply_review(db, img, doc, user, data, description)
    await db.flush()
    job_id = await _start_embedding_if_ready(db, doc, changed)
    await db.commit()
    if job_id:
        worker.dispatch(doc.id, job_id, "embedding")
    return {"image": _image_out(img, doc), "document_status": doc.status,
            "pending_images": await _pending_images(db, doc.id)}



class UserIn(BaseModel):
    email: str
    full_name: str = ""
    password: str
    is_admin: bool = False


class UserPatch(BaseModel):
    full_name: str | None = None
    is_admin: bool | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, description="reset hasła; unieważnia sesje użytkownika")


def _user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "is_admin": u.is_admin,
            "is_active": u.is_active, "created_at": u.created_at, "last_login": u.last_login}


@api.get("/admin/users", tags=["admin"])
async def list_users(_: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    return [_user_out(u) for u in (await db.execute(select(User).order_by(User.email))).scalars()]


@api.post("/admin/users", tags=["admin"], status_code=201)
async def create_user(data: UserIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    user = await auth.create_user(db, data.email, data.full_name, data.password, data.is_admin)
    auth.audit(db, admin, "user.create", user.email, detail={"is_admin": user.is_admin})
    await db.commit()
    return _user_out(user)


@api.patch("/admin/users/{user_id}", tags=["admin"])
async def patch_user(user_id: str, data: UserPatch, admin: User = Depends(admin_user),
                     db: AsyncSession = Depends(get_db)):
    user = await auth.find_user(db, user_id)
    await auth.update_user(db, user, admin, full_name=data.full_name, is_admin=data.is_admin,
                           is_active=data.is_active)
    if data.password:
        await auth.set_password(db, user, data.password)
    changes = {k: v for k, v in data.model_dump(exclude_none=True).items() if k != "password"}
    if data.password:
        changes["password"] = "reset"
    auth.audit(db, admin, "user.update", user.email, detail=changes)
    await db.commit()
    return _user_out(user)


@api.delete("/admin/users/{user_id}", tags=["admin"], status_code=204)
async def delete_user(user_id: str, data: ConfirmIn, admin: User = Depends(admin_user),
                      db: AsyncSession = Depends(get_db)):
    """Wymaga hasła admina w body: {"password": "..."}."""
    user = await auth.find_user(db, user_id)
    _confirm(admin, data)
    email = user.email
    await auth.delete_user(db, user, admin)
    auth.audit(db, admin, "user.delete", email)
    await db.commit()


@api.get("/admin/audit-log", tags=["admin"])
async def audit_log(limit: int = 200, collection_id: str | None = None, actor: str | None = None,
                    action: str | None = None, _: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    """Historia akcji, najnowsze pierwsze. Filtry: collection_id, actor (e-mail), action (np. document.upload)."""
    q = (select(AuditLog, Collection.name).outerjoin(Collection, Collection.id == AuditLog.collection_id)
         .order_by(AuditLog.created_at.desc()).limit(max(1, min(limit, 1000))))
    if collection_id:
        q = q.where(AuditLog.collection_id == collection_id)
    if actor:
        q = q.where(AuditLog.actor_email == actor.strip().lower())
    if action:
        q = q.where(AuditLog.action == action)
    return [{"id": a.id, "created_at": a.created_at, "actor_email": a.actor_email, "action": a.action,
             "collection_id": a.collection_id, "collection_name": name, "target": a.target, "detail": a.detail}
            for a, name in await db.execute(q)]



@api.get("/health", tags=["system"])
async def health():
    return {"status": "ok"}


app.include_router(api)


@app.get("/review", include_in_schema=False)
async def review_page():
    return FileResponse(Path(__file__).parent / "static" / "review.html", media_type="text/html")
