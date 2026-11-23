from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.common import ConfirmIn, confirm
from api.security import admin_user
from shared.db import AuditLog, Collection, User, get_db

router = APIRouter(prefix="/api")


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


@router.get("/admin/users", tags=["admin"])
async def list_users(_: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    return [_user_out(u) for u in (await db.execute(select(User).order_by(User.email))).scalars()]


@router.post("/admin/users", tags=["admin"], status_code=201)
async def create_user(data: UserIn, admin: User = Depends(admin_user), db: AsyncSession = Depends(get_db)):
    user = await security.create_user(db, data.email, data.full_name, data.password, data.is_admin)
    security.audit(db, admin, "user.create", user.email, detail={"is_admin": user.is_admin})
    await db.commit()
    return _user_out(user)


@router.patch("/admin/users/{user_id}", tags=["admin"])
async def patch_user(user_id: str, data: UserPatch, admin: User = Depends(admin_user),
                     db: AsyncSession = Depends(get_db)):
    user = await security.find_user(db, user_id)
    await security.update_user(db, user, admin, full_name=data.full_name, is_admin=data.is_admin,
                           is_active=data.is_active)
    if data.password:
        await security.set_password(db, user, data.password)
    changes = {k: v for k, v in data.model_dump(exclude_none=True).items() if k != "password"}
    if data.password:
        changes["password"] = "reset"
    security.audit(db, admin, "user.update", user.email, detail=changes)
    await db.commit()
    return _user_out(user)


@router.delete("/admin/users/{user_id}", tags=["admin"], status_code=204)
async def delete_user(user_id: str, data: ConfirmIn, admin: User = Depends(admin_user),
                      db: AsyncSession = Depends(get_db)):
    """Wymaga hasła admina w body: {"password": "..."}."""
    user = await security.find_user(db, user_id)
    confirm(admin, data)
    email = user.email
    await security.delete_user(db, user, admin)
    security.audit(db, admin, "user.delete", email)
    await db.commit()


@router.get("/admin/audit-log", tags=["admin"])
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
