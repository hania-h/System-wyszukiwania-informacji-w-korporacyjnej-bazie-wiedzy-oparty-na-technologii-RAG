# firmowyGPT: wszystkie endpointy API
 
Adres bazowy: `http://localhost:8000`. Wszystkie endpointy poza logowaniem i `/api/health` wymagają nagłówka `Authorization: Bearer TOKEN` (w Postmanie: Authorization → Bearer Token). Body zawsze **raw → JSON**, poza uploadem (form-data).
 
Poziomy dostępu: **read** = pytania i podgląd listy dokumentów; **review** = także upload, usuwanie, ponawianie i opisywanie obrazów; **admin** = wszystko.
 
## Logowanie i konto
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Zaloguj | **POST** `/api/auth/login` | `{"email": "admin@firma.pl", "password": "HASLO"}` | wszyscy (bez tokenu) |
| Kim jestem | **GET** `/api/me` | brak | zalogowany |
| Zmień swoje hasło | **POST** `/api/auth/change-password` | `{"current_password": "STARE", "new_password": "NOWE12345"}` | zalogowany |
 
Odpowiedź logowania zawiera `access_token`. Zmiana hasła zwraca nowy token, a stare przestają działać.
 
## Czat
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Pytanie (wszystkie dostępne kolekcje) | **POST** `/api/ask` | `{"question": "Ile dni urlopu?", "collection_ids": null}` | read |
| Pytanie (wybrane kolekcje) | **POST** `/api/ask` | `{"question": "Ile dni urlopu?", "collection_ids": ["ID_KOLEKCJI"]}` | read |
 
Odpowiedź to strumień zdarzeń (czytaj w Postmanie od dołu): `sources` (źródła), wiele `token` (fragmenty odpowiedzi w polu `text`), na końcu `done` albo `error`.
 
## Kolekcje
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Lista kolekcji | **GET** `/api/collections` | brak | zalogowany (tylko dostępne) |
| Utwórz kolekcję | **POST** `/api/collections` | `{"name": "Faktury"}` | admin |
| Usuń kolekcję (z dokumentami i indeksem) | **DELETE** `/api/collections/ID_KOLEKCJI` | brak | admin |
| Reindeks (bez ponownego review) | **POST** `/api/collections/ID_KOLEKCJI/reindex` | brak | admin |
 
## Dostęp do kolekcji
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Kto ma dostęp | **GET** `/api/collections/ID_KOLEKCJI/grants` | brak | admin |
| Nadaj / zmień dostęp | **PUT** `/api/collections/ID_KOLEKCJI/grants` | `{"user": "jan@firma.pl", "level": "read"}` (albo `"review"`) | admin |
| Odbierz dostęp | **DELETE** `/api/collections/ID_KOLEKCJI/grants/ID_USERA` | brak | admin |
 
## Dokumenty
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Wgraj pliki | **POST** `/api/collections/ID_KOLEKCJI/documents` | **form-data**: klucz `files`, typ **File** (kilka plików = kilka wierszy `files`); bez własnego nagłówka Content-Type | review |
| Lista dokumentów i statusy | **GET** `/api/collections/ID_KOLEKCJI/documents` | brak | read |
| Jeden dokument | **GET** `/api/documents/ID_DOKUMENTU` | brak | read |
| Ponów po błędzie | **POST** `/api/documents/ID_DOKUMENTU/retry` | brak | review |
| Usuń dokument | **DELETE** `/api/documents/ID_DOKUMENTU` | brak | review |
 
Statusy: `queued → extracting → awaiting_review → embedding → ready`, przy błędzie `failed` (przyczyna w polu `error`). Postęp w polu `step`.
 
## Review obrazów
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Obrazy do opisania | **GET** `/api/collections/ID_KOLEKCJI/review` | brak | review |
| Podgląd obrazu (PNG) | **GET** `/api/images/ID_OBRAZU/file` | brak | review |
| Zatwierdź opis | **POST** `/api/images/ID_OBRAZU` | `{"description": "Opis obrazu..."}` | review |
| Pomiń obraz | **POST** `/api/images/ID_OBRAZU` | `{"skip": true}` | review |
 
To samo w przeglądarce: `http://localhost:8000/review`.
 
## Użytkownicy
 
| Co | Metoda i adres | Body | Kto |
|---|---|---|---|
| Lista użytkowników | **GET** `/api/admin/users` | brak | admin |
| Dodaj użytkownika | **POST** `/api/admin/users` | `{"email": "anna@firma.pl", "full_name": "Anna Nowak", "password": "Haslo1234", "is_admin": false}` | admin |
| Zmień użytkownika | **PATCH** `/api/admin/users/ID_USERA` | dowolne z: `{"full_name": "...", "is_admin": true, "is_active": false, "password": "NoweHaslo1"}` | admin |
| Usuń użytkownika | **DELETE** `/api/admin/users/ID_USERA` | brak | admin |
 
`"is_active": false` blokuje konto od razu. `"password"` w PATCH to reset hasła: stare tokeny tego użytkownika przestają działać.
 
## Inne
 
| Co | Metoda i adres | Uwagi |
|---|---|---|
| Czy API działa | **GET** `/api/health` | bez tokenu |
| Dokumentacja interaktywna (Swagger) | `http://localhost:8000/api/docs` | w przeglądarce |
| Strona review obrazów | `http://localhost:8000/review` | w przeglądarce |
 
## Skąd brać ID
 
- `ID_KOLEKCJI`: pole `id` z **GET** `/api/collections`
- `ID_DOKUMENTU`: pole `id` z listy dokumentów albo z odpowiedzi uploadu (`created`)
- `ID_OBRAZU`: pole `id` z **GET** `/api/collections/ID_KOLEKCJI/review`
- `ID_USERA`: pole `id` z **GET** `/api/admin/users` albo `user_id` z listy dostępu