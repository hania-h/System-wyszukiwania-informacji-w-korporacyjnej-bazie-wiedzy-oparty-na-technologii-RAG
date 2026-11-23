"""Testy jakości i wydajności na działającym systemie. Uruchamiane w kontenerze API:

    docker compose exec api python -m api.eval wyszukiwanie
    docker compose exec api python -m api.eval odpowiedzi --etykieta claude
    docker compose exec api python -m api.eval skalowanie --email ADMIN --haslo HASLO --workery 2

Pytania czyta z /eval/pytania.csv (kolumny: grupa;pytanie;plik;strona;fragment, grupa = trafne | brak;
plik, strona i fragment (charakterystyczna fraza odpowiedzi) wskazują właściwe źródło, każde opcjonalne),
wyniki zapisuje do /eval/wyniki/ (folder ./eval z docker-compose.yml).
"""
import argparse
import asyncio
import csv
import json
import re
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import select, text
from starlette.concurrency import run_in_threadpool

from api import rag
from shared.config import settings
from shared.db import AsyncSessionLocal, Collection
from shared.pipeline import SUPPORTED_EXTENSIONS

OUT = Path("/eval/wyniki")
REFUSAL = re.compile(r"nie (znalazłem|znaleziono|ma (w|informacji|danych)|zawiera|posiadam|mam informacji)"
                     r"|brak (informacji|danych)|nie (można|da się) (ustalić|odpowiedzieć|określić)", re.I)


def read_questions(path: Path) -> list[dict]:
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:          # Excel w Windows zapisuje CSV w cp1250
        content = raw.decode("cp1250")
    rows = list(csv.DictReader(content.splitlines(), delimiter=";"))
    out = []
    for r in rows:
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        if not r.get("pytanie"):
            continue
        out.append({"grupa": r.get("grupa", "trafne").lower() or "trafne", "pytanie": r["pytanie"],
                    "plik": r.get("plik", ""), "strona": r.get("strona", ""), "fragment": r.get("fragment", "")})
    if not out:
        sys.exit(f"Brak pytań w {path}")
    return out


def write_csv(path: Path, rows: list[dict], append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not (append and path.exists())
    with path.open("a" if append else "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
        if new:
            w.writeheader()
        w.writerows(rows)


def _norm(t: str) -> str:
    return " ".join(t.replace("\u00ad", "").lower().split())


def matches(source: dict, q: dict) -> bool:
    """Właściwy fragment: zgodny plik (jeśli podany), strona (jeśli podana) i fraza z kolumny fragment (jeśli podana)."""
    if q["plik"] and source["source_file"] != q["plik"]:
        return False
    if q["strona"] and str(source.get("page_num") or "") != q["strona"]:
        return False
    if q["fragment"] and _norm(q["fragment"]) not in _norm(source.get("content", "")):
        return False
    return bool(q["plik"] or q["strona"] or q["fragment"])


async def collection_ids(names: str | None) -> list[str]:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Collection.id, Collection.name))).all()
    if not names:
        return [r.id for r in rows]
    wanted = {n.strip() for n in names.split(",")}
    ids = [r.id for r in rows if r.name in wanted]
    if len(ids) != len(wanted):
        sys.exit(f"Nie znaleziono kolekcji: {wanted - {r.name for r in rows}}")
    return ids


async def candidates_before_thresholds(db, query: str, cids: list[str]) -> list[dict]:
    """Ten sam potok co rag.retrieve, ale bez progów: wyniki wektorowe i rerankera dla wszystkich kandydatów."""
    emb = await rag._embed_query(query)
    params = {"emb": "[" + ",".join(map(str, emb)) + "]", "cids": cids, "k": settings.RETRIEVAL_TOP_K}
    await db.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    lists = [[dict(r._mapping) for r in await db.execute(sql, params)]
             for sql in (rag.SQL_BY_TEXT, rag.SQL_BY_QUESTIONS)]
    cands = rag._rrf(*lists)[:settings.RERANK_TOP_K]
    if cands:
        model = rag._reranker(settings.RERANK_MODEL)
        scores = await run_in_threadpool(model.predict, [(query, c["content"]) for c in cands])
        for c, s in zip(cands, scores):
            c["rerank_fast"] = float(s)
        cands.sort(key=lambda c: c["rerank_fast"], reverse=True)
        if settings.RERANK_PRECISE:                     # o odcięciu decyduje wtedy dokładny reranker
            top = cands[:settings.RERANK_PRECISE_TOP]
            model = rag._reranker(settings.RERANK_PRECISE_MODEL)
            scores = await run_in_threadpool(model.predict, [(query, c["content"]) for c in top])
            for c, s in zip(top, scores):
                c["rerank_precise"] = float(s)
    return cands


def deciding_stage() -> tuple[str, float]:
    """Etap rerankera, którego próg decyduje o odcięciu fragmentów, i ten próg."""
    if settings.RERANK_PRECISE:
        return "rerank_precise", settings.RERANK_PRECISE_MIN_SCORE
    return "rerank_fast", settings.RERANK_FAST_MIN_SCORE


# ------------------------------------------------------------------ wyszukiwanie
async def cmd_search(a) -> None:
    questions = read_questions(Path(a.pytania))
    cids = await collection_ids(a.kolekcja)
    rows = []
    for i, q in enumerate(questions, 1):
        async with AsyncSessionLocal() as db:
            cands = await candidates_before_thresholds(db, q["pytanie"], cids)
        async with AsyncSessionLocal() as db:
            final = await rag.retrieve(db, q["pytanie"], cids)      # dokładnie to, co dostaje czat
        key, _ = deciding_stage()
        rer = [c[key] for c in cands if key in c]
        expected = [c[key] for c in cands if key in c and matches(c, q)]
        pos = next((n for n, s in enumerate(final, 1) if matches(s, q)), None) if q["grupa"] == "trafne" else None
        group_x = 1 if q["grupa"] == "trafne" else 2
        rows.append({
            "nr": i, "grupa": q["grupa"], "pytanie": q["pytanie"], "plik": q["plik"], "strona": q["strona"],
            "fragment": q["fragment"],
            "wektor_max": round(max((c["score"] for c in cands), default=0), 4),
            "rerank_max": round(max(rer), 4) if rer else "",
            "rerank_oczekiwany": round(max(expected), 4) if expected else "",
            "pozycja": pos or "",
            "trafienie_1": int(pos == 1) if q["grupa"] == "trafne" else "",
            "trafienie_5": int(pos is not None) if q["grupa"] == "trafne" else "",
            "zablokowane": int(not final),
            "x": round(group_x + ((i * 0.37) % 0.5) - 0.25, 3),          # rozrzut punktów na wykresie
            "zrodla": " | ".join(f"{s['source_file']}:{s['page_num']}" for s in final),
        })
        print(f"[{i}/{len(questions)}] {q['grupa']:7} pozycja={pos or '-'} blok={int(not final)}  {q['pytanie'][:60]}")

    write_csv(OUT / "wyszukiwanie.csv", rows)
    hits = [r for r in rows if r["grupa"] == "trafne"]
    if hits:
        write_csv(OUT / "trafnosc_k.csv", [
            {"k": k, "procent": round(100 * sum(1 for r in hits if r["pozycja"] and r["pozycja"] <= k) / len(hits), 1)}
            for k in range(1, settings.RAG_TOP_K + 1)])
    key, threshold = deciding_stage()
    model = settings.RERANK_PRECISE_MODEL if settings.RERANK_PRECISE else settings.RERANK_MODEL
    (OUT / "progi.json").write_text(json.dumps({
        "prog_rerank": threshold, "prog_wektor": settings.RAG_MIN_SCORE,
        "model_rerank": model.split("/")[-1], "rerank_wlaczony": settings.RERANK}, ensure_ascii=False), encoding="utf-8")
    none = [r for r in rows if r["grupa"] == "brak"]
    print(f"\nReranker decydujący: {model} (próg {threshold}; RERANK={settings.RERANK})")
    print(f"Trafne: {len(hits)}, Hit@1 = {_pct(hits, 'trafienie_1')}%, Hit@5 = {_pct(hits, 'trafienie_5')}%")
    print(f"Spoza dokumentów: {len(none)}, zablokowane progiem: {_pct(none, 'zablokowane')}%")
    print(f"Zapisano: {OUT}/wyszukiwanie.csv, trafnosc_k.csv, progi.json")


def _pct(rows, key):
    return round(100 * sum(int(r[key] or 0) for r in rows) / len(rows), 1) if rows else 0


# ------------------------------------------------------------------ odpowiedzi
async def cmd_answers(a) -> None:
    questions = [q for q in read_questions(Path(a.pytania)) if a.grupa == "wszystkie" or q["grupa"] == a.grupa]
    cids = await collection_ids(a.kolekcja)
    label = a.etykieta or f"{settings.LLM_PROVIDER}"
    rows = []
    for i, q in enumerate(questions, 1):
        sources, parts, error, first = [], [], None, None
        t0 = time.perf_counter()
        async with AsyncSessionLocal() as db:
            async for event, data in rag.answer(db, q["pytanie"], cids):
                if event == "sources":
                    sources = data
                elif event == "token":
                    first = first or time.perf_counter()
                    parts.append(data)
                elif event == "error":
                    error = data
        answer = "".join(parts).strip()
        kind = ("blad" if error else "zablokowane" if not sources
                else "odmowa" if REFUSAL.search(answer) else "odpowiedz")
        rows.append({"etykieta": label, "grupa": q["grupa"], "pytanie": q["pytanie"], "wynik": kind,
                     "czas_s": round(time.perf_counter() - t0, 2),
                     "pierwszy_token_s": round(first - t0, 2) if first else "",
                     "zrodla": " | ".join(f"{s['source_file']}:{s['page_num']}" for s in sources),
                     "odpowiedz": answer.replace("\n", " ") or (error or ""),
                     "ocena_reczna": ""})
        print(f"[{i}/{len(questions)}] {kind:11} {q['pytanie'][:60]}")

    write_csv(OUT / f"odpowiedzi_{label}.csv", rows)
    total = len(rows)
    summary = {"etykieta": label, **{k: round(100 * sum(r["wynik"] == k for r in rows) / total, 1)
                                     for k in ("zablokowane", "odmowa", "odpowiedz", "blad")}, "pytan": total}
    write_csv(OUT / "odpowiedzi_podsumowanie.csv", [summary], append=True)
    print(f"\n{summary}\nZapisano: {OUT}/odpowiedzi_{label}.csv (kolumna ocena_reczna: wpisz 'halucynacja' "
          f"lub 'ok' przy wynikach 'odpowiedz'), podsumowanie dopisano do odpowiedzi_podsumowanie.csv")


# ------------------------------------------------------------------ skalowanie
def cmd_scaling(a) -> None:
    files = sorted(p for p in Path(a.dokumenty).iterdir() if p.suffix.lower() in SUPPORTED_EXTENSIONS)
    if not files:
        sys.exit(f"Brak plików {sorted(SUPPORTED_EXTENSIONS)} w {a.dokumenty}")
    c = httpx.Client(base_url=a.api.rstrip("/") + "/api", timeout=600)
    token = c.post("/auth/login", json={"email": a.email, "password": a.haslo})
    if token.status_code != 200:
        sys.exit(f"Logowanie nieudane: {token.text}")
    c.headers["Authorization"] = f"Bearer {token.json()['access_token']}"
    col = c.post("/collections", json={"name": f"test-skalowanie-{a.workery}w-{int(time.time())}"}).json()
    print(f"Kolekcja testowa: {col['name']}, dokumentów: {len(files)}, workerów ekstrakcji: {a.workery}")
    try:
        t0 = time.perf_counter()
        resp = c.post(f"/collections/{col['id']}/documents",
                      files=[("files", (p.name, p.read_bytes())) for p in files]).json()
        names = {d["id"]: d["filename"] for d in resp["created"]}
        extracted, done, status = {}, {}, {}
        while len(done) < len(names):
            if time.perf_counter() - t0 > a.limit:
                sys.exit(f"Przekroczono limit {a.limit} s")
            for d in c.get(f"/collections/{col['id']}/documents").json():
                now = time.perf_counter() - t0
                status[d["id"]] = d["status"]
                if d["status"] in ("awaiting_review", "embedding", "ready", "failed"):
                    extracted.setdefault(d["id"], now)
                if d["status"] in ("ready", "failed"):
                    done.setdefault(d["id"], now)
            pending = c.get(f"/collections/{col['id']}/review").json()
            if pending:                                    # test wydajności: obrazy pomijane automatycznie
                c.post(f"/collections/{col['id']}/review",
                       json={"items": [{"image_id": im["id"], "skip": True} for im in pending]})
            time.sleep(1)
        details = [{"workery": a.workery, "plik": names[i], "status": status[i],
                    "ekstrakcja_s": round(extracted[i], 1), "calosc_s": round(done[i], 1)} for i in names]
        write_csv(OUT / "skalowanie_szczegoly.csv", details, append=True)
        row = {"workery": a.workery, "dokumentow": len(names),
               "nieudanych": sum(s == "failed" for s in status.values()),
               "ekstrakcja_s": round(max(extracted.values()), 1), "calosc_s": round(max(done.values()), 1)}
        write_csv(OUT / "skalowanie.csv", [row], append=True)
        print(f"\n{row}\nDopisano do {OUT}/skalowanie.csv")
    finally:
        c.request("DELETE", f"/collections/{col['id']}", json={"password": a.haslo})


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m api.eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("wyszukiwanie", "odpowiedzi"):
        s = sub.add_parser(name)
        s.add_argument("--pytania", default="/eval/pytania.csv")
        s.add_argument("--kolekcja", help="nazwy kolekcji po przecinku (domyślnie wszystkie)")
    sub.choices["odpowiedzi"].add_argument("--etykieta", help="np. claude, qwen7b (domyślnie LLM_PROVIDER)")
    sub.choices["odpowiedzi"].add_argument("--grupa", default="brak", choices=["brak", "trafne", "wszystkie"])
    s = sub.add_parser("skalowanie")
    s.add_argument("--email", required=True)
    s.add_argument("--haslo", required=True)
    s.add_argument("--workery", type=int, required=True, help="liczba workerów ekstrakcji w tym przebiegu")
    s.add_argument("--dokumenty", default="/eval/dokumenty")
    s.add_argument("--api", default="http://localhost:8000")
    s.add_argument("--limit", type=int, default=3600, help="maksymalny czas testu w sekundach")
    a = p.parse_args()
    if a.cmd == "wyszukiwanie":
        asyncio.run(cmd_search(a))
    elif a.cmd == "odpowiedzi":
        asyncio.run(cmd_answers(a))
    else:
        cmd_scaling(a)


if __name__ == "__main__":
    main()
