import logging
import uuid

from celery import Celery
from sqlalchemy import select

from shared.config import settings
from shared.db import Document, sync_session

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}

# Kontrakt kolejki: usługi znają tylko nazwy zadań, nie ich kod.
TASK_EXTRACT = "documents.extract"
TASK_EMBED = "documents.embed"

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
    task_routes={TASK_EXTRACT: {"queue": "extract"}, TASK_EMBED: {"queue": "embed"}},
)


class Stale(Exception):
    """Dokument usunięty albo zlecenie zastąpione nowszym."""


def new_job(doc: Document, status: str, step: str) -> str:
    doc.job_id = str(uuid.uuid4())
    doc.status, doc.step, doc.error = status, step, None
    return doc.job_id


def dispatch(doc_id: str, job_id: str, status: str) -> None:
    """Zleca zadanie po nazwie: zlecający nie importuje kodu workera."""
    celery_app.send_task(TASK_EXTRACT if status == "queued" else TASK_EMBED, args=[doc_id, job_id])


def load(db, doc_id: str, job_id: str, lock: bool = False) -> Document:
    q = select(Document).where(Document.id == doc_id)
    doc = db.execute(q.with_for_update() if lock else q).scalar_one_or_none()
    if doc is None or doc.job_id != job_id:
        raise Stale()
    return doc


def update(doc_id: str, job_id: str, **fields) -> None:
    with sync_session() as db:
        doc = load(db, doc_id, job_id, lock=True)
        for k, v in fields.items():
            setattr(doc, k, v)
        db.commit()


def fail(doc_id: str, job_id: str, message: str) -> None:
    try:
        update(doc_id, job_id, status="failed", error=message[:2000], step=None)
    except Stale:
        pass
