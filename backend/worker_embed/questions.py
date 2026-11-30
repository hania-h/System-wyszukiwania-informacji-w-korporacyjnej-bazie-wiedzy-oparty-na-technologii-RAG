import logging

import httpx

from shared import ollama
from shared.config import load_prompt, settings

log = logging.getLogger(__name__)

QUESTIONS_PROMPT = load_prompt("QUESTIONS_PROMPT.md", (
    "Poniżej znajduje się fragment dokumentu biznesowego. "
    "Wygeneruj dokładnie jedno pytanie po polsku, jakie mógłby zadać pracownik firmy, "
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
    """Jedno pytanie przykładowe: pierwsza niepusta linia odpowiedzi modelu (model czasem dopisuje więcej)."""
    out = ollama.generate(settings.QUESTIONS_MODEL, _questions_prompt(content[:2500]), 80,
                          settings.QUESTIONS_TIMEOUT)
    return next((line.strip() for line in out.splitlines() if line.strip()), "")


def questions_for_chunks(contents: list[str], progress=lambda i: None) -> tuple[list[str], list[list[float] | None]]:
    """Pytania i ich wektory dla fragmentów. Funkcja opcjonalna: błąd nie przerywa indeksowania,
    a pytania pozostają puste. Błąd zwrócony przez serwer modeli dotyczy jednego fragmentu;
    przy braku połączenia lub przekroczeniu czasu generowanie pytań kończy się od razu,
    żeby nie czekać na limit czasu przy każdym kolejnym fragmencie."""
    questions: list[str] = [""] * len(contents)
    vectors: list[list[float] | None] = [None] * len(contents)
    for i, content in enumerate(contents):
        progress(i)
        try:
            q = questions_for(content)
            if q:
                vectors[i] = ollama.embed([q])[0]
                questions[i] = q
        except httpx.HTTPStatusError as e:
            log.warning("Pytanie przykładowe pominięte (fragment %d): %s", i, e)
        except httpx.HTTPError as e:
            log.warning("Serwer modeli niedostępny, pozostałe pytania przykładowe pominięte: %s", e)
            break
    return questions, vectors
