from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.common import ConfirmIn, confirm
from api.security import admin_user, current_user, require_collection
from shared import pipeline
from shared.db import Collection, Document, Grant, User, get_db

router = APIRouter(prefix="/api")


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class GrantIn(BaseModel):
    user: str = Field(description="id lub e-mail")
    level: str = Field(pattern="^(read|review)$")


@router.get("/collections", tags=["collections"])
async def list_collections(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    levels = await security.collection_levels(db, user)
    if not levels:
        return []
    cols = (await db.execute(select(Collection).where(Collection.id.in_(levels)).order_by(Collection.name))).scalars()
    counts: dict[str, dict] = {}
    for cid, status, n in await db.execute(select(Document.collection_id, Document.status, func.count())
                                           .where(Document.collection_id.in_(levels))
                                           .group_by(Document.collection_id, Document.status)):
        counts.setdefault(cid, {})[status] = n
    return [{"id": c.id, "name": c.name, "level": levels[c.id], "documents": counts.get(c.id, {})} for c in cols]


@router.post("/collections", tags=["collections"], status_code=201)
async def create_collection(data: NameIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    col = await security.create_collection(db, data.name)
    security.audit(db, admin, "collection.create", col.name, col.id)
    await db.commit()
    return {"id": col.id, "name": col.name}


class RenameIn(ConfirmIn):
    name: str = Field(min_length=1, max_length=255)


@router.patch("/collections/{collection_id}", tags=["collections"])
async def rename_collection(collection_id: str, data: RenameIn, admin: User = Depends(admin_user),
                            db: AsyncSession = Depends(get_db)):
    """Zmiana nazwy (wymaga hasła). Chunki są powiązane przez id, więc indeks się nie zmienia."""
    col = await require_collection(db, admin, collection_id, "review")
    confirm(admin, data)
    name, old = data.name.strip(), col.name
    if not name:
        raise HTTPException(400, "Nazwa kolekcji nie może być pusta")
    if await db.scalar(select(func.count()).select_from(Collection).where(
            Collection.name == name, Collection.id != col.id)):
        raise HTTPException(409, "Kolekcja o tej nazwie już istnieje")
    col.name = name
    security.audit(db, admin, "collection.rename", f"{old} → {name}", col.id)
    await db.commit()
    return {"id": col.id, "name": col.name}


@router.delete("/collections/{collection_id}", tags=["collections"], status_code=204)
async def delete_collection(collection_id: str, data: ConfirmIn, admin: User = Depends(admin_user),
                            db: AsyncSession = Depends(get_db)):
    """Wymaga hasła w body: {"password": "..."}. Usuwa też dokumenty, indeks i uprawnienia."""
    col = await require_collection(db, admin, collection_id, "review")
    confirm(admin, data)
    docs = await db.scalar(select(func.count()).select_from(Document).where(Document.collection_id == col.id))
    security.audit(db, admin, "collection.delete", col.name, col.id, {"documents": docs})
    await db.delete(col)  # kaskadowo: dokumenty, chunki, obrazy, uprawnienia
    await db.commit()


@router.post("/collections/{collection_id}/reindex", tags=["collections"])
async def reindex(collection_id: str, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    """Przelicza embeddingi gotowych dokumentów z zapisanych bloków (bez ponownego review)."""
    col = await require_collection(db, admin, collection_id, "review")
    docs = (await db.execute(select(Document).where(Document.collection_id == collection_id,
                                                    Document.status == "ready"))).scalars().all()
    jobs = [(d.id, pipeline.new_job(d, "embedding", "Reindeks")) for d in docs]
    security.audit(db, admin, "collection.reindex", col.name, col.id, {"documents": len(jobs)})
    await db.commit()
    for doc_id, job_id in jobs:
        pipeline.dispatch(doc_id, job_id, "embedding")
    return {"queued": [d for d, _ in jobs]}


@router.get("/collections/{collection_id}/grants", tags=["access"])
async def list_grants(collection_id: str, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    await require_collection(db, admin, collection_id, "review")
    rows = await db.execute(select(Grant.user_id, User.email, Grant.level).join(User, User.id == Grant.user_id)
                            .where(Grant.collection_id == collection_id).order_by(User.email))
    return [{"user_id": uid, "email": email, "level": level} for uid, email, level in rows]


@router.put("/collections/{collection_id}/grants", tags=["access"])
async def set_grant(collection_id: str, data: GrantIn, admin: User = Depends(admin_user),
                    db: AsyncSession = Depends(get_db)):
    col = await require_collection(db, admin, collection_id, "review")
    user = await security.find_user(db, data.user)
    await security.set_grant(db, col, user, data.level)
    security.audit(db, admin, "grant.set", f"{user.email}: {data.level}", col.id)
    await db.commit()
    return {"user_id": user.id, "email": user.email, "level": data.level}


@router.delete("/collections/{collection_id}/grants/{user_id}", tags=["access"], status_code=204)
async def revoke_grant(collection_id: str, user_id: str, admin: User = Depends(admin_user),
                       db: AsyncSession = Depends(get_db)):
    col = await require_collection(db, admin, collection_id, "review")
    user = await security.find_user(db, user_id)
    if not await security.revoke_grant(db, col, user):
        raise HTTPException(404, "Ten użytkownik nie ma dostępu do kolekcji")
    security.audit(db, admin, "grant.revoke", user.email, col.id)
    await db.commit()
