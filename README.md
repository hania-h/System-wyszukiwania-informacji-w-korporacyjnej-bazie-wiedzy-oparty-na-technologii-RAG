# firmowyGPT: backend (core)

RAG nad firmowymi dokumentami: kolekcje z kontrolą dostępu, indeksowanie w skalowalnych workerach (z ręcznym review obrazów) i czat ze strumieniowaną odpowiedzią. Bez frontendu: API pod dowolnego klienta, a `/review` to jedyna wbudowana strona.

```
backend/app/
  config.py   ustawienia z .env
  db.py       tabele: users, collections, grants, documents, document_images, chunks
  auth.py     JWT, ACL (kto widzi którą kolekcję), operacje na kontach
  ingest.py   ekstrakcja PDF/Office, chunking, wywołania Ollamy przy indeksowaniu
  worker.py   zadania Celery: kolejki extract i embed
  rag.py      retrieval (RRF + rerank) w dozwolonych kolekcjach, prompt, LLM
  api.py      wszystkie endpointy
  cli.py      konta, kolekcje, dostęp z terminala
  static/review.html
```

## Uruchomienie

```bash
cp .env.example .env               # ustaw JWT_SECRET_KEY (min. 32 znaki) i POSTGRES_PASSWORD
docker compose up -d --build       # Ollama na hoście: OLLAMA_URL=http://host.docker.internal:11434
# albo Ollama w kontenerze:  docker compose --profile ollama up -d --build  i  OLLAMA_URL=http://ollama:11434
ollama pull bge-m3 && ollama pull qwen2.5:7b && ollama pull qwen2.5:3b   # modele z .env

alias fgpt="docker compose exec api python -m app.cli"
fgpt create-user admin@firma.pl --name "Admin" --admin
fgpt create-user jan@firma.pl --name "Jan Kowalski" --generate     # wypisze hasło tymczasowe
fgpt create-collection "Procedury HR"
fgpt grant "Procedury HR" jan@firma.pl --level read
```

- API: `http://localhost:8000/api`, Swagger: `http://localhost:8000/api/docs`
- Review obrazów: `http://localhost:8000/review`
- Reranker pobiera modele z Hugging Face przy pierwszym pytaniu. Bez internetu ustaw `RERANK=false`.
- Wszystkie ustawienia (modele, reranker, chunking, progi, timeouty) są w `.env.example` z opisami. Nazwy są takie same jak w poprzedniej wersji. Spacje po wartości są obcinane, a pusta wartość oznacza wartość domyślną.

## Dostęp (ACL)

- **admin**: wszystko, we wszystkich kolekcjach (użytkownicy, kolekcje, granty).
- **user**: tylko kolekcje z grantem:
  - `read`: zadawanie pytań i podgląd listy dokumentów,
  - `review`: dodatkowo upload, usuwanie i ponawianie dokumentów oraz opisywanie obrazów.

Granty nadaje admin przez CLI (`grant`, `revoke`) albo API (`/api/collections/{id}/grants`). Konta zakłada też tylko admin, bo samodzielnej rejestracji nie ma.

Całe ACL jest w `auth.py`. Retrieval dostaje listę dozwolonych kolekcji i filtruje w SQL (`WHERE collection_id = ANY(:cids)`), więc zapytanie nie może zwrócić cudzych fragmentów. Kolekcja bez dostępu zwraca 404, za niski poziom zwraca 403.

Tokeny: jeden JWT (domyślnie 8 h). Zmiana hasła i reset przez admina unieważniają stare tokeny, a dezaktywacja konta działa natychmiast.

## Indeksowanie i workery

```
upload → queued → extracting → awaiting_review → embedding → ready
                     (kolejka extract)  (człowiek)   (kolejka embed)
każdy etap może skończyć się statusem failed (POST /api/documents/{id}/retry)
```

- **Dwie kolejki**, skalowane niezależnie:
  - `extract` to konwersja LibreOffice i ekstrakcja tekstu, tabel i obrazów; zużywa CPU,
  - `embed` to chunking, embeddingi i pytania do chunków; głównie czeka na Ollamę.
- **Skalowanie na jednej maszynie:** `docker compose up -d --scale worker-extract=3 --scale worker-embed=2`
- **Skalowanie na wielu maszynach:** uruchom ten sam obraz z komendą workera i zmiennymi `DATABASE_URL`, `REDIS_URL`, `OLLAMA_URL` wskazującymi na serwer główny. Wspólny dysk nie jest potrzebny, bo pliki i obrazy są w Postgresie.
- **Ograniczenie wydajności:** przy wielu workerach `embed` wąskim gardłem staje się Ollama. Można ją postawić na kilku maszynach z GPU za load balancerem i wskazać go w `OLLAMA_URL`.
- **Bezpieczeństwo przy wielu workerach:**
  - każde zlecenie ma `job_id` zapisany przy dokumencie, a zadanie zapisuje wynik tylko, gdy jego `job_id` jest aktualny, więc zdublowane lub przestarzałe zadania nic nie nadpiszą,
  - zapis chunków to „usuń stare + wstaw nowe” w jednej transakcji z blokadą wiersza,
  - zadanie wraca do kolejki, jeśli worker padnie (`acks_late`),
  - błędy połączenia z Ollamą dają 3 ponowienia z narastającym odstępem.
- **Review:** każdy obraz i diagram z dokumentu czeka na opis albo pominięcie. Po ostatnim dokument sam idzie do kolejki `embed`. Poprawka opisu w gotowym dokumencie przelicza tylko ten dokument.
- **Reindeks kolekcji:** `POST /api/collections/{id}/reindex` przelicza embeddingi z zapisanych bloków i opisów, bez ponownego review (np. po zmianie `CHUNK_SIZE`).
- **Usunięcie dokumentu** usuwa też jego chunki i obrazy, a trwające przetwarzanie kończy się bez zapisu.

## Czat

`POST /api/ask` z nagłówkiem `Authorization: Bearer …`:

```json
{"question": "Ile dni urlopu przysługuje po 10 latach?", "collection_ids": null}
```

`collection_ids: null` oznacza wszystkie dostępne kolekcje, a lista je zawęża (403, jeśli zawiera kolekcję bez dostępu). Odpowiedź przychodzi jako SSE, z danymi zawsze w JSON:

```
event: sources   data: [{"source_file", "page_num", "collection_name", "block_type", "excerpt", "score"}]
event: token     data: {"text": "…"}       ← wiele razy
event: done      data: {}                 ← albo event: error  data: {"message": "…"}
```

Każde pytanie jest samodzielne (bez historii rozmowy), a nic nie jest zapisywane. W przeglądarce użyj `fetch` + `ReadableStream` albo `@microsoft/fetch-event-source`, bo `EventSource` nie obsługuje POST. Typy TypeScript wygenerujesz komendą `npx openapi-typescript http://localhost:8000/api/openapi.json -o api-types.ts`.

## API

| Endpoint | Kto |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/change-password`, `GET /api/me` | wszyscy / zalogowany |
| `POST /api/ask` | read |
| `GET /api/collections` | zalogowany (tylko dostępne) |
| `POST /api/collections`, `DELETE /api/collections/{id}`, `POST …/reindex` | admin |
| `GET/PUT /api/collections/{id}/grants`, `DELETE …/grants/{user_id}` | admin |
| `GET /api/collections/{id}/documents`, `GET /api/documents/{id}` | read |
| `POST /api/collections/{id}/documents` (multipart `files`), `DELETE /api/documents/{id}`, `POST …/retry` | review |
| `GET /api/collections/{id}/review`, `GET /api/images/{id}/file`, `POST /api/images/{id}` | review |
| `GET/POST /api/admin/users`, `PATCH/DELETE /api/admin/users/{id}` | admin |

## Testy

`backend/tests/` zawiera atrapę Ollamy, generator dokumentów i test end-to-end (15 scenariuszy: ACL, review, równoległe dokumenty na wielu workerach, odrzucanie przestarzałych zadań, awaria i retry, reindeks, usuwanie, tokeny). Wymaga działającego Postgresa z pgvector, Redisa, API i workerów obu kolejek:

```bash
uvicorn tests.fake_ollama:app --port 11999 &
export OLLAMA_URL=http://127.0.0.1:11999 RERANK=false RAG_MIN_SCORE=0.05 TASK_RETRY_DELAY=1 TASK_MAX_RETRIES=2 VISION_SUGGEST=true
uvicorn app.api:app --port 8100 &
celery -A app.worker.celery_app worker -Q extract -n extract1@%h &
celery -A app.worker.celery_app worker -Q embed -n embed1@%h &
python tests/make_fixtures.py /tmp/fixtures
BASE_URL=http://localhost:8100 FIXTURES=/tmp/fixtures pytest tests/test_e2e.py
```
