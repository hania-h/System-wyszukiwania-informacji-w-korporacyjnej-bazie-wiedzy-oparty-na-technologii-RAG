# Testy jakości i wydajności

Wszystkie polecenia uruchamiasz w folderze projektu (tam, gdzie `docker-compose.yml`).
Wyniki trafiają do `eval/wyniki/`, a wykresy (matplotlib) do `eval/wyniki/wykresy/`.

## Przygotowanie (raz)

1. W `docker-compose.yml`, w usłudze `api`, dodaj folder `eval`:
   ```yaml
   api:
     ...
     volumes:
       - hf-cache:/root/.cache/huggingface
       - ./eval:/eval
   ```
2. Przebuduj API: `docker compose up -d --build api`
3. Uzupełnij `eval/pytania.csv` (UTF-8, separator `;`):
   - `grupa`: `trafne` (odpowiedź jest w dokumentach) albo `brak` (nie ma jej w dokumentach),
   - `pytanie`,
   - `plik`, `strona`, `fragment`: tylko dla `trafne`, wskazują właściwe źródło (każde opcjonalne).
     `fragment` to krótka charakterystyczna fraza z odpowiedzi (np. `67,50 zł`); trafienie = źródło ją zawiera.
     To najpewniejszy sposób, bo nie zależy od numeracji stron po konwersji.

   Zalecane: 15–20 pytań `trafne` i 8–10 `brak`.

## 1. Wyszukiwanie: rozkład wyników rerankera i trafność

```powershell
docker compose exec api python -m api.eval wyszukiwanie
```
Zapisuje `wyszukiwanie.csv`, `trafnosc_k.csv` i `progi.json` (bieżące progi do wykresu).
Opcja `--kolekcja "Faktury,HR"` ogranicza wyszukiwanie do wybranych kolekcji.
Wyniki rerankera są liczone zawsze, także przy `RERANK=false`, żeby było widać, co by odciął.

## 2. Pytania bez pokrycia w dokumentach

```powershell
docker compose exec api python -m api.eval odpowiedzi --etykieta claude
```
Zadaje pytania z grupy `brak` przez pełny potok (z modelem odpowiedzi) i klasyfikuje wynik:
`zablokowane` (próg, bez źródeł), `odmowa` (model odmówił), `odpowiedz` (model odpowiedział: sprawdź
ręcznie w `odpowiedzi_<etykieta>.csv`, kolumna `ocena_reczna`), `blad`.
Żeby porównać modele: zmień `LLM_PROVIDER` w `.env`, `docker compose up -d api`, uruchom ponownie
z inną etykietą (np. `--etykieta qwen7b`). Każdy przebieg dopisuje wiersz do `odpowiedzi_podsumowanie.csv`.
Przy modelu chmurowym każde pytanie kosztuje (mało, ale jednak).

## 3. Zużycie pamięci

```powershell
.\eval\pamiec.ps1 -Etykieta bezczynnosc -Sekundy 60
.\eval\pamiec.ps1 -Etykieta indeksowanie -Sekundy 120   # w trakcie przetwarzania dokumentów
.\eval\pamiec.ps1 -Etykieta odpowiadanie -Sekundy 60    # w trakcie zadawania pytań w czacie
```
Mierzy kontenery i Ollamę uruchomioną w Windows. Jeśli PowerShell blokuje skrypt:
`powershell -ExecutionPolicy Bypass -File .\eval\pamiec.ps1 -Etykieta bezczynnosc`

## 4. Skalowanie workerów ekstrakcji

Wrzuć 8–12 dokumentów do `eval/dokumenty/` i dla 1, 2 i 3 workerów:
```powershell
docker compose up -d --scale worker-extract=1
docker compose exec api python -m api.eval skalowanie --email admin@firma.pl --haslo HASLO --workery 1
docker compose up -d --scale worker-extract=2
docker compose exec api python -m api.eval skalowanie --email admin@firma.pl --haslo HASLO --workery 2
docker compose up -d --scale worker-extract=3
docker compose exec api python -m api.eval skalowanie --email admin@firma.pl --haslo HASLO --workery 3
```
Każdy przebieg tworzy tymczasową kolekcję, wgrywa dokumenty, automatycznie pomija obrazy,
czeka na zaindeksowanie i usuwa kolekcję. Wynik dopisuje do `skalowanie.csv`.
Na koniec wróć do jednego workera: `docker compose up -d --scale worker-extract=1`.

## Wykresy

Bez instalowania Pythona (PowerShell, w folderze projektu):
```powershell
docker run --rm -v "${PWD}/eval:/eval" python:3.12-slim sh -c "pip install -q matplotlib && python /eval/wykresy.py"
```
Z Pythonem na komputerze: `pip install matplotlib`, potem `python eval\wykresy.py`.

Powstają pliki PDF (wektorowe, do pracy: `\includegraphics{eval/wyniki/wykresy/rerank_rozklad.pdf}`) i PNG:
`rerank_rozklad`, `trafnosc_hit_k`, `pytania_bez_pokrycia`, `pamiec_uslugi`, `skalowanie_workerow`.
Skrypt rysuje tylko te wykresy, dla których są już wyniki, więc można go uruchamiać po każdym teście.
