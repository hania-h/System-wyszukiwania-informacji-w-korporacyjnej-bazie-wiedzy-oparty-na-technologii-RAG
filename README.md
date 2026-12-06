# System wyszukiwania informacji w korporacyjnej bazie wiedzy oparty na technologii RAG

System odpowiadania na pytania na podstawie dokumentów firmy (RAG). Dokumenty są wgrywane do kolekcji
z kontrolą dostępu, przetwarzane w tle przez workery i przeszukiwane przy każdym pytaniu, a odpowiedź
generuje model językowy, lokalny (Ollama) albo chmurowy (Gemini, Claude), wraz ze wskazaniem źródeł.

## Wymagania

### Sprzęt

Wartości są orientacyjne: oszacowano je na podstawie rozmiaru używanych modeli i obrazów usług,
a nie zmierzono.

| | Orientacyjne minimum | Zalecane |
|---|---|---|
| Procesor | 4 rdzenie | 8 rdzeni |
| Pamięć RAM | 16 GB | 32 GB |
| Wolne miejsce na dysku | 25 GB | 40 GB |
| Karta graficzna | niewymagana | obsługiwana przez Ollamę, np. NVIDIA z min. 8 GB pamięci |

### Oprogramowanie

- **Docker** z Docker Compose v2 (polecenie `docker compose`),
- **Ollama**, zainstalowana na komputerze (zalecane) albo uruchamiana w kontenerze; jest potrzebna
  zawsze, także przy modelu chmurowym, ponieważ wyznacza reprezentacje wektorowe (bge-m3),
- przeglądarka internetowa,
- opcjonalnie klucz API Gemini lub Claude, jeśli odpowiedzi ma generować model chmurowy.

Wolne muszą być porty **80** i **443**.

## Instalacja Dockera i Ollamy

Zalecany wariant to Ollama zainstalowana bezpośrednio na komputerze: sama korzysta wtedy z karty
graficznej, jeśli jest dostępna. Modeli nie trzeba pobierać ręcznie, robi to system przy pierwszym
uruchomieniu. Można też pominąć instalację Ollamy i uruchomić ją w kontenerze (krok 2 w części
*Uruchomienie*), wtedy działa tylko na procesorze.

### Windows 10/11

1. W PowerShellu uruchomionym jako administrator wykonać `wsl --install` (instaluje WSL 2) i uruchomić
   komputer ponownie.
2. Zainstalować **Docker Desktop** (<https://docs.docker.com/desktop/setup/install/windows-install/>),
   pozostawiając zaznaczoną opcję *Use WSL 2 instead of Hyper-V*, i uruchomić go.
3. Zainstalować **Ollamę** z <https://ollama.com/download>. Uruchamia się sama w tle.
4. Sprawdzić instalację: `docker compose version` i `ollama --version`.

### macOS / Linux

1. Zainstalować Dockera:
   - **macOS:** **Docker Desktop** w wersji dla danego procesora (Apple Silicon albo Intel),
     <https://docs.docker.com/desktop/setup/install/mac-install/>, a następnie uruchomić go;
   - **Linux:** Docker Engine z wtyczką Compose (skrypt Dockera, przeznaczony do środowisk
     testowych; inne metody: <https://docs.docker.com/engine/install/>):
     ```bash
     curl -fsSL https://get.docker.com | sudo sh
     sudo usermod -aG docker $USER     # praca bez sudo, po ponownym zalogowaniu
     ```
2. Zainstalować Ollamę:
   - **macOS:** aplikacja z <https://ollama.com/download>;
   - **Linux:** `curl -fsSL https://ollama.com/install.sh | sh`
3. **Tylko Linux:** Ollama domyślnie przyjmuje połączenia wyłącznie z `127.0.0.1:11434`, więc kontenery
   jej nie widzą. Należy ją udostępnić: wykonać `sudo systemctl edit ollama.service` i dopisać w edytorze:
   ```ini
   [Service]
   Environment="OLLAMA_HOST=0.0.0.0:11434"
   ```
   a następnie wykonać `sudo systemctl daemon-reload` i `sudo systemctl restart ollama`. Port 11434
   należy zablokować zaporą dla połączeń spoza komputera.
4. Sprawdzić instalację: `docker compose version` i `ollama --version`.

## Uruchomienie

Wszystkie polecenia wykonuje się w głównym folderze projektu (tym z plikiem `docker-compose.yml`).

### 1. Konfiguracja

Wzór konfiguracji należy skopiować do pliku `.env`:

```bash
cp .env.example .env            # Windows (PowerShell): Copy-Item .env.example .env
```

W pliku `.env` trzeba ustawić co najmniej:

| Zmienna | Wartość |
|---|---|
| `JWT_SECRET_KEY` | losowy klucz, min. 32 znaki, np. wynik `python -c "import secrets; print(secrets.token_hex(32))"` |
| `POSTGRES_PASSWORD` | hasło bazy danych (litery i cyfry); po pierwszym uruchomieniu nie należy go zmieniać |
| `LLM_PROVIDER` | `gemini` (domyślnie), `claude` albo `ollama` (model lokalny, bez klucza API) |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | klucz dostawcy; przy domyślnym `gemini` wymagany `GEMINI_API_KEY` |

Bez klucza API należy ustawić `LLM_PROVIDER=ollama`; model odpowiedzi wskazuje wtedy `LLM_MODEL`.
System jest domyślnie dostępny pod adresem `localhost`. Aby otwierać go pod inną nazwą lub adresem IP,
należy dopisać do `.env` zmienną `SERVER_NAMES`, np. `SERVER_NAMES=localhost 192.168.1.10`.
Pozostałe ustawienia mają wartości domyślne i można ich nie zmieniać.

### 2. Wybór wariantu Ollamy

- **Ollama na komputerze (zalecane):** bez zmian, w `.env` jest już
  `OLLAMA_URL=http://host.docker.internal:11434`.
- **Ollama w kontenerze:** w `.env` należy zakomentować powyższą linię i odkomentować dwie poniżej:
  ```
  COMPOSE_PROFILES=ollama
  OLLAMA_URL=http://ollama:11434
  ```

### 3. Uruchomienie usług

```bash
docker compose up -d --build
```

Pierwsze uruchomienie trwa dłużej (od kilku do kilkudziesięciu minut, zależnie od łącza), ponieważ:

- budowane są obrazy usług,
- usługa `models` pobiera do Ollamy modele potrzebne przy bieżącej konfiguracji, a API i workery
  startują dopiero po jej zakończeniu,
- serwer nginx tworzy certyfikat samopodpisany,
- usługa API zakłada tabele w bazie danych.

Postęp pobierania modeli: `docker compose logs -f models`. Stan usług: `docker compose ps`.

### 4. Konto administratora (wymagane)

System nie ma rejestracji ani konta domyślnego, więc bez tego kroku nie da się zalogować.
Po `docker compose up -d --build` pierwsze konto zakłada się poleceniem:

```bash
docker compose exec api python -m api.cli create-user admin@firma.pl --name "Administrator" --admin
```

System dwukrotnie poprosi o hasło. Kolejne konta administrator zakłada już w interfejsie.

### 5. Otwarcie systemu

System jest dostępny pod adresem <https://localhost> (albo adresem z `SERVER_NAMES`). Przeglądarka
ostrzeże przed certyfikatem samopodpisanym; należy wybrać *Zaawansowane → Przejdź do strony*
i zalogować się kontem administratora.

Pierwsze kroki: utworzenie kolekcji, wgranie do niej dokumentów (PDF, DOCX, XLSX), rozpatrzenie obrazów
w recenzji i, po uzyskaniu przez dokumenty statusu *zaindeksowany*, zadanie pytania w widoku rozmowy.

### Zatrzymanie i ponowne uruchomienie

```bash
docker compose stop          # zatrzymanie (dane zostają)
docker compose up -d         # ponowne uruchomienie
docker compose down          # usunięcie kontenerów (dane w wolumenach zostają)
```

Dane (baza z dokumentami, kolejka, modele rerankera i, w wariancie kontenerowym, modele Ollamy)
przechowywane są w wolumenach Dockera, więc nie giną przy zatrzymaniu ani aktualizacji kontenerów.
`docker compose down -v` usuwa je bezpowrotnie.

### Dokumenty przykładowe

Archiwum `pliki_testowe.zip` zawiera pliki wykorzystane w testach opisanych w pracy, w tym dwa fikcyjne
regulaminy pracy (Firma A i Firma B) o podobnej strukturze, ale różnych wartościach, np. terminach
i wymiarach czasu pracy. Po wgraniu obu regulaminów do jednej kolekcji można zadawać pytania o ich treść
i sprawdzić, czy system wskazuje właściwy dokument. 

### Najczęstsze problemy

| Objaw | Przyczyna i rozwiązanie |
|---|---|
| usługa `models` kończy się błędem połączenia | Ollama nie działa albo (Linux) nie ustawiono `OLLAMA_HOST=0.0.0.0`; sprawdzić `ollama list` |
| port 80 lub 443 zajęty | zatrzymać inny serwer WWW albo zmienić porty usługi `nginx` w `docker-compose.yml` |
| ostrzeżenie o certyfikacie po zmianie `SERVER_NAMES` | usunąć pliki z `nginx/certs/` i wykonać `docker compose up -d nginx` |
| nie da się zalogować, brak konta | założyć pierwsze konto administratora (krok 4) |
| administrator zapomniał hasła | `docker compose exec api python -m api.cli set-password admin@firma.pl` |
| konto administratora zablokowane | `docker compose exec api python -m api.cli set-user admin@firma.pl --enable` |
| dokument ze statusem błędu | przyczyna jest wyświetlana przy dokumencie; po jej usunięciu użyć przycisku *Ponów* |

## Testy

Folder `eval/` zawiera skrypty testów opisanych w rozdziale 5 pracy. Polecenia wykonuje się w głównym
folderze projektu, po rozpakowaniu archiwum `pliki_testowe.zip`.

| Skrypt | Co sprawdza |
|---|---|
| `test_jakosci.py` | trafność wyszukiwania i poprawność odpowiedzi (ocena modelem Claude) |
| `test_skalowania.py` | czas ekstrakcji przy różnej liczbie instancji workera ekstrakcji |
| `test_awarii.py` | powrót zadania do kolejki po awarii workera |
| `test_bezpieczenstwa.py` | kontrolę dostępu w API |
| `porownanie_rag.py` | odpowiedź modelu Gemini bez RAG i z RAG |

Test jakości i porównanie z RAG wymagają kolekcji `Regulaminy` z oboma regulaminami w statusie
*zaindeksowany*, a także kluczy `ANTHROPIC_API_KEY` i `GEMINI_API_KEY` w `.env`. Pozostałe skrypty
same tworzą i usuwają dane testowe. Do testów skalowalności i awarii należy wybrać jeden dłuższy plik
z archiwum (np. raport KE) i zapisać w folderze `pliki_testowe/` jego cztery kopie pod nazwami
`raport_1.pdf`, `raport_2.pdf`, `raport_3.pdf` i `raport_4.pdf`.

```bash
python eval/test_jakosci.py --email admin@firma.pl --questions pliki_testowe/pytania_testowe.csv --collection Regulaminy
python eval/test_skalowania.py --email admin@firma.pl --files "pliki_testowe/raport_*.pdf" --workers 1,2,4
python eval/test_awarii.py --email admin@firma.pl --file pliki_testowe/raport_1.pdf --mode process
python eval/test_bezpieczenstwa.py --email admin@firma.pl
```

Porównanie bez RAG i z RAG uruchamiane jest w kontenerze API:

```bash
# Windows (PowerShell)
Get-Content eval/porownanie_rag.py | docker compose exec -T api python - "Ile minut trwa płatna przerwa w ciągu dnia pracy w Firmie A?" Regulaminy
# macOS / Linux
docker compose exec -T api python - "Ile minut trwa płatna przerwa w ciągu dnia pracy w Firmie A?" Regulaminy < eval/porownanie_rag.py
```