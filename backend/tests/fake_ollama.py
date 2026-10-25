"""
Atrapa Ollamy do testów: /api/embed (bag-of-words, 1024 wymiary), /api/generate (stream i bez).
Embedding oparty na słowach, więc podobieństwo kosinusowe = wspólne słowa -> retrieval da się sprawdzić.
Ustaw FAKE_OLLAMA_FAIL=1 (plik-flaga), żeby symulować awarię.
"""
import hashlib
import json
import math
import os
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
DIM = 1024
FAIL_FLAG = os.environ.get("FAKE_OLLAMA_FAIL_FLAG", "/tmp/fake_ollama_fail")
CALLS = {"embed": 0, "generate": 0, "vision": 0}


def _vec(text: str) -> list[float]:
    v = [0.0] * DIM
    for w in re.findall(r"\w+", text.lower()):
        if len(w) < 3:
            continue
        h = int(hashlib.md5(w[:6].encode()).hexdigest(), 16)   # prosty "stemming": 6 pierwszych liter
        v[h % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    if n == 1.0 and not any(v):
        v[0] = 1.0
    return [x / n for x in v]


def _failing():
    return os.path.exists(FAIL_FLAG)


@app.post("/api/embed")
async def embed(req: Request):
    if _failing():
        return JSONResponse({"error": "down"}, status_code=503)
    body = await req.json()
    inp = body["input"]
    texts = inp if isinstance(inp, list) else [inp]
    CALLS["embed"] += 1
    return {"embeddings": [_vec(t) for t in texts]}


@app.post("/api/generate")
async def generate(req: Request):
    if _failing():
        return JSONResponse({"error": "down"}, status_code=503)
    body = await req.json()
    CALLS["generate"] += 1
    if body.get("images"):
        CALLS["vision"] += 1
        return {"response": "Podpowiedź AI: wykres słupkowy przedstawiający dni urlopu w kolejnych latach "
                            "dla pracowników działu kadr, z wartościami od dwudziestu do dwudziestu sześciu.",
                "done": True}
    prompt = body.get("prompt", "")
    if not body.get("stream"):
        # generowanie pytań do chunku: "pytania" z pierwszych słów fragmentu (zależne od treści)
        fragment = prompt.split("Fragment:\n", 1)[-1].split()
        return {"response": "\n".join(" ".join(fragment[i:i + 8]) + "?" for i in (0, 8, 16)), "done": True}

    # odpowiedź RAG: echo nazw plików z kontekstu, żeby test widział, co trafiło do promptu
    files = sorted(set(re.findall(r"\[\d+\] ([^,]+),", prompt)))
    answer = f"Odpowiedź na podstawie: {', '.join(files)}."

    async def stream():
        for word in answer.split(" "):
            yield json.dumps({"response": word + " ", "done": False}) + "\n"
        yield json.dumps({"response": "", "done": True}) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.get("/calls")
async def calls():
    return CALLS
