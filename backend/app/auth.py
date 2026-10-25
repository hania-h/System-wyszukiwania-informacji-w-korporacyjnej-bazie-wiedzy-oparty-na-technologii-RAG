"""
Uwierzytelnianie, kontrola dostępu (ACL) i operacje na kontach.

ACL w jednym miejscu:
- admin ma poziom "review" we wszystkich kolekcjach,
- user ma to, co daje mu tabela grants (read lub review).
Retrieval dostaje listę z allowed_collections() i filtruje po niej w SQL.

Operacje na kontach (create_user, set_grant...) wołają i API admina, i CLI.
Nie robią commita: robi go wywołujący.
"""
import logging
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import Collection, Grant, User, get_db

log = logging.getLogger(__name__)
LEVELS = {"read": 1, "review": 2}


class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


# --------------------------------------------------------------------------- hasła i tokeny

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str | None) -> bool:
    try:
        return bool(hashed) and bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


def create_token(user: User) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": user.id, "ver": user.token_version, "iat": now,
               "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)}
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm="HS256")


_bearer = HTTPBearer(auto_error=False)
_UNAUTHORIZED = HTTPException(401, "Nieprawidłowy lub wygasły token", headers={"WWW-Authenticate": "Bearer"})


async def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                       db: AsyncSession = Depends(get_db)) -> User:
    if creds is None:
        raise _UNAUTHORIZED
    try:
        payload = jwt.decode(creds.credentials, settings.JWT_SECRET_KEY, algorithms=["HS256"])
        user = await db.get(User, payload["sub"])
    except (jwt.PyJWTError, KeyError):
        raise _UNAUTHORIZED
    if user is None or user.token_version != payload.get("ver"):
        raise _UNAUTHORIZED
    if not user.is_active:
        raise HTTPException(403, "Konto jest nieaktywne")
    return user


async def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Wymagane uprawnienia administratora")
    return user


async def check_login_rate(ip: str, success: bool = False) -> None:
    """Limit prób logowania per IP w Redisie. Gdy Redis nie działa, nie blokuje logowania."""
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url(settings.REDIS_URL)
        key = f"login_attempts:{ip}"
        try:
            if success:
                await r.delete(key)
                return
            attempts = await r.incr(key)
            if attempts == 1:
                await r.expire(key, settings.LOGIN_WINDOW_SECONDS)
        finally:
            await r.aclose()
    except Exception as e:
        log.warning("Limit logowań niedostępny: %s", e)
        return
    if attempts > settings.LOGIN_MAX_ATTEMPTS:
        raise HTTPException(429, "Za dużo prób logowania. Spróbuj ponownie później.")


# --------------------------------------------------------------------------- ACL

async def collection_levels(db: AsyncSession, user: User) -> dict[str, str]:
    """{collection_id: 'read' | 'review'} dla kolekcji dostępnych dla użytkownika."""
    if user.is_admin:
        return {cid: "review" for cid in (await db.execute(select(Collection.id))).scalars()}
    rows = await db.execute(select(Grant.collection_id, Grant.level).where(Grant.user_id == user.id))
    return dict(rows.all())


async def allowed_collections(db: AsyncSession, user: User) -> list[str]:
    return list(await collection_levels(db, user))


async def require_collection(db: AsyncSession, user: User, collection_id: str, need: str) -> Collection:
    """404 gdy kolekcja nie istnieje lub brak dostępu; 403 gdy poziom za niski."""
    collection = await db.get(Collection, collection_id)
    level = (await collection_levels(db, user)).get(collection_id) if collection else None
    if level is None:
        raise HTTPException(404, "Kolekcja nie istnieje")
    if LEVELS[level] < LEVELS[need]:
        raise HTTPException(403, "Brak uprawnień do tej operacji w tej kolekcji")
    return collection


# --------------------------------------------------------------------------- konta i uprawnienia

async def find_user(db: AsyncSession, id_or_email: str) -> User:
    user = await db.get(User, id_or_email) or (await db.execute(
        select(User).where(User.email == id_or_email.strip().lower()))).scalar_one_or_none()
    if user is None:
        raise ServiceError(404, f"Użytkownik nie istnieje: {id_or_email}")
    return user


async def find_collection(db: AsyncSession, id_or_name: str) -> Collection:
    col = await db.get(Collection, id_or_name) or (await db.execute(
        select(Collection).where(Collection.name == id_or_name))).scalar_one_or_none()
    if col is None:
        raise ServiceError(404, f"Kolekcja nie istnieje: {id_or_name}")
    return col


def _check_password(password: str) -> None:
    if len(password) < settings.MIN_PASSWORD_LENGTH:
        raise ServiceError(400, f"Hasło musi mieć co najmniej {settings.MIN_PASSWORD_LENGTH} znaków")


async def create_user(db: AsyncSession, email: str, full_name: str, password: str, is_admin: bool = False) -> User:
    email = email.strip().lower()
    if "@" not in email:
        raise ServiceError(400, "Nieprawidłowy adres e-mail")
    if await db.scalar(select(func.count()).select_from(User).where(User.email == email)):
        raise ServiceError(409, "Konto z tym adresem już istnieje")
    _check_password(password)
    user = User(email=email, full_name=full_name.strip() or email, hashed_password=hash_password(password),
                is_admin=is_admin, is_active=True, token_version=0)
    db.add(user)
    await db.flush()
    return user


async def set_password(db: AsyncSession, user: User, password: str) -> None:
    _check_password(password)
    user.hashed_password = hash_password(password)
    user.token_version += 1


async def update_user(db: AsyncSession, user: User, actor: User | None = None, *, full_name: str | None = None,
                      is_admin: bool | None = None, is_active: bool | None = None) -> None:
    if full_name is not None:
        user.full_name = full_name
    losing_admin = (is_admin is False and user.is_admin) or (is_active is False and user.is_admin)
    if actor and actor.id == user.id and (is_admin is False or is_active is False):
        raise ServiceError(400, "Nie możesz odebrać uprawnień ani dezaktywować własnego konta")
    if losing_admin:
        await _ensure_other_admin(db, user)
    if is_admin is not None:
        user.is_admin = is_admin
    if is_active is not None:
        user.is_active = is_active


async def delete_user(db: AsyncSession, user: User, actor: User | None = None) -> None:
    if actor and actor.id == user.id:
        raise ServiceError(400, "Nie możesz usunąć własnego konta")
    if user.is_admin:
        await _ensure_other_admin(db, user)
    await db.delete(user)


async def _ensure_other_admin(db: AsyncSession, user: User) -> None:
    others = await db.scalar(select(func.count()).select_from(User).where(
        User.is_admin.is_(True), User.is_active.is_(True), User.id != user.id))
    if not others:
        raise ServiceError(400, "To ostatni aktywny administrator")


async def create_collection(db: AsyncSession, name: str) -> Collection:
    name = name.strip()
    if not name:
        raise ServiceError(400, "Nazwa kolekcji nie może być pusta")
    if await db.scalar(select(func.count()).select_from(Collection).where(Collection.name == name)):
        raise ServiceError(409, "Kolekcja o tej nazwie już istnieje")
    col = Collection(name=name)
    db.add(col)
    await db.flush()
    return col


async def set_grant(db: AsyncSession, col: Collection, user: User, level: str) -> None:
    if level not in LEVELS:
        raise ServiceError(400, "Poziom musi być: read albo review")
    grant = await db.get(Grant, (col.id, user.id))
    if grant:
        grant.level = level
    else:
        db.add(Grant(collection_id=col.id, user_id=user.id, level=level))
    await db.flush()


async def revoke_grant(db: AsyncSession, col: Collection, user: User) -> bool:
    result = await db.execute(delete(Grant).where(Grant.collection_id == col.id, Grant.user_id == user.id))
    return result.rowcount > 0
