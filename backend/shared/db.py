import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, create_engine, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from shared.config import settings

EMBEDDING_DIM = 1024  # bge-m3
EMBED_MODEL = "bge-m3"


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # +1 = stare tokeny nieważne
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Collection(Base):
    __tablename__ = "collections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Grant(Base):
    """Dostęp użytkownika do kolekcji. read = pytania; review = też upload i opisywanie obrazów."""
    __tablename__ = "grants"

    collection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("collections.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    level: Mapped[str] = mapped_column(String(10), nullable=False)

    __table_args__ = (CheckConstraint("level IN ('read', 'review')", name="ck_grant_level"),)


# Statusy: queued -> extracting -> awaiting_review -> embedding -> ready  (lub failed)
class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    collection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="queued", index=True)
    step: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    # Bloki po ekstrakcji: zostają, więc reindeks nie wymaga ponownego review
    blocks: Mapped[list | None] = mapped_column(JSONB, deferred=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Identyfikator bieżącego zadania. Zadanie działa i zapisuje wynik tylko, jeśli jest aktualne,
    # więc zdublowane lub przestarzałe zadania (np. po ponowieniu) niczego nie nadpiszą.
    job_id: Mapped[str | None] = mapped_column(String(36))
    uploaded_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    __table_args__ = (Index("uq_document_name", "collection_id", "filename", unique=True),)


class DocumentImage(Base):
    """Obraz lub diagram do opisania przez człowieka. status: pending / approved / skipped."""
    __tablename__ = "document_images"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_num: Mapped[int | None] = mapped_column(Integer)
    origin: Mapped[str] = mapped_column(String(30), nullable=False)       # raster_embedded / vector_rasterized
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)   # PNG
    ai_suggestion: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    reviewed_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    collection_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("collections.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    source_file: Mapped[str] = mapped_column(String(255), nullable=False)
    page_num: Mapped[int | None] = mapped_column(Integer)
    block_type: Mapped[str] = mapped_column(String(30), nullable=False)    # text / table / image_description
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    questions_text: Mapped[str | None] = mapped_column(Text)
    questions_embedding: Mapped[list | None] = mapped_column(Vector(EMBEDDING_DIM))

    __table_args__ = (
        Index("ix_chunks_embedding", "embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64}, postgresql_ops={"embedding": "vector_cosine_ops"}),
        Index("ix_chunks_questions", "questions_embedding", postgresql_using="hnsw",
              postgresql_with={"m": 16, "ef_construction": 64},
              postgresql_ops={"questions_embedding": "vector_cosine_ops"}),
    )


class AuditLog(Base):
    """Kto, co i kiedy zrobił (konta, kolekcje, dostęp, dokumenty, review). Bez treści pytań z czatu.
    collection_id bez klucza obcego: wpisy zostają po usunięciu kolekcji."""
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    actor_email: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    collection_id: Mapped[str | None] = mapped_column(String(36), index=True)
    target: Mapped[str | None] = mapped_column(String(500))
    detail: Mapped[dict | None] = mapped_column(JSONB)


@lru_cache
def _async_maker() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True, echo=settings.DEBUG)
    return async_sessionmaker(engine, expire_on_commit=False)


def AsyncSessionLocal() -> AsyncSession:
    return _async_maker()()


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


@lru_cache
def _sync_maker() -> sessionmaker[Session]:
    return sessionmaker(bind=create_engine(settings.sync_database_url, pool_pre_ping=True), expire_on_commit=False)


@contextmanager
def sync_session():
    session = _sync_maker()()
    try:
        yield session
    finally:
        session.close()


async def init_db() -> None:
    async with _async_maker().kw["bind"].begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
