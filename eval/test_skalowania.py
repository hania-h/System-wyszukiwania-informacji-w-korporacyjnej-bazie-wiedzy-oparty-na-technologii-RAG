#!/usr/bin/env python3
import argparse
import csv
import getpass
import glob
import json
import mimetypes
import os
import ssl
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

EXTRACTION = {"queued", "extracting"}         


class Api:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.token = None
        # certyfikat samopodpisany na localhost: bez weryfikacji (tylko na potrzeby testu)
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE

    def call(self, method: str, path: str, body=None, data: bytes = None, ctype: str = None):
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=300) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            sys.exit(f"Błąd {e.code} przy {method} {path}: {e.read().decode(errors='replace')}")

    def login(self, email: str, password: str):
        self.token = self.call("POST", "/api/auth/login", {"email": email, "password": password})["access_token"]

    def upload(self, collection_id: str, paths: list[str]):
        boundary = uuid.uuid4().hex
        parts = []
        for p in paths:
            ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
            with open(p, "rb") as f:
                content = f.read()
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; '
                         f'filename="{os.path.basename(p)}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
                         + content + b"\r\n")
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        return self.call("POST", f"/api/collections/{collection_id}/documents",
                         data=data, ctype=f"multipart/form-data; boundary={boundary}")


def compose(*args: str, capture: bool = False) -> str:
    r = subprocess.run(["docker", "compose", *args], capture_output=capture, text=True)
    if r.returncode != 0:
        sys.exit(f"Polecenie docker compose {' '.join(args)} nie powiodło się\n{r.stderr or ''}")
    return r.stdout if capture else ""


def start_workers(n: int, timeout: int = 180):
    """Tworzy od nowa n kontenerów worker-extract (każdy przebieg startuje z tego samego stanu)."""
    compose("up", "-d", "--no-deps", "--force-recreate", "--scale", f"worker-extract={n}", "worker-extract")
    deadline = time.time() + timeout
    while time.time() < deadline:
        ready = compose("logs", "worker-extract", capture=True).count(" ready.")
        if ready >= n:
            return
        time.sleep(2)
    sys.exit(f"Nie wszystkie workery ({n}) zgłosiły gotowość w ciągu {timeout} s")


def run_once(api: Api, password: str, files: list[str], n: int, rep: int, timeout: int) -> dict:
    name = f"test-skalowania-{n}w-{rep}-{datetime.now():%H%M%S}"
    col = api.call("POST", "/api/collections", {"name": name})
    try:
        t0 = time.monotonic()
        result = api.upload(col["id"], files)
        if result["rejected"]:
            sys.exit(f"Odrzucone pliki: {result['rejected']}")
        t_dispatch = time.monotonic() - t0            # zadania trafiają do kolejki po zapisie wszystkich plików
        done: dict[str, tuple[float, str]] = {}
        while len(done) < len(files):
            if time.monotonic() - t0 > timeout:
                sys.exit(f"Przekroczono limit {timeout} s (gotowe: {len(done)} z {len(files)})")
            time.sleep(1)
            for d in api.call("GET", f"/api/collections/{col['id']}/documents"):
                if d["status"] not in EXTRACTION and d["filename"] not in done:
                    done[d["filename"]] = (time.monotonic() - t0, d["status"])
                    print(f"    {d['filename']}: {d['status']} po {done[d['filename']][0]:.1f} s")
        failed = [f for f, (_, s) in done.items() if s == "failed"]
        if failed:
            print(f"    UWAGA: nieudana ekstrakcja: {failed}")
        return {"workers": n, "repeat": rep, "documents": len(files), "failed": len(failed),
                "upload_s": round(t_dispatch, 1), "total_s": round(max(t for t, _ in done.values()), 1),
                **{f"doc_{i + 1}_s": round(t, 1) for i, (t, _) in enumerate(sorted(done.values()))}}
    finally:
        api.call("DELETE", f"/api/collections/{col['id']}", {"password": password})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="https://localhost")
    ap.add_argument("--email", required=True, help="konto administratora")
    ap.add_argument("--files", required=True, help='wzorzec plików, np. "testy/raport_*.pdf"')
    ap.add_argument("--workers", default="1,2,3", help="liczby workerów do sprawdzenia, np. 1,2,3,4")
    ap.add_argument("--repeat", type=int, default=3, help="powtórzenia dla każdej liczby workerów")
    ap.add_argument("--timeout", type=int, default=3600, help="limit czasu jednego przebiegu [s]")
    ap.add_argument("--out", default=f"skalowanie_{datetime.now():%Y%m%d_%H%M}.csv")
    args = ap.parse_args()

    files = sorted(glob.glob(args.files))
    if len(files) < 2:
        sys.exit(f"Wzorzec {args.files!r} pasuje do {len(files)} plików, potrzeba co najmniej 2")
    counts = [int(x) for x in args.workers.split(",")]
    password = os.environ.get("TEST_PASSWORD") or getpass.getpass("Hasło administratora: ")

    api = Api(args.url)
    api.login(args.email, password)
    print(f"Pliki ({len(files)}): {', '.join(os.path.basename(f) for f in files)}")
    print("Zatrzymanie worker-embed na czas testu")
    compose("stop", "worker-embed")

    rows = []
    try:
        for n in counts:
            for rep in range(1, args.repeat + 1):
                print(f"\n== {n} worker(y), powtórzenie {rep}/{args.repeat}")
                start_workers(n)
                row = run_once(api, password, files, n, rep, args.timeout)
                print(f"   czas ekstrakcji wszystkich dokumentów: {row['total_s']} s")
                rows.append(row)
    finally:
        print("\nPrzywracanie: 1 worker-extract, uruchomienie worker-embed")
        compose("up", "-d", "--no-deps", "--scale", "worker-extract=1", "worker-extract", "worker-embed")
        if rows:
            fields = list(dict.fromkeys(k for r in rows for k in r))
            with open(args.out, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields, delimiter=";")
                w.writeheader()
                w.writerows(rows)
            print(f"Wyniki zapisano w {args.out}")

    base = None
    print(f"\n{'Workery':>8} {'Średni czas [s]':>16} {'Odch. std [s]':>14} {'Przyspieszenie':>15}")
    for n in counts:
        times = [r["total_s"] for r in rows if r["workers"] == n]
        mean = statistics.mean(times)
        sd = statistics.stdev(times) if len(times) > 1 else 0.0
        base = base or mean
        print(f"{n:>8} {mean:>16.1f} {sd:>14.1f} {base / mean:>14.2f}x")


if __name__ == "__main__":
    main()
