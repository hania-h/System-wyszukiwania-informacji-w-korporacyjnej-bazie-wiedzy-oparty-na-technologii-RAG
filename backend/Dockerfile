# Każda usługa ma własny obraz: część wspólna (shared/) + kod tylko tej usługi.
# Budowanie jednej usługi: docker build --target api|worker-extract|worker-embed ./backend

# Część wspólna: konfiguracja, model danych, kontrakt kolejki, klient Ollamy, prompty
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PROMPTS_DIR=/app/prompts
WORKDIR /app
COPY requirements-base.txt .
RUN pip install --no-cache-dir -r requirements-base.txt
COPY shared/ ./shared/
COPY prompts/ ./prompts/

# Usługa API: FastAPI, uwierzytelnianie, wyszukiwanie z rerankerem, modele odpowiedzi, CLI
FROM base AS api
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY requirements-api.txt .
RUN pip install --no-cache-dir -r requirements-api.txt
COPY api/ ./api/
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

# Worker ekstrakcji: LibreOffice (.docx, .xlsx -> PDF) i biblioteki PDF
FROM base AS worker-extract
RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-extract.txt .
RUN pip install --no-cache-dir -r requirements-extract.txt
COPY worker_extract/ ./worker_extract/
CMD ["celery", "-A", "worker_extract.tasks.celery_app", "worker", "-Q", "extract", "--concurrency=1", "--loglevel=info"]

# Worker indeksowania: podział na fragmenty, embeddingi i pytania (liczy Ollama)
FROM base AS worker-embed
COPY worker_embed/ ./worker_embed/
CMD ["celery", "-A", "worker_embed.tasks.celery_app", "worker", "-Q", "embed", "--concurrency=1", "--loglevel=info"]
