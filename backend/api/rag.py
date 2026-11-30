import json
import logging
from typing import AsyncIterator

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from shared.config import load_prompt, settings
from shared.db import EMBED_MODEL

log = logging.getLogger(__name__)

SYSTEM_PROMPT = load_prompt("SYSTEM_PROMPT.md", "Odpowiadaj wyłącznie na podstawie kontekstu. Odpowiadaj po polsku.")
NO_ANSWER = "Nie znalazłem pasujących informacji w dokumentach."

_SQL = """
    SELECT ch.id, ch.source_file, ch.page_num, ch.block_type, ch.content, ch.collection_id,
           c.name AS collection_name, 1 - (ch.{col} <=> CAST(:emb AS vector)) AS score
    FROM chunks ch JOIN collections c ON c.id = ch.collection_id
    WHERE ch.collection_id = ANY(:cids) {extra}
    ORDER BY ch.{col} <=> CAST(:emb AS vector)
    LIMIT :k
"""
SQL_BY_TEXT = text(_SQL.format(col="embedding", extra=""))
SQL_BY_QUESTIONS = text(_SQL.format(col="questions_embedding", extra="AND ch.questions_embedding IS NOT NULL"))

_rerankers: dict = {}
_gemini = None
_claude = None


async def _embed_query(query: str) -> list[float]:
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(f"{settings.OLLAMA_URL}/api/embed", json={
            "model": EMBED_MODEL, "input": query, "keep_alive": settings.OLLAMA_KEEP_ALIVE})
        resp.raise_for_status()
        return resp.json()["embeddings"][0]


def _rrf(*lists: list[dict]) -> list[dict]:
    scores: dict[str, float] = {}
    docs: dict[str, dict] = {}
    for results in lists:
        for rank, d in enumerate(results, 1):
            scores[d["id"]] = scores.get(d["id"], 0) + 1 / (settings.RRF_K + rank)
            docs.setdefault(d["id"], d)
    return [{**docs[i], "rrf_score": round(scores[i], 4)} for i in sorted(scores, key=scores.get, reverse=True)]


def _reranker(name: str):
    if name not in _rerankers:
        from sentence_transformers import CrossEncoder
        _rerankers[name] = CrossEncoder(name)
    return _rerankers[name]


def _rerank(query: str, candidates: list[dict]) -> list[dict]:
    # Jeden model dla wszystkich kandydatów: szybszy albo dokładniejszy; każdy ma własny próg (inne skale ocen)
    if settings.RERANK_PRECISE:
        model, min_score = settings.RERANK_PRECISE_MODEL, settings.RERANK_PRECISE_MIN_SCORE
    else:
        model, min_score = settings.RERANK_MODEL, settings.RERANK_FAST_MIN_SCORE
    scores = _reranker(model).predict([(query, c["content"]) for c in candidates])
    for c, s in zip(candidates, scores):
        c["rerank_score"] = round(float(s), 4)
    candidates.sort(key=lambda c: c["rerank_score"], reverse=True)
    log.info("rerank scores: %s", [(c["source_file"], c["rerank_score"]) for c in candidates[:5]])
    return [c for c in candidates if c["rerank_score"] > min_score]

async def retrieve(db: AsyncSession, query: str, collection_ids: list[str]) -> list[dict]:
    if not collection_ids:
        return []
    emb = await _embed_query(query)
    params = {"emb": "[" + ",".join(map(str, emb)) + "]", "cids": list(collection_ids),
              "k": settings.RETRIEVAL_TOP_K}
    await db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    lists = [[dict(r._mapping) for r in await db.execute(sql, params)] for sql in (SQL_BY_TEXT, SQL_BY_QUESTIONS)]
    # Bramka trafności: najwyższe podobieństwo wektorowe z obu wyszukiwań, sprawdzane przed łączeniem
    best = max((r["score"] for results in lists for r in results), default=None)
    log.info("best vector score: %s", None if best is None else round(best, 3))
    if best is None or best < settings.RAG_MIN_SCORE:
        return []
    candidates = _rrf(*lists)
    candidates = candidates[:settings.RERANK_TOP_K]
    if settings.RERANK:
        try:
            candidates = await run_in_threadpool(_rerank, query, candidates)
        except Exception as e:     # przy błędzie rerankera zostaje kolejność z RRF
            log.warning("Reranking error: %s", e)
    return candidates[:settings.RAG_TOP_K]


def build_prompt(query: str, chunks: list[dict]) -> str:
    parts = []
    for i, ch in enumerate(chunks, 1):
        page = ch["page_num"] if ch.get("page_num") and ch["page_num"] > 0 else "?"
        parts.append(f"[{i}] {ch['source_file']}, str. {page}\n"
                     f"<document>\n{ch['content']}\n</document>")
    return "Kontekst:\n\n" + "\n---\n".join(parts) + f"\n\n---\n\nPytanie: {query}"


async def _stream_ollama(prompt: str) -> AsyncIterator[str]:
    async with httpx.AsyncClient(timeout=settings.LLM_TIMEOUT) as client:
        async with client.stream("POST", f"{settings.OLLAMA_URL}/api/generate", json={
            "model": settings.LLM_MODEL, "prompt": prompt, "system": SYSTEM_PROMPT, "stream": True,
            "keep_alive": settings.OLLAMA_KEEP_ALIVE,
            "options": {"temperature": settings.TEMPERATURE, "num_predict": settings.MAX_TOKENS},
        }) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                data = json.loads(line)
                if token := data.get("response"):
                    yield token
                if data.get("done"):
                    break


async def _stream_gemini(prompt: str) -> AsyncIterator[str]:
    global _gemini
    from google import genai
    from google.genai import types
    if _gemini is None:
        if not settings.GEMINI_API_KEY:
            raise RuntimeError("Brak GEMINI_API_KEY")
        _gemini = genai.Client(api_key=settings.GEMINI_API_KEY)
    thinking = (types.ThinkingConfig(thinking_budget=0) if settings.GEMINI_MODEL.startswith("gemini-2.5")
                else types.ThinkingConfig(thinking_level=settings.GEMINI_THINKING_LEVEL))
    config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT, temperature=settings.TEMPERATURE,
                                         max_output_tokens=settings.MAX_TOKENS, thinking_config=thinking)
    async for chunk in await _gemini.aio.models.generate_content_stream(
            model=settings.GEMINI_MODEL, contents=prompt, config=config):
        if chunk.text:
            yield chunk.text

async def _stream_claude(prompt: str) -> AsyncIterator[str]:
    global _claude
    from anthropic import AsyncAnthropic
    if _claude is None:
        if not settings.ANTHROPIC_API_KEY:
            raise RuntimeError("Brak ANTHROPIC_API_KEY")
        _claude = AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=settings.LLM_TIMEOUT)
    async with _claude.messages.stream(
            model=settings.CLAUDE_MODEL, max_tokens=settings.CLAUDE_MAX_TOKENS, system=SYSTEM_PROMPT,
            output_config={"effort": settings.CLAUDE_EFFORT},
            messages=[{"role": "user", "content": prompt}]) as stream:
        async for piece in stream.text_stream:
            yield piece


PROVIDERS = {"ollama": _stream_ollama, "gemini": _stream_gemini, "claude": _stream_claude}


async def answer(db: AsyncSession, query: str, collection_ids: list[str]) -> AsyncIterator[tuple[str, object]]:
    try:
        chunks = await retrieve(db, query, collection_ids)
    except Exception:
        log.exception("Retrieval error")
        yield "error", "Błąd wyszukiwania w dokumentach."
        return

    yield "sources", [{
        "collection_id": c["collection_id"], "collection_name": c["collection_name"],
        "source_file": c["source_file"], "page_num": c["page_num"], "block_type": c["block_type"],
        "score": c.get("rerank_score", c.get("rrf_score", c["score"])), "excerpt": c["content"].strip(),
    } for c in chunks]
    if not chunks:
        yield "token", NO_ANSWER
        return

    try:
        async for token in PROVIDERS[settings.LLM_PROVIDER.strip().lower()](build_prompt(query, chunks)):
            yield "token", token
    except httpx.ConnectError:
        yield "error", "Model językowy jest niedostępny."
    except Exception:
        log.exception("LLM error (%s)", settings.LLM_PROVIDER)
        yield "error", "Błąd generowania odpowiedzi."
