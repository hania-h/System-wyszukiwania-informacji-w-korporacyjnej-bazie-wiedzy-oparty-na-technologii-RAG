"""
Test end-to-end na działającym stosie: API + workery (kolejki extract i embed) + Postgres + Redis + atrapa Ollamy.
Uruchomienie: BASE_URL=http://localhost:8100 FIXTURES=/ścieżka pytest -x tests/test_e2e.py
"""
import json
import os
import subprocess
import sys
import time
import uuid

import httpx
import pytest

BASE = os.environ.get("BASE_URL", "http://localhost:8100") + "/api"
FIX = os.environ["FIXTURES"]
FAIL_FLAG = os.environ.get("FAKE_OLLAMA_FAIL_FLAG", "/tmp/fake_ollama_fail")
RUN = uuid.uuid4().hex[:6]


def cli(*args):
    r = subprocess.run([sys.executable, "-m", "app.cli", *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def login(email, password):
    r = httpx.post(f"{BASE}/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def ask(headers, question, **kw):
    events, ev = [], None
    with httpx.stream("POST", f"{BASE}/ask", headers=headers, json={"question": question, **kw}, timeout=60) as r:
        if r.status_code != 200:
            r.read()
            return r.status_code, r.json()
        for line in r.iter_lines():
            if line.startswith("event: "):
                ev = line[7:]
            elif line.startswith("data: "):
                events.append((ev, json.loads(line[6:])))
    kinds = [e for e, _ in events]
    assert kinds[0] == "sources" and kinds[-1] in ("done", "error"), kinds
    return 200, {"answer": "".join(d["text"] for e, d in events if e == "token"),
                 "sources": events[0][1], "error": next((d for e, d in events if e == "error"), None)}


def wait(headers, doc_id, statuses, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = httpx.get(f"{BASE}/documents/{doc_id}", headers=headers).json()
        if d["status"] in statuses:
            return d
        time.sleep(0.4)
    raise AssertionError(f"{d['status']} ({d.get('step')}, {d.get('error')}) zamiast {statuses}")


def upload(headers, cid, *names):
    return httpx.post(f"{BASE}/collections/{cid}/documents", headers=headers,
                      files=[("files", (n, open(os.path.join(FIX, n), "rb"))) for n in names])


@pytest.fixture(scope="module")
def env():
    admin = login("admin@firma.pl", "adminadmin1")
    hr, fin = f"HR-{RUN}", f"Finanse-{RUN}"
    alice, bob, carol = (f"{n}-{RUN}@firma.pl" for n in ("alice", "bob", "carol"))
    cli("create-user", alice, "--name", "Alice", "--password", "alicepass1")
    cli("create-user", bob, "--name", "Bob", "--password", "bobpass123")
    r = httpx.post(f"{BASE}/admin/users", headers=admin,
                   json={"email": carol, "full_name": "Carol", "password": "carolpass1"})
    assert r.status_code == 201
    cli("create-collection", hr)
    assert httpx.post(f"{BASE}/collections", headers=admin, json={"name": fin}).status_code == 201
    cli("grant", hr, alice, "--level", "review")
    cols = {c["name"]: c["id"] for c in httpx.get(f"{BASE}/collections", headers=admin).json()}
    r = httpx.put(f"{BASE}/collections/{cols[hr]}/grants", headers=admin, json={"user": bob, "level": "read"})
    assert r.status_code == 200
    return {"admin": admin, "hr": cols[hr], "fin": cols[fin], "alice": login(alice, "alicepass1"),
            "bob": login(bob, "bobpass123"), "carol": login(carol, "carolpass1"), "carol_email": carol,
            "bob_email": bob}


def test_access(env):
    me = httpx.get(f"{BASE}/me", headers=env["bob"]).json()
    assert [(c["id"], c["level"]) for c in me["collections"]] == [(env["hr"], "read")]
    assert httpx.get(f"{BASE}/collections", headers=env["carol"]).json() == []
    assert httpx.get(f"{BASE}/collections/{env['hr']}/documents", headers=env["carol"]).status_code == 404
    assert httpx.get(f"{BASE}/admin/users", headers=env["alice"]).status_code == 403
    assert httpx.post(f"{BASE}/collections", headers=env["alice"], json={"name": "x"}).status_code == 403
    assert httpx.get(f"{BASE}/me").status_code == 401
    assert upload(env["bob"], env["hr"], "budzet_marketingu.pdf").status_code == 403
    assert upload(env["carol"], env["hr"], "budzet_marketingu.pdf").status_code == 404
    assert upload(env["alice"], env["fin"], "budzet_marketingu.pdf").status_code == 404


def test_pipeline_with_review(env):
    r = upload(env["alice"], env["hr"], "regulamin_urlopow.pdf")
    assert r.status_code == 201, r.text
    doc_id = r.json()["created"][0]["id"]
    dup = upload(env["alice"], env["hr"], "regulamin_urlopow.pdf").json()
    assert dup["created"] == [] and "już jest" in dup["rejected"][0]["reason"]

    d = wait(env["alice"], doc_id, {"awaiting_review", "failed"})
    assert d["status"] == "awaiting_review" and d["pending_images"] == 1
    queue = httpx.get(f"{BASE}/collections/{env['hr']}/review", headers=env["alice"]).json()
    assert len(queue) == 1 and queue[0]["ai_suggestion"].startswith("Podpowiedź AI")
    img = queue[0]["id"]

    assert httpx.get(f"{BASE}/collections/{env['hr']}/review", headers=env["bob"]).status_code == 403
    assert httpx.get(f"{BASE}/images/{img}/file", headers=env["bob"]).status_code == 403
    assert httpx.get(f"{BASE}/images/{img}/file", headers=env["carol"]).status_code == 404
    png = httpx.get(f"{BASE}/images/{img}/file", headers=env["alice"])
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"

    assert httpx.post(f"{BASE}/images/{img}", headers=env["alice"], json={"description": " "}).status_code == 400
    desc = ("Wykres słupkowy pokazuje liczbę dni urlopu wypoczynkowego w zależności od stażu pracy: "
            "dwadzieścia dni poniżej dziesięciu lat oraz dwadzieścia sześć dni powyżej dziesięciu lat stażu.")
    r = httpx.post(f"{BASE}/images/{img}", headers=env["alice"], json={"description": desc}).json()
    assert r["pending_images"] == 0
    d = wait(env["alice"], doc_id, {"ready", "failed"})
    assert d["status"] == "ready" and d["chunk_count"] == 2, d
    env.update(hr_doc=doc_id, hr_img=img)


def test_many_documents_in_parallel(env):
    """Kilka dokumentów naraz: rozchodzą się po wielu workerach extract, embedding w osobnej kolejce."""
    r = upload(env["admin"], env["fin"], "budzet_marketingu.pdf", "onboarding.docx")
    ids = [d["id"] for d in r.json()["created"]]
    assert len(ids) == 2
    for doc_id in ids:
        d = wait(env["admin"], doc_id, {"ready", "failed"})
        assert d["status"] == "ready" and d["chunk_count"] == 1, d
    env.update(fin_doc=ids[0], fin_docx=ids[1])


def test_upload_rejections(env):
    files = [("files", ("../../etc/evil.pdf", open(os.path.join(FIX, "budzet_marketingu.pdf"), "rb"))),
             ("files", ("notes.txt", b"hello"))]
    r = httpx.post(f"{BASE}/collections/{env['hr']}/documents", headers=env["alice"], files=files).json()
    assert [c["filename"] for c in r["created"]] == ["evil.pdf"]
    assert r["rejected"][0]["filename"] == "notes.txt"
    assert httpx.delete(f"{BASE}/documents/{r['created'][0]['id']}", headers=env["alice"]).status_code == 204


def test_ask_acl(env):
    status, r = ask(env["bob"], "Ile dni urlopu przysługuje pracownikowi ze stażem dziesięć lat?")
    assert status == 200 and r["error"] is None, r
    assert {s["collection_id"] for s in r["sources"]} == {env["hr"]}
    assert "regulamin_urlopow.pdf" in r["answer"]
    assert any(s["block_type"] == "image_description" for s in r["sources"])
    status, r = ask(env["bob"], "Jaki jest budżet działu marketingu na kampanie reklamowe?")
    assert all(s["collection_id"] != env["fin"] for s in r["sources"])
    status, r = ask(env["admin"], "Jaki jest budżet działu marketingu na kampanie reklamowe?")
    assert r["sources"][0]["source_file"] == "budzet_marketingu.pdf"
    assert ask(env["bob"], "budżet", collection_ids=[env["fin"]])[0] == 403
    assert ask(env["carol"], "urlop")[0] == 403
    status, r = ask(env["admin"], "Ile dni urlopu przysługuje pracownikowi?", collection_ids=[env["fin"]])
    assert all(s["collection_id"] == env["fin"] for s in r["sources"])


def test_edit_description_reindexes(env):
    new = ("Diagram przedstawia zasady urlopu na żądanie: cztery dni w roku kalendarzowym, "
           "zgłaszane najpóźniej w dniu rozpoczęcia urlopu do bezpośredniego przełożonego.")
    httpx.post(f"{BASE}/images/{env['hr_img']}", headers=env["alice"], json={"description": new})
    wait(env["alice"], env["hr_doc"], {"ready"})
    status, r = ask(env["admin"], "urlop na żądanie zgłaszane w dniu rozpoczęcia")
    assert any("na żądanie" in s["excerpt"] for s in r["sources"])


def test_reindex(env):
    r = httpx.post(f"{BASE}/collections/{env['hr']}/reindex", headers=env["admin"]).json()
    assert env["hr_doc"] in r["queued"]
    assert httpx.post(f"{BASE}/collections/{env['hr']}/reindex", headers=env["alice"]).status_code == 403
    for d in r["queued"]:
        assert wait(env["admin"], d, {"ready", "failed"})["status"] == "ready"


def test_stale_job_is_ignored(env):
    """Zdublowane / przestarzałe zadanie (stary job_id) nie może nic nadpisać."""
    sys.path.insert(0, os.getcwd())
    from app.worker import embed_document
    before = httpx.get(f"{BASE}/documents/{env['fin_doc']}", headers=env["admin"]).json()
    embed_document.delay(env["fin_doc"], "stary-job-id")
    time.sleep(3)
    after = httpx.get(f"{BASE}/documents/{env['fin_doc']}", headers=env["admin"]).json()
    assert after["status"] == "ready" and after["updated_at"] == before["updated_at"]


def test_failure_and_retry(env):
    open(FAIL_FLAG, "w").close()
    try:
        doc = upload(env["admin"], env["fin"], "regulamin_urlopow.pdf").json()["created"][0]["id"]
        d = wait(env["admin"], doc, {"awaiting_review"})        # ekstrakcja bez Ollamy działa
        img = httpx.get(f"{BASE}/collections/{env['fin']}/review", headers=env["admin"]).json()[0]["id"]
        assert img and httpx.post(f"{BASE}/images/{img}", headers=env["admin"], json={"skip": True}).status_code == 200
        d = wait(env["admin"], doc, {"failed"}, timeout=60)
        assert "Embedding" in d["error"]
    finally:
        os.remove(FAIL_FLAG)
    r = httpx.post(f"{BASE}/documents/{doc}/retry", headers=env["admin"]).json()
    assert r["status"] == "embedding"                             # bez ponownej ekstrakcji i review
    d = wait(env["admin"], doc, {"ready", "failed"})
    assert d["status"] == "ready" and d["chunk_count"] == 1       # obraz pominięty -> tylko tekst
    assert httpx.post(f"{BASE}/documents/{doc}/retry", headers=env["admin"]).status_code == 409


def test_delete_document(env):
    assert httpx.delete(f"{BASE}/documents/{env['fin_doc']}", headers=env["bob"]).status_code == 404
    assert httpx.delete(f"{BASE}/documents/{env['fin_doc']}", headers=env["admin"]).status_code == 204
    status, r = ask(env["admin"], "Jaki jest budżet działu marketingu na kampanie reklamowe?",
                    collection_ids=[env["fin"]])
    assert all(s["source_file"] != "budzet_marketingu.pdf" for s in r["sources"])


def test_grants_api(env):
    grants = httpx.get(f"{BASE}/collections/{env['hr']}/grants", headers=env["admin"]).json()
    assert {g["level"] for g in grants} == {"read", "review"}
    bob_id = next(g["user_id"] for g in grants if g["email"] == env["bob_email"])
    assert httpx.delete(f"{BASE}/collections/{env['hr']}/grants/{bob_id}", headers=env["admin"]).status_code == 204
    assert httpx.get(f"{BASE}/me", headers=env["bob"]).json()["collections"] == []
    assert ask(env["bob"], "urlop")[0] == 403


def test_tokens_and_users(env):
    r = httpx.post(f"{BASE}/auth/change-password", headers=env["carol"],
                   json={"current_password": "carolpass1", "new_password": "carolpass2"})
    assert r.status_code == 200
    assert httpx.get(f"{BASE}/me", headers=env["carol"]).status_code == 401
    new = {"Authorization": f"Bearer {r.json()['access_token']}"}
    users = {u["email"]: u for u in httpx.get(f"{BASE}/admin/users", headers=env["admin"]).json()}
    uid = users[env["carol_email"]]["id"]
    assert httpx.patch(f"{BASE}/admin/users/{uid}", headers=env["admin"], json={"is_active": False}).status_code == 200
    assert httpx.get(f"{BASE}/me", headers=new).status_code == 403
    assert httpx.post(f"{BASE}/admin/users", headers=env["admin"],
                      json={"email": f"x-{RUN}@firma.pl", "password": "short"}).status_code == 400
    me = httpx.get(f"{BASE}/me", headers=env["admin"]).json()
    assert httpx.delete(f"{BASE}/admin/users/{me['id']}", headers=env["admin"]).status_code == 400
    assert httpx.delete(f"{BASE}/admin/users/{uid}", headers=env["admin"]).status_code == 204


def test_login_rate_limit():
    codes = [httpx.post(f"{BASE}/auth/login", json={"email": f"nobody-{RUN}@firma.pl", "password": "x"}).status_code
             for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[-1] == 429


def test_delete_collection(env):
    assert httpx.delete(f"{BASE}/collections/{env['hr']}", headers=env["admin"]).status_code == 204
    assert httpx.get(f"{BASE}/documents/{env['hr_doc']}", headers=env["admin"]).status_code == 404


def test_openapi_and_review_page():
    paths = httpx.get(f"{BASE}/openapi.json").json()["paths"]
    assert {"/api/ask", "/api/me", "/api/images/{image_id}", "/api/collections/{collection_id}/review"} <= set(paths)
    page = httpx.get(BASE.removesuffix("/api") + "/review")
    assert page.status_code == 200 and "Review obrazów" in page.text
