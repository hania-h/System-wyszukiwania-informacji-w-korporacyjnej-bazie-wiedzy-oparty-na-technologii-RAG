import logging

from sqlalchemy import delete

from shared.config import settings
from shared.db import DocumentImage, sync_session
from shared.pipeline import TASK_EXTRACT, Stale, celery_app, dispatch, error_message, fail, load, new_job, update
from worker_extract import extract

log = logging.getLogger(__name__)


@celery_app.task(bind=True, name=TASK_EXTRACT)
def extract_document(self, doc_id: str, job_id: str):
    try:
        with sync_session() as db:
            doc = load(db, doc_id, job_id, lock=True)
            if doc.status not in ("queued", "extracting"):
                return
            doc.status, doc.step = "extracting", "Start ekstrakcji..."
            db.commit()
            filename, data = doc.filename, doc.data

        blocks, images = extract.extract(filename, data, progress=lambda s: update(doc_id, job_id, step=s))
        suggestions = {}
        if settings.VISION_SUGGEST:
            for i, img in enumerate(images, 1):
                update(doc_id, job_id, step=f"Podpowiedzi opisów AI: {i}/{len(images)}")
                suggestions[img.id] = extract.vision_suggestion(img.png)

        with sync_session() as db:
            doc = load(db, doc_id, job_id, lock=True)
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
        return fail(doc_id, job_id, error_message("Ekstrakcja", e))

    if next_job:
        dispatch(doc_id, next_job, "embedding")
