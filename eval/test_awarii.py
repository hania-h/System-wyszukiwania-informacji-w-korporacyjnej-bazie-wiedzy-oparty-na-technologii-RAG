#!/usr/bin/env python3
import argparse
import getpass
import os
import re
import sys
import time
from datetime import datetime, timezone

from test_skalowania import EXTRACTION, Api, compose

KILL_CHILDREN = """
import os, signal
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        cmd = open(f'/proc/{pid}/cmdline', 'rb').read().replace(b'\\0', b' ').decode()
        ppid = int(open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[1])
    except OSError:
        continue
    if ppid == 1 and 'celery' in cmd:         
        os.kill(int(pid), signal.SIGKILL)
        print(pid)
"""
RECEIVED = re.compile(r"Task documents\.extract\[([0-9a-f-]+)\] received")
SUCCEEDED = re.compile(r"Task documents\.extract\[([0-9a-f-]+)\] succeeded")
LOST = re.compile(r"WorkerLostError|exited with 'signal 9")


def redis_unacked() -> str:
    return compose("exec", "-T", "redis", "redis-cli", "hlen", "unacked", capture=True).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="https://localhost")
    ap.add_argument("--email", required=True, help="konto administratora")
    ap.add_argument("--file", required=True, help="dokument, którego ekstrakcja zostanie przerwana")
    ap.add_argument("--mode", choices=["process", "container"], default="process")
    ap.add_argument("--delay", type=float, default=5, help="ile sekund ekstrakcji przed awarią")
    ap.add_argument("--timeout", type=int, default=1800, help="limit czasu na zakończenie ekstrakcji [s]")
    ap.add_argument("--out", default=f"awaria_{datetime.now():%Y%m%d_%H%M}.log", help="plik z logami workera")
    args = ap.parse_args()
    if not os.path.isfile(args.file):
        sys.exit(f"Brak pliku {args.file}")

    print("Jeden worker-extract na czas testu")
    compose("up", "-d", "--no-deps", "--scale", "worker-extract=1", "worker-extract")
    if args.mode == "container":
        vt = int(compose("exec", "-T", "worker-extract", "python", "-c",
                         "from shared.config import settings; print(settings.TASK_VISIBILITY_TIMEOUT)",
                         capture=True).strip())
        print(f"TASK_VISIBILITY_TIMEOUT = {vt} s")
        if vt > 600:
            sys.exit("Za długi timeout na test: ustaw w .env np. TASK_VISIBILITY_TIMEOUT=60 i uruchom "
                     "docker compose up -d --build worker-extract worker-embed")
        args.timeout += vt

    password = os.environ.get("TEST_PASSWORD") or getpass.getpass("Hasło administratora: ")
    api = Api(args.url)
    api.login(args.email, password)
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    col = api.call("POST", "/api/collections", {"name": f"test-awarii-{datetime.now():%H%M%S}"})
    try:
        t0 = time.monotonic()
        doc = api.upload(col["id"], [args.file])["created"][0]

        def status():
            d = api.call("GET", f"/api/documents/{doc['id']}")
            return d["status"], d["step"]

        print("Czekam na start ekstrakcji…")
        while status()[0] != "extracting":
            if time.monotonic() - t0 > 300:
                sys.exit("Ekstrakcja nie ruszyła w ciągu 5 minut")
            time.sleep(0.5)
        t_start = time.monotonic()
        time.sleep(args.delay)
        st, step = status()
        if st != "extracting":
            sys.exit(f"Ekstrakcja skończyła się przed awarią (status {st}). Zmniejsz --delay albo użyj dłuższego dokumentu.")
        print(f"Ekstrakcja trwa {time.monotonic() - t_start:.1f} s, krok: {step}")

        t_kill = time.monotonic()
        if args.mode == "process":
            pids = compose("exec", "-T", "worker-extract", "python", "-c", KILL_CHILDREN, capture=True).split()
            print(f"AWARIA: zabito procesy robocze (pid {', '.join(pids) or 'brak'})")
        else:
            compose("kill", "worker-extract")
            print("AWARIA: zabito kontener worker-extract")
            time.sleep(2)
            print(f"Niepotwierdzone zadania w Redisie: {redis_unacked()}")
            compose("start", "worker-extract")
            print("Kontener uruchomiony ponownie, czekam na zwrot zadania do kolejki…")

        last = None
        while True:
            st, step = status()
            if (st, step) != last:
                print(f"  {time.monotonic() - t_kill:7.1f} s po awarii: {st} | {step}")
                last = (st, step)
            if st not in EXTRACTION:
                break
            if time.monotonic() - t_kill > args.timeout:
                sys.exit(f"Ekstrakcja nie zakończyła się w ciągu {args.timeout} s po awarii")
            time.sleep(1)
        t_end = time.monotonic()

        logs = compose("logs", "--no-color", "--timestamps", "--since", since, "worker-extract", capture=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(logs)
        received, succeeded = RECEIVED.findall(logs), SUCCEEDED.findall(logs)
        lost = [l.strip() for l in logs.splitlines() if LOST.search(l)]

        print("\n== Podsumowanie")
        print(f"Tryb awarii:                 {args.mode}")
        print(f"Odebrania zadania:           {len(received)} ({', '.join(dict.fromkeys(received))})")
        print(f"To samo zadanie ponownie:    {'tak' if len(received) >= 2 and len(set(received)) == 1 else 'NIE'}")
        print(f"Wpisy o utracie procesu:     {len(lost)}")
        for l in lost[:3]:
            print(f"   {l}")
        print(f"Zadanie zakończone:          {'tak' if succeeded else 'NIE'}")
        print(f"Status dokumentu:            {st}")
        print(f"Czas od awarii do końca:     {t_end - t_kill:.1f} s")
        print(f"Logi workera zapisano w {args.out}")
        ok = st in ("awaiting_review", "embedding", "ready") and len(received) >= 2 and succeeded
        print("WYNIK: zadanie przetrwało awarię" if ok else "WYNIK: test NIE potwierdził odzyskania zadania")
    finally:
        api.call("DELETE", f"/api/collections/{col['id']}", {"password": password})


if __name__ == "__main__":
    main()
