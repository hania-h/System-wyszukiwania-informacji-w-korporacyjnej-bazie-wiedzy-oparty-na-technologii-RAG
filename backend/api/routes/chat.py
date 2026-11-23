import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from api import rag, security
from api.security import current_user
from shared.db import AsyncSessionLocal, User, get_db

log = logging.getLogger("api")

router = APIRouter(prefix="/api")


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    collection_ids: list[str] | None = Field(default=None, description="brak = wszystkie dostępne kolekcje")


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/ask", tags=["chat"], response_class=StreamingResponse,
          responses={200: {"content": {"text/event-stream": {}}}})
async def ask(data: AskIn, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    """SSE: `sources` (lista źródeł), `token` (wiele razy), na końcu `done` albo `error`."""
    allowed = set(await security.allowed_collections(db, user))
    if data.collection_ids is not None:
        if not set(data.collection_ids) <= allowed:
            raise HTTPException(403, "Brak dostępu do części wskazanych kolekcji")
        allowed = set(data.collection_ids)
    if not allowed:
        raise HTTPException(403, "Nie masz dostępu do żadnej kolekcji")
    log.info("ask user=%s len=%d", user.email, len(data.question))

    async def stream():
        yield ": ping\n\n"
        async with AsyncSessionLocal() as sdb:   # sesja z Depends jest zamknięta w trakcie streamingu
            async for kind, payload in rag.answer(sdb, data.question, sorted(allowed)):
                if kind == "error":
                    yield _sse("error", {"message": payload})
                    return
                yield _sse(kind, {"text": payload} if kind == "token" else payload)
        yield _sse("done", {})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})
