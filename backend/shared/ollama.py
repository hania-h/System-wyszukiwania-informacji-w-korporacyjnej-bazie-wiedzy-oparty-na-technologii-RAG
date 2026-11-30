import base64

import httpx

from shared.config import settings
from shared.db import EMBED_MODEL


def embed(texts: list[str]) -> list[list[float]]:
    resp = httpx.post(f"{settings.OLLAMA_URL}/api/embed", timeout=settings.EMBED_TIMEOUT, json={
        "model": EMBED_MODEL, "input": texts, "keep_alive": settings.OLLAMA_KEEP_ALIVE})
    resp.raise_for_status()
    return resp.json()["embeddings"]


def generate(model: str, prompt: str, num_predict: int, timeout: float, images: list[bytes] | None = None) -> str:
    body = {"model": model, "prompt": prompt, "stream": False,
            "options": {"temperature": 0.1, "num_predict": num_predict}}
    if images:
        body["images"] = [base64.b64encode(i).decode() for i in images]
    resp = httpx.post(f"{settings.OLLAMA_URL}/api/generate", json=body, timeout=timeout)
    resp.raise_for_status()
    return resp.json().get("response", "").strip()
