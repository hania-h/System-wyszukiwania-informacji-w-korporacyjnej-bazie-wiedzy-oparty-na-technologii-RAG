import asyncio
import sys

from google import genai
from google.genai import types
from sqlalchemy import select

from api import rag
from shared.config import settings
from shared.db import AsyncSessionLocal, Collection

question = sys.argv[1] if len(sys.argv) > 1 else "Ile minut trwa płatna przerwa w ciągu dnia pracy w Firmie A?"
collection = sys.argv[2] if len(sys.argv) > 2 else None


def gemini_config(system: str | None) -> types.GenerateContentConfig:
    thinking = (types.ThinkingConfig(thinking_budget=0) if settings.GEMINI_MODEL.startswith("gemini-2.5")
                else types.ThinkingConfig(thinking_level=settings.GEMINI_THINKING_LEVEL))
    return types.GenerateContentConfig(system_instruction=system, temperature=settings.TEMPERATURE,
                                       max_output_tokens=settings.MAX_TOKENS, thinking_config=thinking)


async def main():
    if not settings.GEMINI_API_KEY:
        sys.exit("Brak GEMINI_API_KEY w .env")
    client = genai.Client(api_key=settings.GEMINI_API_KEY)

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Collection.id, Collection.name))).all()
        cids = [r.id for r in rows if collection is None or r.name == collection]
        if not cids:
            sys.exit(f"Nie ma kolekcji {collection!r}")
        chunks = await rag.retrieve(db, question, cids)

    prompt = rag.build_prompt(question, chunks)
    if chunks:
        with_rag = (await client.aio.models.generate_content(
            model=settings.GEMINI_MODEL, contents=prompt, config=gemini_config(rag.SYSTEM_PROMPT))).text
    else:
        with_rag = rag.NO_ANSWER + "  (żaden fragment nie przekroczył progu, model nie był wywołany)"
    without_rag = (await client.aio.models.generate_content(
        model=settings.GEMINI_MODEL, contents=question, config=gemini_config(None))).text

    line = "=" * 80
    print(f"Model: {settings.GEMINI_MODEL} | temperatura: {settings.TEMPERATURE} | "
          f"maks. tokenów: {settings.MAX_TOKENS} | fragmentów: {len(chunks)} (RAG_TOP_K={settings.RAG_TOP_K})")
    print(f"\n{line}\nBEZ RAG: prompt (samo pytanie, bez instrukcji systemowej)\n{line}\n{question}")
    print(f"\n{line}\nBEZ RAG: odpowiedź modelu\n{line}\n{(without_rag or '').strip()}")
    print(f"\n{line}\nZ RAG: instrukcja systemowa (przekazywana osobno)\n{line}\n{rag.SYSTEM_PROMPT.strip()}")
    print(f"\n{line}\nZ RAG: prompt zbudowany przez system (rys. 4.2)\n{line}\n{prompt}")
    print(f"\n{line}\nZ RAG: odpowiedź systemu\n{line}\n{(with_rag or '').strip()}")


asyncio.run(main())
