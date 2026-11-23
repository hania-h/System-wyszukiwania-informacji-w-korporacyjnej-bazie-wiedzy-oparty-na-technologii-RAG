from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.security import require_collection
from shared.db import Document, DocumentImage, User


class ConfirmIn(BaseModel):
    password: str = Field(description="hasło zalogowanego użytkownika (potwierdzenie operacji nieodwracalnej)")


def confirm(user: User, data: ConfirmIn) -> None:
    if not security.verify_password(data.password, user.hashed_password):
        raise HTTPException(403, "Nieprawidłowe hasło potwierdzenia")


def doc_out(d: Document, pending_images: int | None = None) -> dict:
    out = {"id": d.id, "collection_id": d.collection_id, "filename": d.filename, "size_bytes": d.size_bytes,
           "status": d.status, "step": d.step, "error": d.error, "chunk_count": d.chunk_count,
           "created_at": d.created_at, "updated_at": d.updated_at}
    if pending_images is not None:
        out["pending_images"] = pending_images
    return out


async def load_document(db: AsyncSession, user: User, doc_id: str, need: str) -> Document:
    doc = await db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Dokument nie istnieje")
    await require_collection(db, user, doc.collection_id, need)
    return doc


async def pending_images(db: AsyncSession, doc_id: str) -> int:
    return await db.scalar(select(func.count()).select_from(DocumentImage).where(
        DocumentImage.document_id == doc_id, DocumentImage.status == "pending"))
