from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api import security
from api.security import current_user, token_claims
from shared.config import settings
from shared.db import Collection, User, get_db

router = APIRouter(prefix="/api")


class LoginIn(BaseModel):
    email: str
    password: str


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


@router.post("/auth/login", tags=["auth"])
async def login(data: LoginIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    await security.check_login_rate(ip)
    user = (await db.execute(select(User).where(User.email == data.email.strip().lower()))).scalar_one_or_none()
    if user is None or not security.verify_password(data.password, user.hashed_password):
        raise HTTPException(401, "Nieprawidłowy e-mail lub hasło")
    if not user.is_active:
        raise HTTPException(403, "Konto jest nieaktywne")
    user.last_login = datetime.now(timezone.utc)
    await db.commit()
    await security.check_login_rate(ip, success=True)
    return {"access_token": security.create_token(user), "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60}


@router.post("/auth/change-password", tags=["auth"])
async def change_password(data: PasswordIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    if not security.verify_password(data.current_password, user.hashed_password):
        raise HTTPException(403, "Nieprawidłowe obecne hasło")
    await security.set_password(db, user, data.new_password)
    await db.commit()
    return {"access_token": security.create_token(user), "token_type": "bearer"}   # stare tokeny przestają działać


@router.post("/auth/logout", tags=["auth"], status_code=204)
async def logout(payload: dict = Depends(token_claims), user: User = Depends(current_user)):
    """Unieważnia bieżący token; inne sesje użytkownika działają dalej."""
    await security.revoke_token(payload)


@router.get("/me", tags=["auth"])
async def me(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    levels = await security.collection_levels(db, user)
    cols = (await db.execute(select(Collection).where(Collection.id.in_(levels)).order_by(Collection.name))).scalars()
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "is_admin": user.is_admin,
            "collections": [{"id": c.id, "name": c.name, "level": levels[c.id]} for c in cols]}
