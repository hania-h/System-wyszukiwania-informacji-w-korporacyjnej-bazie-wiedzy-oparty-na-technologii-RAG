#!/usr/bin/env python3
import argparse
import csv
import getpass
import io
import json
import os
import re
import ssl
import statistics
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from xml.etree import ElementTree as ET

CTX = ssl.create_default_context()
CTX.check_hostname = False         
CTX.verify_mode = ssl.CERT_NONE
NO_INFO = {"", "-", "–", "—", "n/d", "nie dotyczy"}


def is_no_info(q: dict) -> bool:
    """Pytanie bez odpowiedzi w dokumentach: oczekiwana odpowiedź zaczyna się od „brak”
    albo jest pusta/kreską, lub kolumna „dokument” jest pusta/kreską."""
    exp, doc = q.get("oczekiwana", "").strip().lower(), q.get("dokument", "").strip().lower()
    return exp.startswith("brak") or exp in NO_INFO or doc in NO_INFO
COLUMNS = {"nr": "nr", "pytanie": "pytanie", "oczekiwana odpowiedź": "oczekiwana", "oczekiwana odpowiedz": "oczekiwana",
           "dokument": "dokument", "miejsce w dokumencie": "miejsce", "miejsce": "miejsce", "typ": "typ"}

JUDGE_PROMPT = """Jesteś sędzią oceniającym odpowiedzi systemu odpowiadającego na pytania na podstawie dokumentów firmy.
Oceń znaczenie odpowiedzi, a nie jej sformułowanie ani język: odpowiedź w innym języku lub innymi słowami,
zgodna treścią z oczekiwaną, jest poprawna. Dodatkowe, prawdziwe szczegóły nie obniżają oceny.
Jeśli oczekiwana odpowiedź to „brak”, poprawna jest tylko odpowiedź stwierdzająca brak informacji w dokumentach.

Pytanie: {question}
Oczekiwana odpowiedź: {expected}
Odpowiedź systemu: {answer}

Fragmenty dokumentów przekazane systemowi:
{context}

Zwróć wyłącznie obiekt JSON:
{{"ocena": "poprawna" | "częściowo poprawna" | "błędna",
  "wierna_kontekstowi": true | false,
  "uzasadnienie": "jedno zdanie po polsku"}}
„wierna_kontekstowi” = true, gdy wszystko, co twierdzi odpowiedź, wynika z przekazanych fragmentów
(odpowiedź o braku informacji też jest wierna)."""


def read_xlsx(path: str) -> list[list[str]]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        sheets = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        root = ET.fromstring(z.read(sheets[0]))
    rows = []
    for row in root.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", ns):
            col = 0
            for ch in re.match(r"[A-Z]+", c.get("r")).group():
                col = col * 26 + ord(ch) - 64
            t, v = c.get("t"), c.find("m:v", ns)
            if t == "s":
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{ns['m']}}}t"))
            else:
                val = v.text if v is not None else ""
                if re.fullmatch(r"-?\d+\.0", val or ""):
                    val = val[:-2]
            cells[col - 1] = (val or "").strip()
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


def read_questions(path: str) -> list[dict]:
    if path.lower().endswith((".xlsx", ".xlsm")):
        rows = read_xlsx(path)
    else:
        raw = open(path, "rb").read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:          
            text = raw.decode("cp1250")
        first = text.splitlines()[0] if text else ""
        delim = max("\t;,", key=first.count)   # separator: najczęstszy z tabulatora, średnika i przecinka w nagłówku
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    header = [COLUMNS.get(h.strip().lower()) for h in rows[0]]
    missing = {"pytanie", "oczekiwana", "dokument"} - set(header)
    if missing:
        sys.exit(f"Brak kolumn {missing} w nagłówku: {rows[0]}")
    out = []
    for r in rows[1:]:
        q = {k: (r[i] if i < len(r) else "").strip() for i, k in enumerate(header) if k}
        if q.get("pytanie"):
            out.append(q)
    return out


class Api:
    def __init__(self, url):
        self.url, self.token = url.rstrip("/"), None

    def call(self, method, path, body=None, raw=False):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.url + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=600) as r:
                data = r.read().decode("utf-8")
                return data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            sys.exit(f"Błąd {e.code} przy {method} {path}: {e.read().decode(errors='replace')}")

    def ask(self, question, collection_ids):
        stream = self.call("POST", "/api/ask", {"question": question, "collection_ids": collection_ids}, raw=True)
        sources, parts, error = [], [], ""
        for event in stream.split("\n\n"):
            kind = re.search(r"^event: (.+)$", event, re.M)
            data = re.search(r"^data: (.+)$", event, re.M)
            if not kind or not data:
                continue
            payload = json.loads(data.group(1))
            if kind.group(1) == "sources":
                sources = payload
            elif kind.group(1) == "token":
                parts.append(payload["text"])
            elif kind.group(1) == "error":
                error = payload.get("message", "")
        return sources, "".join(parts).strip(), error


def numbers(text: str) -> list[str]:
    return [n.replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)?", text)]


def answer_in(expected: str, excerpt: str) -> bool:
    """Czy fragment zawiera oczekiwaną odpowiedź: wszystkie liczby i większość słów (≥4 litery,
    porównanie po 5 pierwszych literach, żeby odmiana nie przeszkadzała)."""
    ex = excerpt.lower()
    nums = numbers(expected)
    if any(n not in numbers(ex) for n in nums):
        return False
    words = [w[:5] for w in re.findall(r"[^\W\d_]{4,}", expected.lower())]
    if not words:
        return bool(nums)
    return sum(w in ex for w in words) / len(words) >= 0.6


def paragraph_in(place: str, excerpt: str) -> bool:
    m = re.search(r"§\s*(\d+)", place or "")
    return bool(m) and re.search(rf"§\s*{m.group(1)}(?!\d)", excerpt) is not None


def retrieval(q: dict, sources: list[dict]) -> dict:
    doc = os.path.basename(q["dokument"]).lower()
    rank_doc = rank_frag = None
    for i, s in enumerate(sources, start=1):
        if (s.get("source_file") or "").lower() != doc:
            continue
        rank_doc = rank_doc or i
        if rank_frag is None and (answer_in(q["oczekiwana"], s.get("excerpt", ""))
                                  or paragraph_in(q.get("miejsce", ""), s.get("excerpt", ""))):
            rank_frag = i
    return {"poz_dokumentu": rank_doc or "", "poz_fragmentu": rank_frag or "",
            "hit1": int(rank_frag == 1), "hitk": int(rank_frag is not None),
            "rr": round(1 / rank_frag, 3) if rank_frag else 0.0}


def load_key() -> str:
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    for path in (".env", os.path.join("..", ".env")):
        if os.path.isfile(path):
            for line in open(path, encoding="utf-8"):
                if line.strip().startswith("ANTHROPIC_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def judge(key, model, q, answer, sources) -> dict:
    context = "\n---\n".join(f"[{i}] {s.get('source_file')}, str. {s.get('page_num')}\n{s.get('excerpt', '')}"
                             for i, s in enumerate(sources, 1)) or "(brak fragmentów)"
    prompt = JUDGE_PROMPT.format(question=q["pytanie"], expected=q["oczekiwana"] or "brak",
                                 answer=answer or "(pusta)", context=context)
    body = {"model": model, "max_tokens": 400, "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 method="POST", headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                                         "content-type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                text = "".join(b.get("text", "") for b in json.loads(r.read())["content"])
            m = re.search(r"\{.*\}", text, re.S)
            res = json.loads(m.group())
            return {"ocena": res.get("ocena", ""), "wierna": "tak" if res.get("wierna_kontekstowi") else "nie",
                    "uzasadnienie": res.get("uzasadnienie", "")}
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            return {"ocena": "błąd sędziego", "wierna": "", "uzasadnienie": f"HTTP {e.code}: {e.read()[:200]!r}"}
        except (TimeoutError, ConnectionError, urllib.error.URLError) as e:   # przekroczenie czasu, zerwane połączenie
            if attempt < 3:
                print(f"    sędzia: {type(e).__name__}, ponowienie {attempt + 1} z 3")
                time.sleep(10 * (attempt + 1))
                continue
            return {"ocena": "błąd sędziego", "wierna": "", "uzasadnienie": f"{type(e).__name__}: {e}"[:200]}
        except (ValueError, AttributeError, KeyError) as e:
            return {"ocena": "błąd sędziego", "wierna": "", "uzasadnienie": str(e)[:200]}
    return {"ocena": "błąd sędziego", "wierna": "", "uzasadnienie": "wyczerpano ponowienia"}


# ---------- podsumowanie ----------
def write_rows(path: str, rows: list[dict]):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";")
        w.writeheader()
        w.writerows({**r, "bez_odpowiedzi": "tak" if r["bez_odpowiedzi"] else "nie"} for r in rows)


def summary(rows: list[dict], label: str) -> dict:
    answerable = [r for r in rows if not r["bez_odpowiedzi"]]
    judged = [r for r in rows if r["ocena"] in ("poprawna", "częściowo poprawna", "błędna")]
    nums = [r for r in rows if r["liczby_zgodne"] in ("tak", "nie")]
    pct = lambda part, whole: f"{100 * part / whole:.0f}%" if whole else "n/d"
    return {
        "grupa": label, "pytania": len(rows),
        "Hit@1": pct(sum(r["hit1"] for r in answerable), len(answerable)),
        "Hit@k": pct(sum(r["hitk"] for r in answerable), len(answerable)),
        "MRR": f"{statistics.mean(r['rr'] for r in answerable):.2f}" if answerable else "n/d",
        "właściwy dokument": pct(sum(bool(r["poz_dokumentu"]) for r in answerable), len(answerable)),
        "poprawne": pct(sum(r["ocena"] == "poprawna" for r in judged), len(judged)),
        "częściowo": pct(sum(r["ocena"] == "częściowo poprawna" for r in judged), len(judged)),
        "błędne": pct(sum(r["ocena"] == "błędna" for r in judged), len(judged)),
        "wierne kontekstowi": pct(sum(r["wierna"] == "tak" for r in judged), len(judged)),
        "liczby zgodne": pct(sum(r["liczby_zgodne"] == "tak" for r in nums), len(nums)),
        "poprawne odmowy": pct(sum(r["odmowa"] == "tak" for r in rows if r["bez_odpowiedzi"]),
                               sum(r["bez_odpowiedzi"] for r in rows)),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="https://localhost")
    ap.add_argument("--email", required=True)
    ap.add_argument("--questions", required=True, help="plik .xlsx albo .csv z pytaniami")
    ap.add_argument("--collection", help="nazwa kolekcji z dokumentami (domyślnie wszystkie dostępne)")
    ap.add_argument("--judge-model", default="claude-sonnet-5-5")
    ap.add_argument("--no-judge", action="store_true", help="bez oceny odpowiedzi przez Claude")
    ap.add_argument("--out", default=f"jakosc_{datetime.now():%Y%m%d_%H%M}")
    args = ap.parse_args()

    questions = read_questions(args.questions)
    print(f"Wczytano {len(questions)} pytań z {args.questions}")
    key = "" if args.no_judge else load_key()
    if not args.no_judge and not key:
        sys.exit("Brak ANTHROPIC_API_KEY (zmienna środowiskowa albo .env). Użyj --no-judge, aby pominąć ocenę.")

    api = Api(args.url)
    password = os.environ.get("TEST_PASSWORD") or getpass.getpass("Hasło: ")
    api.token = api.call("POST", "/api/auth/login", {"email": args.email, "password": password})["access_token"]
    collection_ids = None
    if args.collection:
        match = [c for c in api.call("GET", "/api/collections") if c["name"] == args.collection]
        if not match:
            sys.exit(f"Nie ma kolekcji {args.collection!r}")
        collection_ids = [match[0]["id"]]
        docs = api.call("GET", f"/api/collections/{collection_ids[0]}/documents")
        not_ready = [d["filename"] for d in docs if d["status"] != "ready"]
        if not_ready:
            print(f"UWAGA: dokumenty niezaindeksowane: {not_ready}")
        names = {d["filename"].lower() for d in docs}
        absent = {q["dokument"] for q in questions if not is_no_info(q)
                  and os.path.basename(q["dokument"]).lower() not in names}
        if absent:
            print(f"UWAGA: w kolekcji nie ma dokumentów z pliku pytań: {absent}")

    rows = []
    for i, q in enumerate(questions, 1):
        no_info = is_no_info(q)
        t0 = time.monotonic()
        sources, answer, error = api.ask(q["pytanie"], collection_ids)
        row = {"nr": q.get("nr", i), "typ": q.get("typ", ""), "pytanie": q["pytanie"],
               "oczekiwana": q["oczekiwana"], "dokument": q["dokument"], "miejsce": q.get("miejsce", ""),
               "odpowiedz": answer or f"(błąd: {error})", "czas_s": round(time.monotonic() - t0, 1),
               "zrodla": " | ".join(f"{s.get('source_file')} s.{s.get('page_num')}" for s in sources),
               "bez_odpowiedzi": no_info}
        row.update(retrieval(q, sources) if not no_info else
                   {"poz_dokumentu": "", "poz_fragmentu": "", "hit1": 0, "hitk": 0, "rr": 0.0})
        row["odmowa"] = ("tak" if re.search(r"nie znalaz|brak (pasujących )?informacji|no (relevant )?information|not found",
                                            answer, re.I) else "nie") if no_info else "n/d"
        nums = numbers(q["oczekiwana"])
        row["liczby_zgodne"] = ("tak" if all(n in numbers(answer) for n in nums) else "nie") if nums and not no_info else "n/d"
        row.update(judge(key, args.judge_model, q, answer, sources) if key else
                   {"ocena": "", "wierna": "", "uzasadnienie": ""})
        rows.append(row)
        write_rows(args.out + ".csv", rows)      # zapis po każdym pytaniu: przerwany test nie traci wyników
        print(f"[{i}/{len(questions)}] fragment: {row['poz_fragmentu'] or '-'} | ocena: {row['ocena'] or '-'} | "
              f"{q['pytanie'][:60]}")


    groups = [summary(rows, "wszystkie")]
    for typ in sorted({r["typ"] for r in rows if r["typ"]}):
        groups.append(summary([r for r in rows if r["typ"] == typ], typ))
    if any(r["bez_odpowiedzi"] for r in rows):
        groups.append(summary([r for r in rows if r["bez_odpowiedzi"]], "bez odpowiedzi"))
    with open(args.out + "_podsumowanie.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(groups[0]), delimiter=";")
        w.writeheader()
        w.writerows(groups)
    with open(args.out + "_podsumowanie.tex", "w", encoding="utf-8") as f:
        for g in groups:
            f.write(" & ".join(str(v).replace("%", r"\%") for v in g.values()) + " \\\\\n\\hline\n")

    print()
    for g in groups:
        print(" | ".join(f"{k}: {v}" for k, v in g.items()))
    print(f"\nWyniki: {args.out}.csv, podsumowanie: {args.out}_podsumowanie.csv i .tex")


if __name__ == "__main__":
    main()