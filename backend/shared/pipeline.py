import logging
import subprocess
import uuid

import httpx
from celery import Celery
from sqlalchemy import select

from shared.config import settings
from shared.db import Document, sync_session

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}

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


def error_message(stage: str, e: Exception, after_retries: bool = False) -> str:
    retried = "Automatyczne ponowienia nie powiodły się. " if after_retries else ""
    name, text = type(e).__name__, str(e).lower()
    if isinstance(e, subprocess.TimeoutExpired):
        why = "przekroczono czas konwersji pliku do PDF. Plik może być bardzo duży albo uszkodzony."
    elif str(e).startswith("Konwersja do PDF"):
        why = "nie udało się przekonwertować pliku do PDF. Sprawdź, czy plik otwiera się poprawnie w edytorze."
    elif (name in {"FileDataError", "PDFSyntaxError", "PdfminerException", "PDFPasswordIncorrect", "PSEOF"}
          or any(w in text for w in ("broken document", "password", "encrypted", "no objects found"))):
        why = "plik jest uszkodzony albo zabezpieczony hasłem i nie da się go odczytać."
    elif isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        why = f"brak połączenia z serwerem modeli. {retried}Sprawdź, czy Ollama działa, i ponów przetwarzanie."
    elif isinstance(e, httpx.TimeoutException):
        why = (f"serwer modeli nie odpowiedział w wyznaczonym czasie. {retried}"
               "Ponów przetwarzanie albo zwiększ limit czasu w konfiguracji.")
    elif isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404:
        why = "serwer modeli nie ma wymaganego modelu. Sprawdź nazwę modelu w konfiguracji albo pobierz go."
    elif isinstance(e, httpx.HTTPStatusError):
        why = f"serwer modeli zwrócił błąd (kod {e.response.status_code})."
    else:
        why = f"nieoczekiwany błąd ({name}: {str(e)[:300]})."
    return f"{stage}: {why}"


def fail(doc_id: str, job_id: str, message: str) -> None:
    try:
        update(doc_id, job_id, status="failed", error=message[:2000], step=None)
    except Stale:
        pass
