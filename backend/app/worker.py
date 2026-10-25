import logging
import uuid

import httpx
from celery import Celery
from sqlalchemy import delete, select

from app import ingest
from app.config import settings
from app.db import Chunk, Document, DocumentImage, sync_session

log = logging.getLogger(__name__)

celery_app = Celery("firmowygpt", broker=settings.REDIS_URL)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": settings.TASK_VISIBILITY_TIMEOUT},
    task_routes={"documents.extract": {"queue": "extract"}, "documents.embed": {"queue": "embed"}},
)


class Stale(Exception):
    """Dokument usunięty albo zlecenie zastąpione nowszym."""



def new_job(doc: Document, status: str, step: str) -> str:
    doc.job_id = str(uuid.uuid4())
    doc.status, doc.step, doc.error = status, step, None
    return doc.job_id


def dispatch(doc_id: str, job_id: str, status: str) -> None:
    task = extract_document if status == "queued" else embed_document
    task.delay(doc_id, job_id)



def _load(db, doc_id: str, job_id: str, lock: bool = False) -> Document:
    q = select(Document).where(Document.id == doc_id)
    doc = db.execute(q.with_for_update() if lock else q).scalar_one_or_none()
    if doc is None or doc.job_id != job_id:
        raise Stale()
    return doc


def _update(doc_id: str, job_id: str, **fields) -> None:
    with sync_session() as db:
        doc = _load(db, doc_id, job_id, lock=True)
        for k, v in fields.items():
            setattr(doc, k, v)
        db.commit()


def _fail(doc_id: str, job_id: str, message: str) -> None:
    try:
        _update(doc_id, job_id, status="failed", error=message[:2000], step=None)
    except Stale:
        pass



@celery_app.task(bind=True, name="documents.extract")
def extract_document(self, doc_id: str, job_id: str):
    try:
        with sync_session() as db:
            doc = _load(db, doc_id, job_id, lock=True)
            if doc.status not in ("queued", "extracting"):
                return
            doc.status, doc.step = "extracting", "Start ekstrakcji..."
            db.commit()
            filename, data = doc.filename, doc.data

        blocks, images = ingest.extract(filename, data, progress=lambda s: _update(doc_id, job_id, step=s))
        suggestions = {}
        if settings.VISION_SUGGEST:
            for i, img in enumerate(images, 1):
                _update(doc_id, job_id, step=f"Podpowiedzi opisów AI: {i}/{len(images)}")
                suggestions[img.id] = ingest.vision_suggestion(img.png)

        with sync_session() as db:
            doc = _load(db, doc_id, job_id, lock=True)
            db.execute(delete(DocumentImage).where(DocumentImage.document_id == doc_id))
            db.add_all(DocumentImage(id=i.id, document_id=doc_id, page_num=i.page_num, origin=i.origin,
                                     width=i.width, height=i.height, data=i.png,
                                     ai_suggestion=suggestions.get(i.id) or None) for i in images)
            doc.blocks = blocks
            if images:
                doc.status, doc.step = "awaiting_review", f"Obrazy do opisania: {len(images)}"
                next_job = None
            else:
                next_job = new_job(doc, "embedding", "W kolejce do indeksowania")
            db.commit()
    except Stale:
        return
    except Exception as e:
        log.exception("Ekstrakcja %s nie powiodła się", doc_id)
        return _fail(doc_id, job_id, f"Ekstrakcja: {e}")

    if next_job:
        embed_document.delay(doc_id, next_job)



@celery_app.task(bind=True, name="documents.embed")
def embed_document(self, doc_id: str, job_id: str):
    try:
        with sync_session() as db:
            doc = _load(db, doc_id, job_id)
            if doc.status != "embedding" or doc.blocks is None:
                return
            images = db.execute(select(DocumentImage).where(DocumentImage.document_id == doc_id)).scalars().all()
            if any(i.status == "pending" for i in images):
                doc.status, doc.step = "awaiting_review", "Nie wszystkie obrazy są opisane"
                db.commit()
                return
            descriptions = {i.id: i.description for i in images if i.status == "approved" and i.description}
            chunks = ingest.build_chunks(doc.blocks, descriptions)
            collection_id, filename = doc.collection_id, doc.filename

        texts = [c.content for c in chunks]
        vectors: list[list[float]] = []
        batch = max(1, settings.EMBED_BATCH_SIZE)
        # Postęp zapisywany po każdej paczce / każdym chunku: "etap: gotowe X z N"
        _update(doc_id, job_id, step=f"Embedding: 0 z {len(texts)} chunków")
        for i in range(0, len(texts), batch):
            vectors.extend(ingest.embed(texts[i:i + batch]))
            _update(doc_id, job_id, step=f"Embedding: {len(vectors)} z {len(texts)} chunków")

        questions = [""] * len(chunks)
        q_vectors: list[list[float] | None] = [None] * len(chunks)
        if settings.GENERATE_QUESTIONS:
            for i, c in enumerate(chunks):
                _update(doc_id, job_id, step=f"Generowanie pytań: {i} z {len(chunks)} chunków gotowe")
                questions[i] = ingest.questions_for(c.content)
                if questions[i]:
                    q_vectors[i] = ingest.embed([questions[i]])[0]
            _update(doc_id, job_id, step=f"Generowanie pytań: {len(chunks)} z {len(chunks)} chunków gotowe, zapis")

        with sync_session() as db:
            doc = _load(db, doc_id, job_id, lock=True)
            db.execute(delete(Chunk).where(Chunk.document_id == doc_id))
            db.add_all(Chunk(collection_id=collection_id, document_id=doc_id, source_file=filename,
                             page_num=c.page_num, block_type=c.block_type, content=c.content, embedding=v,
                             questions_text=q or None, questions_embedding=qv)
                       for c, v, q, qv in zip(chunks, vectors, questions, q_vectors))
            doc.status, doc.chunk_count = "ready", len(chunks)
            q_count = sum(1 for qv in q_vectors if qv is not None)
            doc.step = f"Zaindeksowano {len(chunks)} chunków (z pytaniami: {q_count})"
            db.commit()
    except Stale:
        return
    except httpx.HTTPError as e:
        if self.request.retries < settings.TASK_MAX_RETRIES:
            delay = settings.TASK_RETRY_DELAY * 2 ** self.request.retries
            try:
                _update(doc_id, job_id, step=f"Błąd połączenia z Ollamą, ponowienie za {delay}s")
            except Stale:
                return
            raise self.retry(exc=e, countdown=delay)
        _fail(doc_id, job_id, f"Embedding: {e}")
    except Exception as e:
        log.exception("Embedding %s nie powiódł się", doc_id)
        _fail(doc_id, job_id, f"Embedding: {e}")