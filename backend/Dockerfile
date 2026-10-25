# Jeden obraz dla API i workerów (różni się tylko komendą).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-calc libreoffice-impress \
 && rm -rf /var/lib/apt/lists/*

# Torch w wersji CPU (reranker działa na CPU): obraz mniejszy o kilka GB.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY prompts/ ./prompts/
ENV PROMPTS_DIR=/app/prompts

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
