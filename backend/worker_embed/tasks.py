import logging

import httpx
from sqlalchemy import delete, select

from shared import ollama
from shared.config import settings
from shared.db import Chunk, DocumentImage, sync_session
from shared.pipeline import TASK_EMBED, Stale, celery_app, fail, load, update
from worker_embed import chunking
from worker_embed.questions import questions_for

log = logging.getLogger(__name__)


@celery_app.task(bind=True, name=TASK_EMBED)
def embed_document(self, doc_id: str, job_id: str):
    try:
        with sync_session() as db:
            doc = load(db, doc_id, job_id)
            if doc.status != "embedding" or doc.blocks is None:
                return
            images = db.execute(select(DocumentImage).where(DocumentImage.document_id == doc_id)).scalars().all()
            if any(i.status == "pending" for i in images):
                doc.status, doc.step = "awaiting_review", "Nie wszystkie obrazy są opisane"
                db.commit()
                return
            descriptions = {i.id: i.description for i in images if i.status == "approved" and i.description}
            chunks = chunking.build_chunks(doc.blocks, descriptions)
            collection_id, filename = doc.collection_id, doc.filename

        texts = [c.content for c in chunks]
        vectors: list[list[float]] = []
        batch = max(1, settings.EMBED_BATCH_SIZE)
        # Postęp zapisywany po każdej paczce / każdym chunku: "etap: gotowe X z N"
        update(doc_id, job_id, step=f"Embedding: 0 z {len(texts)} chunków")
        for i in range(0, len(texts), batch):
            vectors.extend(ollama.embed(texts[i:i + batch]))
            update(doc_id, job_id, step=f"Embedding: {len(vectors)} z {len(texts)} chunków")

        questions = [""] * len(chunks)
        q_vectors: list[list[float] | None] = [None] * len(chunks)
        if settings.GENERATE_QUESTIONS:
            for i, c in enumerate(chunks):
                update(doc_id, job_id, step=f"Generowanie pytań: {i} z {len(chunks)} chunków gotowe")
                questions[i] = questions_for(c.content)
                if questions[i]:
                    q_vectors[i] = ollama.embed([questions[i]])[0]
            update(doc_id, job_id, step=f"Generowanie pytań: {len(chunks)} z {len(chunks)} chunków gotowe, zapis")

        with sync_session() as db:
            doc = load(db, doc_id, job_id, lock=True)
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
                update(doc_id, job_id, step=f"Błąd połączenia z Ollamą, ponowienie za {delay}s")
            except Stale:
                return
            raise self.retry(exc=e, countdown=delay)
        fail(doc_id, job_id, f"Embedding: {e}")
    except Exception as e:
        log.exception("Embedding %s nie powiódł się", doc_id)
        fail(doc_id, job_id, f"Embedding: {e}")
