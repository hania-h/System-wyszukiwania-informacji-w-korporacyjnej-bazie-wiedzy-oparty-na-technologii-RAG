import argparse
import csv
import getpass
import json
import os
import secrets
import ssl
import subprocess
import urllib.error
import urllib.request
import uuid
from datetime import datetime

CTX = ssl.create_default_context()
CTX.check_hostname = False         
CTX.verify_mode = ssl.CERT_NONE

TINY_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF\n")


class Client:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def req(self, method: str, path: str, token: str = None, body=None, data: bytes = None, ctype: str = None):
        """Zwraca (kod, treść); błędy HTTP nie przerywają skryptu, bo to one są wynikiem testu."""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            headers["Content-Type"] = ctype
        r = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, context=CTX, timeout=60) as resp:
                raw = resp.read()
                code = resp.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            return code, json.loads(raw) if raw else None
        except ValueError:
            return code, raw.decode(errors="replace")[:200]

    def login(self, email: str, password: str):
        return self.req("POST", "/api/auth/login", body={"email": email, "password": password})

    def token(self, email: str, password: str) -> str:
        code, body = self.login(email, password)
        if code != 200:
            raise SystemExit(f"Logowanie {email} nie powiodło się ({code}): {body}")
        return body["access_token"]


def must(result, expected: int, what: str):
    code, body = result
    if code != expected:
        raise SystemExit(f"Przygotowanie: {what} zwróciło {code} zamiast {expected}: {body}")
    return body


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="https://localhost")
    ap.add_argument("--email", required=True, help="konto administratora")
    ap.add_argument("--max-attempts", type=int, default=5, help="LOGIN_MAX_ATTEMPTS z .env")
    ap.add_argument("--no-reset", action="store_true", help="nie czyść licznika prób logowania po teście")
    ap.add_argument("--out", default=f"bezpieczenstwo_{datetime.now():%Y%m%d_%H%M}")
    args = ap.parse_args()

    admin_pw = os.environ.get("TEST_PASSWORD") or getpass.getpass("Hasło administratora: ")
    api = Client(args.url)
    admin = api.token(args.email, admin_pw)
    results = []

    def check(test: str, how: str, expected: int, result, extra_ok: bool = True, note: str = ""):
        code, body = result
        ok = code == expected and extra_ok
        detail = body.get("detail") if isinstance(body, dict) else ""
        results.append({"test": test, "jak": how, "oczekiwany": expected, "otrzymany": code,
                        "wynik": "OK" if ok else "BŁĄD", "komunikat": note or detail or ""})
        print(f"  [{'OK ' if ok else 'BŁĄD'}] {test}: oczekiwany {expected}, otrzymany {code} {note or detail or ''}")

    tag = uuid.uuid4().hex[:6]
    t_email, t_pw = f"test-{tag}@test.local", secrets.token_urlsafe(12)
    user = must(api.req("POST", "/api/admin/users", admin,
                        {"email": t_email, "full_name": "Konto testowe", "password": t_pw}), 201, "utworzenie konta")
    col = must(api.req("POST", "/api/collections", admin, {"name": f"test-bezpieczenstwa-{tag}"}), 201,
               "utworzenie kolekcji")
    boundary = uuid.uuid4().hex
    form = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="test-{tag}.pdf"\r\n'
            f"Content-Type: application/pdf\r\n\r\n").encode() + TINY_PDF + f"\r\n--{boundary}--\r\n".encode()
    doc = must(api.req("POST", f"/api/collections/{col['id']}/documents", admin, data=form,
                       ctype=f"multipart/form-data; boundary={boundary}"), 201, "wgranie dokumentu")["created"][0]
    print(f"Przygotowano: konto {t_email}, kolekcja bez dostępu {col['id']}, dokument {doc['id']}\n")

    try:
        # 1. brak tokenu / sfałszowany token
        check("brak tokenu", "GET /api/collections bez nagłówka Authorization", 401,
              api.req("GET", "/api/collections"))
        tok = api.token(t_email, t_pw)
        forged = tok[:-4] + ("AAAA" if not tok.endswith("AAAA") else "BBBB")
        check("zmieniony token", "GET /api/collections z tokenem o zmienionym podpisie", 401,
              api.req("GET", "/api/collections", forged))

        # 2. wylogowanie
        tok = api.token(t_email, t_pw)
        code, _ = api.req("POST", "/api/auth/logout", tok)
        check("wylogowanie", "logout, potem GET /api/collections tym samym tokenem", 401,
              api.req("GET", "/api/collections", tok), code == 204, f"logout: {code}")

        # 3. zmiana hasła
        old = api.token(t_email, t_pw)
        new_pw = secrets.token_urlsafe(12)
        code, body = api.req("POST", "/api/auth/change-password", old,
                             {"current_password": t_pw, "new_password": new_pw})
        new = body.get("access_token") if code == 200 else None
        t_pw = new_pw if code == 200 else t_pw
        new_ok = new is not None and api.req("GET", "/api/collections", new)[0] == 200
        check("zmiana hasła", "zmiana hasła, potem GET /api/collections starym tokenem", 401,
              api.req("GET", "/api/collections", old), new_ok,
              "" if new_ok else "nowy token nie działa")

        # 4. dostęp do kolekcji
        tok = api.token(t_email, t_pw)
        check("pytanie do kolekcji bez dostępu", "POST /api/ask z identyfikatorem tej kolekcji", 403,
              api.req("POST", "/api/ask", tok, {"question": "test", "collection_ids": [col["id"]]}))
        check("lista dokumentów kolekcji bez dostępu", "GET /api/collections/{id}/documents", 404,
              api.req("GET", f"/api/collections/{col['id']}/documents", tok))
        check("operacja administratora bez roli", "GET /api/admin/users jako zwykły użytkownik", 403,
              api.req("GET", "/api/admin/users", tok))

        # 5. potwierdzenie hasłem
        code = api.req("DELETE", f"/api/documents/{doc['id']}", admin, {"password": admin_pw + "x"})
        still = api.req("GET", f"/api/documents/{doc['id']}", admin)[0] == 200
        check("potwierdzenie hasłem", "DELETE /api/documents/{id} z błędnym hasłem", 403, code, still,
              "dokument został" if still else "DOKUMENT USUNIĘTY")

        # 6. blokada konta
        tok = api.token(t_email, t_pw)
        must(api.req("PATCH", f"/api/admin/users/{user['id']}", admin, {"is_active": False}), 200, "blokada konta")
        check("blokada konta: aktywna sesja", "blokada, potem GET /api/collections tokenem sprzed blokady", 401,
              api.req("GET", "/api/collections", tok))
        check("blokada konta: logowanie", "logowanie na zablokowane konto", 403, api.login(t_email, t_pw))
        must(api.req("PATCH", f"/api/admin/users/{user['id']}", admin, {"is_active": True}), 200, "odblokowanie")

        # 7. limit logowań (ostatni: blokuje logowanie z tego adresu)
        api.token(t_email, t_pw)       # udane logowanie zeruje licznik (nieudane próby z testu blokady)
        codes = [api.login(t_email, "zle-haslo")[0] for _ in range(args.max_attempts + 1)]
        check("limit logowań", f"{args.max_attempts + 1} logowań z błędnym hasłem", 429, (codes[-1], None),
              all(c == 401 for c in codes[:-1]), "kody: " + ", ".join(map(str, codes)))
    finally:
        api.req("DELETE", f"/api/admin/users/{user['id']}", admin, {"password": admin_pw})
        api.req("DELETE", f"/api/collections/{col['id']}", admin, {"password": admin_pw})
        if not args.no_reset:
            subprocess.run(["docker", "compose", "exec", "-T", "redis", "sh", "-c",
                            "redis-cli --scan --pattern 'login_attempts:*' | xargs -r redis-cli del"],
                           capture_output=True)

    with open(args.out + ".csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]), delimiter=";")
        w.writeheader()
        w.writerows(results)
    with open(args.out + ".tex", "w", encoding="utf-8") as f:
        for r in results:
            f.write(f"{r['test']} & {r['jak'].replace('{', chr(92) + '{').replace('}', chr(92) + '}')} & "
                    f"{r['oczekiwany']} & {r['otrzymany']} & {'tak' if r['wynik'] == 'OK' else 'nie'} \\\\\n\\hline\n")
    passed = sum(r["wynik"] == "OK" for r in results)
    print(f"\nZaliczone: {passed} z {len(results)}. Wyniki: {args.out}.csv, wiersze tabeli LaTeX: {args.out}.tex")


if __name__ == "__main__":
    main()
