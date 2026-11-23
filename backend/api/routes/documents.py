import os

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.common import ConfirmIn, confirm, doc_out, load_document, pending_images
from api.security import current_user, require_collection
from shared import pipeline
from shared.config import settings
from shared.db import Document, DocumentImage, User, get_db
from shared.pipeline import SUPPORTED_EXTENSIONS

router = APIRouter(prefix="/api")


@router.get("/collections/{collection_id}/documents", tags=["documents"])
async def list_documents(collection_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, user, collection_id, "read")
    pending = (select(func.count()).select_from(DocumentImage)
               .where(DocumentImage.document_id == Document.id, DocumentImage.status == "pending").scalar_subquery())
    rows = await db.execute(select(Document, pending).where(Document.collection_id == collection_id)
                            .order_by(Document.created_at.desc()))
    return [doc_out(d, p) for d, p in rows]


@router.post("/collections/{collection_id}/documents", tags=["documents"], status_code=201)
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
        jobs.append((doc, pipeline.new_job(doc, "queued", "W kolejce")))
        db.add(doc)
        created.append(doc)
        security.audit(db, user, "document.upload", name, col.id, {"replaced": True} if name in replaced else None)
    await db.commit()
    for doc, job_id in jobs:
        pipeline.dispatch(doc.id, job_id, "queued")
    return {"created": [doc_out(d) for d in created], "rejected": rejected, "replaced": replaced}


@router.get("/documents/{document_id}", tags=["documents"])
async def get_document(document_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    doc = await load_document(db, user, document_id, "read")
    return doc_out(doc, await pending_images(db, doc.id))


@router.delete("/documents/{document_id}", tags=["documents"], status_code=204)
async def delete_document(document_id: str, data: ConfirmIn, user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)):
    """Wymaga hasła w body: {"password": "..."}. Usuwa dokument z chunkami i obrazami.
    Działa też w trakcie przetwarzania (= zatrzymanie): worker kończy bieżący krok bez zapisu."""
    doc = await load_document(db, user, document_id, "review")
    confirm(user, data)
    await db.execute(select(Document.id).where(Document.id == doc.id).with_for_update())
    security.audit(db, user, "document.delete", doc.filename, doc.collection_id, {"status": doc.status})
    await db.delete(doc)
    await db.commit()


@router.post("/documents/{document_id}/retry", tags=["documents"])
async def retry(document_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """Wznawia nieudane przetwarzanie od właściwego etapu (po ekstrakcji: bez ponownego review)."""
    doc = await load_document(db, user, document_id, "review")
    if doc.status not in ("failed", "queued"):
        raise HTTPException(409, f"Ponowienie możliwe tylko dla statusu failed/queued (jest: {doc.status})")
    has_blocks = await db.scalar(select(Document.blocks.isnot(None)).where(Document.id == doc.id))
    if not has_blocks:
        status, step = "queued", "W kolejce"
    elif await pending_images(db, doc.id):
        status, step = "awaiting_review", "Obrazy do opisania"
    else:
        status, step = "embedding", "W kolejce do indeksowania"
    job_id = pipeline.new_job(doc, status, step)
    security.audit(db, user, "document.retry", doc.filename, doc.collection_id)
    await db.commit()
    if status != "awaiting_review":
        pipeline.dispatch(doc.id, job_id, status)
    return doc_out(doc)
