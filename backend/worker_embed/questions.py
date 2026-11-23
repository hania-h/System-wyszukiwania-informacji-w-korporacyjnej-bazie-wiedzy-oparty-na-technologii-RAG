import logging

import httpx

from shared import ollama
from shared.config import load_prompt, settings

log = logging.getLogger(__name__)

QUESTIONS_PROMPT = load_prompt("QUESTIONS_PROMPT.md", (
    "Poniżej znajduje się fragment dokumentu biznesowego. "
    "Wygeneruj dokładnie 3 pytania po polsku, jakie mógłby zadać pracownik firmy, "
    "szukając informacji zawartych w tym fragmencie. "
    "Nie odwołuj się do słów 'fragment', 'dokument' ani 'tekst'. "
    "Pisz tylko pytania, jedno per linia, bez numeracji ani dodatkowego tekstu.\n\n"
    "Fragment:\n{text}"
))


def _questions_prompt(content: str) -> str:
    if "{text}" in QUESTIONS_PROMPT:
        return QUESTIONS_PROMPT.replace("{text}", content)
    return f"{QUESTIONS_PROMPT}\n\nFragment:\n{content}"


def questions_for(content: str) -> str:
    try:
        return ollama.generate(settings.INDEXING_MODEL, _questions_prompt(content[:800]), 150,
                         settings.QUESTIONS_TIMEOUT)
    except httpx.HTTPStatusError as e:
        log.warning("Generowanie pytań nie powiodło się: %s", e)
        return ""
