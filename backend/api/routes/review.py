from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.common import load_document, pending_images
from api.security import current_user, require_collection
from shared import pipeline
from shared.db import Document, DocumentImage, User, get_db

router = APIRouter(prefix="/api")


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
    return img, await load_document(db, user, img.document_id, "review")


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
    security.audit(db, user, "image.skip" if data.skip else "image.approve",
               f"{doc.filename}, str. {img.page_num}", doc.collection_id)
    return changed


async def _start_embedding_if_ready(db: AsyncSession, doc: Document, changed: bool) -> str | None:
    """Po review: gdy dokument nie ma już obrazów do opisania, zleca embedding (zwraca job_id)."""
    if await pending_images(db, doc.id):
        return None
    # Blokada wiersza: przy równoległych review dokładnie jedno żądanie uruchomi indeksowanie.
    await db.refresh(doc, with_for_update=True)
    if doc.status == "awaiting_review" or (changed and doc.status in ("ready", "failed")):
        return pipeline.new_job(doc, "embedding", "W kolejce do indeksowania")
    return None


@router.get("/collections/{collection_id}/review", tags=["review"])
async def review_queue(collection_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, user, collection_id, "review")
    rows = await db.execute(
        select(DocumentImage, Document).join(Document, Document.id == DocumentImage.document_id)
        .where(Document.collection_id == collection_id, Document.status == "awaiting_review",
               DocumentImage.status == "pending")
        .order_by(Document.created_at, DocumentImage.page_num))
    return [_image_out(img, doc) for img, doc in rows]


@router.post("/collections/{collection_id}/review", tags=["review"])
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
        pipeline.dispatch(doc_id, job_id, "embedding")
    return {"updated": len(checked), "documents": [
        {"id": doc.id, "filename": doc.filename, "status": doc.status,
         "pending_images": await pending_images(db, doc.id)} for doc, _ in docs.values()]}


@router.get("/images/{image_id}/file", tags=["review"])
async def image_file(image_id: str, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await _image(db, user, image_id)
    data = await db.scalar(select(DocumentImage.data).where(DocumentImage.id == image_id))
    return Response(content=data, media_type="image/png")


@router.post("/images/{image_id}", tags=["review"])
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
        pipeline.dispatch(doc.id, job_id, "embedding")
    return {"image": _image_out(img, doc), "document_status": doc.status,
            "pending_images": await pending_images(db, doc.id)}
