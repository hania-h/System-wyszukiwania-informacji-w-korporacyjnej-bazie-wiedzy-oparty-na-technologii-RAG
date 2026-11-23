import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import auth, chat, collections, documents, review, users
from api.security import ServiceError
from shared.config import settings
from shared.db import init_db

logging.basicConfig(level=logging.DEBUG if settings.DEBUG else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if len(settings.JWT_SECRET_KEY) < 32:
        raise RuntimeError("Ustaw JWT_SECRET_KEY (min. 32 znaki) w .env")
    await init_db()
    yield


app = FastAPI(title="firmowyGPT", lifespan=lifespan, redoc_url=None,
              docs_url="/api/docs" if settings.DOCS_ENABLED else None,
              openapi_url="/api/openapi.json" if settings.DOCS_ENABLED else None)

if settings.CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=settings.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(ServiceError)
async def _service_error(_: Request, e: ServiceError):
    return JSONResponse(status_code=e.status, content={"detail": e.message})


@app.get("/api/health", tags=["system"])
async def health():
    return {"status": "ok"}


for module in (auth, chat, collections, documents, review, users):
    app.include_router(module.router)
