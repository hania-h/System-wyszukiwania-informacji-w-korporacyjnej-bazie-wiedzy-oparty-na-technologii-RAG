"use client";
import { useState, useEffect, useRef, useCallback } from "react";
import type { CSSProperties } from "react";
import { useRouter } from "next/navigation";
import {
  tokens, Me, CollectionInfo, Doc, DocStatus, ReviewImage, GrantInfo, UserItem, AuditEntry, Level,
  listCollections, createCollection, renameCollection, deleteCollection, reindexCollection,
  listGrants, setGrant, revokeGrant, listDocuments, uploadDocuments, deleteDocument, retryDocument,
  reviewQueue, reviewBatch, imageUrl, listUsers, createUser, updateUser, deleteUser, auditLog,
} from "@/lib/api";
import { requireAuth } from "@/lib/auth";
import styles from "./page.module.css";

type Tab = "collections" | "users" | "audit";

const ACCEPT = ".pdf,.docx,.xlsx";
const PROCESSING: DocStatus[] = ["queued", "extracting", "embedding"];

const AUDIT_ACTION_LABELS: Record<string, string> = {
  "collection.create": "Utworzono kolekcję",
  "collection.rename": "Zmieniono nazwę kolekcji",
  "collection.delete": "Usunięto kolekcję",
  "collection.reindex": "Reindeks kolekcji",
  "grant.set": "Nadano dostęp",
  "grant.revoke": "Odebrano dostęp",
  "document.upload": "Wgrano dokument",
  "document.delete": "Usunięto dokument",
  "document.retry": "Ponowiono przetwarzanie",
  "image.approve": "Zatwierdzono opis obrazu",
  "image.skip": "Pominięto obraz",
  "user.create": "Utworzono konto",
  "user.update": "Zmieniono konto",
  "user.delete": "Usunięto konto",
};

const AUDIT_FILTER_CONTROL_STYLE: CSSProperties = {
  height: 32, fontSize: 13, padding: "0 10px", border: "1px solid #d5d5d5", borderRadius: 6,
  background: "#fff", color: "#333", boxSizing: "border-box", fontFamily: "inherit",
};

const now = () => new Date().toLocaleTimeString("pl-PL");
const errMsg = (e: unknown) => (e instanceof Error ? e.message : "Błąd");

function statusView(d: Doc): { label: string; cls: string } {
  if (PROCESSING.includes(d.status)) return { label: "przetwarzanie", cls: styles.b_pending };
  if (d.status === "awaiting_review") return { label: `wymaga opisu obrazów (${d.pending_images ?? "?"})`, cls: styles.b_moderator };
  if (d.status === "ready") return { label: "zaindeksowany", cls: styles.b_indexed };
  return { label: "błąd", cls: styles.b_disabled };
}

function describe(d: Doc): string {
  if (d.status === "failed") return `BŁĄD: ${d.error ?? "nieznany"}`;
  if (d.status === "ready") return d.step ?? "zaindeksowany";
  if (d.status === "awaiting_review") return `czeka na opis obrazów (${d.pending_images ?? 0})`;
  return d.step ?? d.status;
}


function ConfirmModal({ title, desc, onConfirm, onCancel }: {
  title: string; desc: string; onConfirm: (pw: string) => Promise<void>; onCancel: () => void;
}) {
  const [pw, setPw] = useState(""); const [err, setErr] = useState(""); const [loading, setLoading] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { ref.current?.focus(); }, []);
  async function submit() {
    setErr(""); setLoading(true);
    try { await onConfirm(pw); } catch (e) { setErr(errMsg(e)); } finally { setLoading(false); }
  }
  return (
    <div className={styles.overlay}>
      <div className={styles.modal}>
        <h3 className={styles.modalTitle}>{title}</h3>
        <p className={styles.modalDesc}>{desc}</p>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <input ref={ref} className={styles.modalInput} type="password" placeholder="Twoje hasło..." value={pw}
            onChange={e => setPw(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && pw && !loading) submit(); }} />
          {err && <p className={styles.modalErr}>{err}</p>}
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button type="button" className={styles.btn} onClick={onCancel}>Anuluj</button>
            <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={loading || !pw} onClick={submit}>
              {loading ? "Sprawdzanie..." : "Potwierdź"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}


function InputModal({ title, desc, initial = "", type = "text", placeholder, onSubmit, onCancel }: {
  title: string; desc: string; initial?: string; type?: "text" | "password"; placeholder?: string;
  onSubmit: (value: string) => Promise<void>; onCancel: () => void;
}) {
  const [value, setValue] = useState(initial); const [err, setErr] = useState(""); const [loading, setLoading] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { ref.current?.focus(); ref.current?.select(); }, []);
  async function submit() {
    setErr(""); setLoading(true);
    try { await onSubmit(value.trim()); } catch (e) { setErr(errMsg(e)); } finally { setLoading(false); }
  }
  return (
    <div className={styles.overlay}>
      <div className={styles.modal}>
        <h3 className={styles.modalTitle}>{title}</h3>
        <p className={styles.modalDesc}>{desc}</p>
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <input ref={ref} className={styles.modalInput} type={type} placeholder={placeholder} value={value}
            onChange={e => setValue(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && value.trim() && !loading) submit(); }} />
          {err && <p className={styles.modalErr}>{err}</p>}
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button type="button" className={styles.btn} onClick={onCancel}>Anuluj</button>
            <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={loading || !value.trim()} onClick={submit}>
              {loading ? "Zapisywanie..." : "Dalej"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

type ModalState =
  | { kind: "confirm"; title: string; desc: string; onConfirm: (pw: string) => Promise<void> }
  | { kind: "input"; title: string; desc: string; initial?: string; type?: "text" | "password"; placeholder?: string; onSubmit: (v: string) => Promise<void> };

// =========================================================================== strona

export default function AdminPage() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<Tab>("collections");
  const [collections, setCollections] = useState<CollectionInfo[]>([]);
  const [selectedCol, setSelectedCol] = useState<string | null>(null);
  const [users, setUsers] = useState<UserItem[]>([]);
  const [newCol, setNewCol] = useState("");
  const [modal, setModal] = useState<ModalState | null>(null);
  const [logs, setLogs] = useState<Record<string, string[]>>({});

  const refreshCollections = useCallback(async () => {
    const cols = await listCollections();
    // Panel pokazuje kolekcje, którymi można zarządzać (admin: wszystkie, user: z poziomem review)
    const manageable = cols.filter(c => c.level === "review");
    setCollections(manageable);
    setSelectedCol(prev => (prev && manageable.some(c => c.id === prev)) ? prev : manageable[0]?.id ?? null);
    return manageable;
  }, []);

  const refreshUsers = useCallback(async () => { setUsers(await listUsers()); }, []);

  useEffect(() => {
    requireAuth(router, "panel").then(u => {
      if (!u) return;
      setMe(u);
      refreshCollections();
      if (u.is_admin) refreshUsers();
    });
  }, [router, refreshCollections, refreshUsers]);

  const appendLog = useCallback((colId: string, lines: string[]) => {
    setLogs(prev => ({ ...prev, [colId]: [...(prev[colId] ?? []), ...lines].slice(-500) }));
  }, []);

  function confirmPw(title: string, desc: string, action: (pw: string) => Promise<void>) {
    setModal({ kind: "confirm", title, desc, onConfirm: async pw => { await action(pw); setModal(null); } });
  }
  function askInput(opts: Omit<Extract<ModalState, { kind: "input" }>, "kind" | "onSubmit">, action: (v: string) => Promise<void>) {
    setModal({ kind: "input", ...opts, onSubmit: async v => { await action(v); } });
  }

  function handleLogout() {
    if (!window.confirm("Wylogować się?")) return;
    tokens.clear();
    router.replace("/login");
  }

  async function handleCreateCol() {
    const name = newCol.trim();
    if (!name) return;
    try {
      const created = await createCollection(name);
      setNewCol("");
      await refreshCollections();
      setSelectedCol(created.id);
    } catch (e) { alert(errMsg(e)); }
  }

  function handleRenameCol(c: CollectionInfo) {
    askInput({ title: "Zmień nazwę kolekcji", desc: `Nowa nazwa dla „${c.name}”:`, initial: c.name }, async name => {
      if (name === c.name) { setModal(null); return; }
      confirmPw("Potwierdź zmianę nazwy", `Zmienić nazwę „${c.name}” na „${name}”?`, async pw => {
        await renameCollection(c.id, name, pw);
        await refreshCollections();
      });
    });
  }

  function handleDeleteCol(c: CollectionInfo) {
    const docs = Object.values(c.documents).reduce((a, b) => a + b, 0);
    confirmPw("Usuń kolekcję", `Usunąć kolekcję „${c.name}” razem z ${docs} dokumentami i indeksem? Tej operacji nie można cofnąć.`, async pw => {
      await deleteCollection(c.id, pw);
      setLogs(prev => { const n = { ...prev }; delete n[c.id]; return n; });
      await refreshCollections();
    });
  }

  if (!me) return null;
  const isAdmin = me.is_admin;
  const allowedTabs: Tab[] = isAdmin ? ["collections", "users", "audit"] : ["collections"];
  const col = collections.find(c => c.id === selectedCol) ?? null;

  return (
    <div className={styles.page}>
      {modal?.kind === "confirm" && <ConfirmModal {...modal} onCancel={() => setModal(null)} />}
      {modal?.kind === "input" && <InputModal {...modal} onCancel={() => setModal(null)} />}
      <header className={styles.header}>
        <h1 className={styles.logo} onClick={() => router.push("/chat")} style={{ cursor: "pointer" }}>firmowyGPT</h1>
        <div className={styles.headerActions}>
          <span style={{ fontSize: 12, color: "#999", alignSelf: "center" }}>{me.email}{isAdmin ? " · admin" : ""}</span>
          <a href="/chat" className={styles.btn}>Chat</a>
          <button className={styles.btn} onClick={handleLogout}>Wyloguj</button>
        </div>
      </header>

      <main className={styles.main}>
        {allowedTabs.length > 1 && (
          <nav className={styles.tabs}>
            {allowedTabs.map(t => (
              <button key={t} className={`${styles.tab} ${tab === t ? styles.tabActive : ""}`} onClick={() => setTab(t)}>
                {t === "collections" ? "Kolekcje" : t === "users" ? "Użytkownicy" : "Historia"}
              </button>
            ))}
          </nav>
        )}

        <div style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden" }}>
          {tab === "collections" && (
            <div className={styles.colLayout}>
              <aside className={styles.colSidebar}>
                {collections.map(c => (
                  <button key={c.id} className={`${styles.sidebarItem} ${selectedCol === c.id ? styles.sidebarActive : ""}`}
                    onClick={() => setSelectedCol(c.id)} title={c.name}>
                    {c.name}
                  </button>
                ))}
                {collections.length === 0 && <div className={styles.empty} style={{ padding: 12 }}>Brak kolekcji.</div>}
                {isAdmin && (
                  <div className={styles.sidebarNew}>
                    <input className={styles.sidebarInput} placeholder="Nowa kolekcja..." value={newCol}
                      onChange={e => setNewCol(e.target.value)} onKeyDown={e => e.key === "Enter" && handleCreateCol()} />
                    <button className={styles.sidebarAdd} disabled={!newCol.trim()} onClick={handleCreateCol}>+</button>
                  </div>
                )}
              </aside>

              {col ? (
                <CollectionPanel key={col.id} col={col} me={me} users={users}
                  logs={logs[col.id] ?? []} appendLog={lines => appendLog(col.id, lines)}
                  clearLog={() => setLogs(prev => ({ ...prev, [col.id]: [] }))}
                  confirmPw={confirmPw} onRename={() => handleRenameCol(col)} onDelete={() => handleDeleteCol(col)}
                  onChanged={refreshCollections} />
              ) : (
                <div className={styles.colDetail}>
                  <div className={styles.empty} style={{ paddingTop: 40 }}>
                    {isAdmin ? "Wybierz kolekcję lub utwórz nową." : "Nie masz uprawnień do zarządzania żadną kolekcją."}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "users" && isAdmin && (
            <UsersTab me={me} users={users} refresh={refreshUsers} confirmPw={confirmPw} askInput={askInput} closeModal={() => setModal(null)} />
          )}

          {tab === "audit" && isAdmin && <AuditTab collections={collections} />}
        </div>
      </main>
    </div>
  );
}


function CollectionPanel({ col, me, users, logs, appendLog, clearLog, confirmPw, onRename, onDelete, onChanged }: {
  col: CollectionInfo; me: Me; users: UserItem[]; logs: string[];
  appendLog: (lines: string[]) => void; clearLog: () => void;
  confirmPw: (title: string, desc: string, action: (pw: string) => Promise<void>) => void;
  onRename: () => void; onDelete: () => void; onChanged: () => Promise<unknown>;
}) {
  const isAdmin = me.is_admin;
  const [docs, setDocs] = useState<Doc[]>([]);
  const [grants, setGrants] = useState<GrantInfo[]>([]);
  const [queue, setQueue] = useState<ReviewImage[]>([]);
  const [staged, setStaged] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [newGrantUser, setNewGrantUser] = useState("");
  const [newGrantLevel, setNewGrantLevel] = useState<Level>("read");
  const [pollKey, setPollKey] = useState(0);
  const logBoxRef = useRef<HTMLDivElement>(null);
  const pendingSigRef = useRef("");
  const appendLogRef = useRef(appendLog);
  const onChangedRef = useRef(onChanged);
  appendLogRef.current = appendLog;
  onChangedRef.current = onChanged;

  const refreshGrants = useCallback(async () => { if (isAdmin) setGrants(await listGrants(col.id)); }, [col.id, isAdmin]);
  const refreshQueue = useCallback(async () => { setQueue(await reviewQueue(col.id)); }, [col.id]);

  useEffect(() => { refreshGrants(); refreshQueue(); }, [refreshGrants, refreshQueue]);
  useEffect(() => { if (logBoxRef.current) logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight; }, [logs]);

  // Odświeżanie listy dokumentów + live log. Częściej, gdy coś się przetwarza.
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const prev = new Map<string, string>();
    let first = true;
    async function tick() {
      let busy = false;
      try {
        const list = await listDocuments(col.id);
        if (stopped) return;
        setDocs(list);
        const lines: string[] = [];
        for (const d of list) {
          const sig = `${d.status}|${d.step ?? ""}|${d.error ?? ""}|${d.pending_images ?? 0}`;
          const changed = prev.get(d.id) !== sig;
          if (changed && (!first || PROCESSING.includes(d.status))) lines.push(`${now()}  ${d.filename}: ${describe(d)}`);
          prev.set(d.id, sig);
        }
        if (lines.length) appendLogRef.current(lines);
        busy = list.some(d => PROCESSING.includes(d.status));
        const pendingSig = list.filter(d => d.status === "awaiting_review").map(d => `${d.id}:${d.pending_images}`).join(",");
        if (pendingSig !== pendingSigRef.current) { pendingSigRef.current = pendingSig; refreshQueue(); }
        if (!first && !busy && lines.some(l => l.includes("Zaindeksowano"))) onChangedRef.current();
        first = false;
      } catch { /* chwilowy błąd sieci: spróbuj ponownie */ }
      if (!stopped) timer = setTimeout(tick, busy ? 1500 : 6000);
    }
    tick();
    return () => { stopped = true; clearTimeout(timer); };
  }, [col.id, pollKey, refreshQueue]);

  function addFiles(list: FileList | File[]) {
    // Kopia od razu: FileList z <input> jest "żywa" i znika po wyczyszczeniu pola.
    const picked = Array.from(list);
    setUploadMsg(null);
    setStaged(prev => {
      const all = [...prev];
      for (const f of picked) {
        if (!all.some(x => x.name === f.name && x.size === f.size)) all.push(f);
      }
      return all;
    });
  }

  async function handleUpload() {
    if (!staged.length) return;
    setUploading(true); setUploadMsg(null);
    try {
      const r = await uploadDocuments(col.id, staged);
      const parts = [`Dodano: ${r.created.length}`];
      if (r.replaced.length) parts.push(`zastąpiono nieudane: ${r.replaced.join(", ")}`);
      if (r.rejected.length) parts.push(`odrzucono: ${r.rejected.map(x => `${x.filename} (${x.reason})`).join(", ")}`);
      setUploadMsg({ text: parts.join(" · "), error: r.created.length === 0 });
      appendLog(r.created.map(d => `${now()}  ${d.filename}: wgrano, w kolejce`));
      setStaged([]);
      setPollKey(k => k + 1);
      onChanged();
    } catch (e) {
      setUploadMsg({ text: errMsg(e), error: true });
    } finally {
      setUploading(false);
    }
  }

  function handleDeleteDoc(d: Doc) {
    const busy = PROCESSING.includes(d.status);
    confirmPw(busy ? "Zatrzymaj i usuń" : "Usuń dokument",
      busy ? `Zatrzymać przetwarzanie „${d.filename}” i usunąć dokument razem z dotychczasowym postępem?`
           : `Usunąć „${d.filename}” razem z indeksem? Tej operacji nie można cofnąć.`,
      async pw => {
        await deleteDocument(d.id, pw);
        appendLog([`${now()}  ${d.filename}: ${busy ? "zatrzymano i usunięto" : "usunięto"}`]);
        setPollKey(k => k + 1);
        onChanged();
      });
  }

  async function handleRetry(d: Doc) {
    try {
      await retryDocument(d.id);
      appendLog([`${now()}  ${d.filename}: ponowienie`]);
      setPollKey(k => k + 1);
    } catch (e) { alert(errMsg(e)); }
  }

  async function handleReindex() {
    if (!window.confirm(`Przeliczyć indeks wszystkich gotowych dokumentów w „${col.name}”? Opisy obrazów zostają.`)) return;
    try {
      const r = await reindexCollection(col.id);
      appendLog([`${now()}  Reindeks: ${r.queued.length} dokumentów w kolejce`]);
      setPollKey(k => k + 1);
    } catch (e) { alert(errMsg(e)); }
  }

  async function handleGrant(email: string, level: Level) {
    try { await setGrant(col.id, email, level); await refreshGrants(); setNewGrantUser(""); }
    catch (e) { alert(errMsg(e)); }
  }

  async function handleRevoke(g: GrantInfo) {
    if (!window.confirm(`Odebrać ${g.email} dostęp do „${col.name}”?`)) return;
    try { await revokeGrant(col.id, g.user_id); await refreshGrants(); }
    catch (e) { alert(errMsg(e)); }
  }

  const processing = docs.filter(d => PROCESSING.includes(d.status)).length;
  const grantCandidates = users.filter(u => u.is_active && !u.is_admin && !grants.some(g => g.user_id === u.id));

  return (
    <div className={styles.colDetail}>
      <div className={styles.colDetailHeader}>
        <h2 className={styles.colDetailName}>{col.name}</h2>
        {isAdmin && (
          <div style={{ display: "flex", gap: 8 }}>
            <button className={styles.btnSm} onClick={handleReindex}>Reindeks</button>
            <button className={styles.btnSm} onClick={onRename}>Zmień nazwę</button>
            <button className={`${styles.btnSm} ${styles.btnRed}`} onClick={onDelete}>Usuń kolekcję</button>
          </div>
        )}
      </div>

      {isAdmin && (
        <section className={styles.section}>
          <h3 className={styles.sectionTitle}>Dostęp</h3>
          <p className={styles.hint}>read: pytania w czacie · review: także wgrywanie, usuwanie i opisywanie obrazów. Administratorzy mają dostęp zawsze.</p>
          <div className={styles.list}>
            {grants.length === 0 && <div className={styles.empty}>Nikt poza administratorami nie ma dostępu.</div>}
            {grants.map(g => (
              <div key={g.user_id} className={styles.row}>
                <span className={styles.rowEmail}>{g.email}</span>
                <select className={styles.sel} value={g.level} onChange={e => handleGrant(g.email, e.target.value as Level)}>
                  <option value="read">read</option><option value="review">review</option>
                </select>
                <button className={`${styles.btnSm} ${styles.btnRed}`} onClick={() => handleRevoke(g)}>Usuń</button>
              </div>
            ))}
          </div>
          <div style={{ display: "flex", gap: 6, marginTop: 8, alignItems: "center" }}>
            <select className={styles.sel} value={newGrantUser} onChange={e => setNewGrantUser(e.target.value)}>
              <option value="">+ dodaj użytkownika</option>
              {grantCandidates.map(u => <option key={u.id} value={u.email}>{u.email}</option>)}
            </select>
            <select className={styles.sel} value={newGrantLevel} onChange={e => setNewGrantLevel(e.target.value as Level)}>
              <option value="read">read</option><option value="review">review</option>
            </select>
            <button className={styles.btnSm} disabled={!newGrantUser} onClick={() => handleGrant(newGrantUser, newGrantLevel)}>Dodaj</button>
          </div>
        </section>
      )}

      <section className={styles.section}>
        <h3 className={styles.sectionTitle}>Dokumenty ({docs.length})</h3>
        <div className={styles.docList}>
          {docs.length === 0 && <div className={styles.empty}>Brak dokumentów.</div>}
          {docs.map(d => {
            const st = statusView(d);
            const busy = PROCESSING.includes(d.status);
            return (
              <div key={d.id} className={styles.docItem} style={{ flexWrap: "wrap" }}>
                <span className={styles.docName} title={d.filename}>{d.filename}</span>
                <span className={`${styles.badge} ${st.cls}`}>{st.label}</span>
                {d.status === "failed" && <button className={styles.btnSm} onClick={() => handleRetry(d)}>Ponów</button>}
                <button className={styles.btnDel} title={busy ? "Zatrzymaj i usuń" : "Usuń dokument"} onClick={() => handleDeleteDoc(d)}>✕</button>
                {(busy || d.status === "failed") && (
                  <div style={{ flexBasis: "100%", fontSize: 11, color: d.status === "failed" ? "#c00" : "#999", paddingLeft: 2 }}>
                    {d.status === "failed" ? d.error : d.step}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>

      <section className={styles.section}>
        <h3 className={styles.sectionTitle}>Dodaj dokumenty</h3>
        <div className={styles.dropZone}
          onClick={() => document.getElementById("col-file-input")?.click()}
          onDragOver={e => e.preventDefault()}
          onDrop={e => { e.preventDefault(); addFiles(e.dataTransfer.files); }}>
          {staged.length === 0
            ? <span className={styles.dropLabel}>Przeciągnij pliki lub kliknij, aby wybrać (można dodawać kilka razy)</span>
            : staged.map((f, i) => (
              <span key={`${f.name}-${i}`} className={styles.chip}>
                {f.name}
                <button onClick={e => { e.stopPropagation(); setStaged(prev => prev.filter((_, j) => j !== i)); }}>✕</button>
              </span>
            ))}
        </div>
        <input id="col-file-input" type="file" accept={ACCEPT} multiple style={{ display: "none" }}
          onChange={e => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
        <div style={{ marginTop: 10, display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <button className={`${styles.btn} ${styles.btnPrimary}`} onClick={handleUpload} disabled={!staged.length || uploading}>
            {uploading ? "Wgrywanie..." : `Wgraj i przetwórz${staged.length ? ` (${staged.length})` : ""}`}
          </button>
          {staged.length > 0 && !uploading && <button className={styles.btn} onClick={() => setStaged([])}>Wyczyść listę</button>}
          {processing > 0 && <span className={styles.pipelineMsg}>Przetwarzanie: {processing}</span>}
        </div>
        {uploadMsg && <div style={{ fontSize: 13, marginTop: 8, color: uploadMsg.error ? "#c00" : "#2a7a3b" }}>{uploadMsg.text}</div>}
        {processing > 0 && <div className={styles.progressWrap} style={{ marginTop: 10 }}><div className={styles.progressBar} /></div>}
        {logs.length > 0 && (
          <>
            <div ref={logBoxRef} className={styles.logBox}>{logs.join("\n")}</div>
            <button className={styles.btnSm} style={{ marginTop: 6 }} onClick={clearLog}>Wyczyść log</button>
          </>
        )}
      </section>

      {queue.length > 0 && (
        <section className={styles.section}>
          <h3 className={styles.sectionTitle}>Review obrazów ({queue.length})</h3>
          <p style={{ fontSize: 12, color: "#888", marginBottom: 12 }}>
            Opisz albo pomiń każdy obraz. Możesz zapisywać pojedynczo albo wszystko naraz. Dokument przechodzi do indeksowania, gdy wszystkie jego obrazy są gotowe.
          </p>
          <ReviewPanel colId={col.id} items={queue} onDone={async () => { await refreshQueue(); setPollKey(k => k + 1); }} />
        </section>
      )}
    </div>
  );
}


function ReviewPanel({ colId, items, onDone }: { colId: string; items: ReviewImage[]; onDone: () => Promise<void> }) {
  type Decision = "approve" | "skip";
  const [descs, setDescs] = useState<Record<string, string>>({});
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [images, setImages] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  
  useEffect(() => {
    setDescs(prev => {
      const next: Record<string, string> = {};
      for (const it of items) next[it.id] = prev[it.id] ?? it.description ?? it.ai_suggestion ?? "";
      return next;
    });

    setDecisions(prev => {
      const next: Record<string, Decision> = {};
      for (const it of items) if (prev[it.id]) next[it.id] = prev[it.id];
      return next;
    });
  }, [items]);

  // Obrazy wymagają tokenu: pobierane jako blob, po kolei.
  useEffect(() => {
    let cancelled = false;
    const created: string[] = [];
    (async () => {
      for (const it of items) {
        if (cancelled) break;
        try {
          const url = await imageUrl(it.id);
          created.push(url);
          if (!cancelled) setImages(prev => ({ ...prev, [it.id]: url }));
        } catch { /* brak podglądu */ }
      }
    })();
    return () => { cancelled = true; created.forEach(u => URL.revokeObjectURL(u)); };
  }, [items]);

  
  function toggle(id: string, d: Decision) {
    setErr("");
    if (d === "approve" && !(descs[id] ?? "").trim()) { setErr("Nie można zatwierdzić pustego opisu"); return; }
    setDecisions(prev => {
      const next = { ...prev };
      if (next[id] === d) delete next[id]; else next[id] = d;
      return next;
    });
  }

  
  function edit(id: string, v: string) {
    setDescs(prev => ({ ...prev, [id]: v }));
    setDecisions(prev => {
      if (prev[id] !== "approve") return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
  }

  const decided = items.filter(it => decisions[it.id]);

  async function save() {
    setErr("");
    if (!decided.length) return;
    setBusy(true);
    try {
      await reviewBatch(colId, decided.map(it => decisions[it.id] === "skip"
        ? { image_id: it.id, skip: true }
        : { image_id: it.id, description: (descs[it.id] ?? "").trim() }));
      await onDone();
    } catch (e) { setErr(errMsg(e)); }
    finally { setBusy(false); }
  }

  const btn = (active: boolean, color: string): CSSProperties => ({
    fontSize: 11, fontWeight: 500, padding: "4px 12px", borderRadius: 4, cursor: busy ? "not-allowed" : "pointer",
    fontFamily: "inherit", border: `1px solid ${active ? color : "#d5d5d5"}`,
    background: active ? color : "#fff", color: active ? "#fff" : "#555",
  });

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {items.map(it => {
        const d = decisions[it.id];
        return (
          <div key={it.id} style={{
            border: `1px solid ${d === "approve" ? "#c0e8c8" : "#f0f0f0"}`, borderRadius: 8, padding: 14,
            background: d === "approve" ? "#f0faf0" : d === "skip" ? "#f5f5f5" : "#fafafa", opacity: d === "skip" ? 0.6 : 1,
          }}>
            <div style={{ fontSize: 11, color: "#999", marginBottom: 8 }}>
              {it.filename} · str. {it.page_num ?? "?"} · {it.origin === "vector_rasterized" ? "diagram" : "obraz"}
              {it.width && it.height ? ` · ${it.width}×${it.height}` : ""}
            </div>
            {images[it.id] ? (
              <a href={images[it.id]} target="_blank" rel="noreferrer">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={images[it.id]} alt={`${it.filename}, strona ${it.page_num}`}
                  style={{ maxWidth: "100%", maxHeight: 300, objectFit: "contain", borderRadius: 4, marginBottom: 8, display: "block", cursor: "zoom-in" }} />
              </a>
            ) : (
              <div style={{ height: 80, background: "#f0f0f0", borderRadius: 4, marginBottom: 8, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 12, color: "#bbb" }}>
                Ładowanie...
              </div>
            )}
            <textarea
              style={{ width: "100%", minHeight: 72, fontSize: 12, padding: "6px 8px", border: "1px solid #e0e0e0", borderRadius: 6, fontFamily: "inherit", resize: "vertical", background: d === "skip" ? "#f5f5f5" : "#fff", color: d === "skip" ? "#bbb" : "#1a1a1a", boxSizing: "border-box" }}
              placeholder="Opisz wszystko, co widać: teksty, liczby, elementy i relacje między nimi..."
              value={descs[it.id] ?? ""}
              disabled={d === "skip" || busy}
              onChange={e => edit(it.id, e.target.value)}
            />
            {it.ai_suggestion && d !== "skip" && d !== "approve" && (
              <div style={{ fontSize: 11, color: "#a07000", marginTop: 4 }}>Wstępny opis wygenerowało AI: sprawdź go i zatwierdź.</div>
            )}
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 6 }}>
              <span style={{ fontSize: 12, color: d === "approve" ? "#2a7a3b" : "#999", marginRight: "auto" }}>
                {d === "approve" ? "Opis zatwierdzony" : d === "skip" ? "Pominięty (nie będzie zaindeksowany)" : "Bez decyzji"}
              </span>
              <button style={btn(d === "skip", "#888")} disabled={busy} onClick={() => toggle(it.id, "skip")}>
                {d === "skip" ? "Cofnij pominięcie" : "Pomiń"}
              </button>
              <button style={btn(d === "approve", "#2a7a3b")} disabled={busy} onClick={() => toggle(it.id, "approve")}>
                {d === "approve" ? "Cofnij zatwierdzenie" : "Zatwierdź opis"}
              </button>
            </div>
          </div>
        );
      })}
      {err && <div style={{ fontSize: 13, color: "#c00" }}>{err}</div>}
      <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
        <button
          style={{ fontSize: 12, fontWeight: 500, padding: "8px 18px", background: "#1a1a1a", color: "#fff", border: "none", borderRadius: 6, cursor: busy || !decided.length ? "not-allowed" : "pointer", opacity: busy || !decided.length ? 0.5 : 1 }}
          disabled={busy || !decided.length} onClick={save}>
          {busy ? "Zapisywanie..." : `Zapisz (${decided.length} z ${items.length})`}
        </button>
        {decided.length > 0 && decided.length < items.length && (
          <span style={{ fontSize: 12, color: "#999" }}>Obrazy bez decyzji zostaną w kolejce.</span>
        )}
      </div>
    </div>
  );
}


function UsersTab({ me, users, refresh, confirmPw, askInput, closeModal }: {
  me: Me; users: UserItem[]; refresh: () => Promise<void>;
  confirmPw: (title: string, desc: string, action: (pw: string) => Promise<void>) => void;
  askInput: (opts: { title: string; desc: string; type?: "text" | "password"; placeholder?: string }, action: (v: string) => Promise<void>) => void;
  closeModal: () => void;
}) {
  const [form, setForm] = useState({ email: "", full_name: "", password: "", is_admin: false });
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    try {
      const u = await createUser(form);
      setMsg({ text: `Utworzono konto ${u.email}. Przekaż hasło użytkownikowi, a dostęp do kolekcji nadaj w zakładce Kolekcje.` });
      setForm({ email: "", full_name: "", password: "", is_admin: false });
      await refresh();
    } catch (err) { setMsg({ text: errMsg(err), error: true }); }
  }

  async function patch(u: UserItem, p: Parameters<typeof updateUser>[1], question: string) {
    if (!window.confirm(question)) return;
    try { await updateUser(u.id, p); await refresh(); } catch (e) { alert(errMsg(e)); }
  }

  function resetPassword(u: UserItem) {
    askInput({ title: "Reset hasła", desc: `Nowe hasło dla ${u.email} (min. 8 znaków). Jego dotychczasowe sesje zostaną wylogowane.`, type: "password", placeholder: "Nowe hasło..." },
      async pw => { await updateUser(u.id, { password: pw }); closeModal(); setMsg({ text: `Zmieniono hasło ${u.email}.` }); });
  }

  function remove(u: UserItem) {
    confirmPw("Usuń użytkownika", `Usunąć konto ${u.email}? Tej operacji nie można cofnąć.`, async pw => {
      await deleteUser(u.id, pw);
      await refresh();
    });
  }

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "24px", height: "100%" }}>
      <section className={styles.section} style={{ maxWidth: 900, margin: "0 auto 28px" }}>
        <h2 className={styles.sectionTitle}>Dodaj użytkownika</h2>
        <form onSubmit={handleCreate} style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr auto auto", gap: 8, alignItems: "center" }}>
          <input className={styles.input} type="email" placeholder="email@firma.pl" required value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} />
          <input className={styles.input} placeholder="Imię i nazwisko" value={form.full_name} onChange={e => setForm({ ...form, full_name: e.target.value })} />
          <input className={styles.input} type="password" placeholder="Hasło (min. 8)" required minLength={8} value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} />
          <label style={{ fontSize: 12, color: "#555", display: "flex", gap: 6, alignItems: "center", whiteSpace: "nowrap" }}>
            <input type="checkbox" checked={form.is_admin} onChange={e => setForm({ ...form, is_admin: e.target.checked })} /> admin
          </label>
          <button className={`${styles.btn} ${styles.btnPrimary}`} type="submit">Dodaj</button>
        </form>
        {msg && <div style={{ fontSize: 13, marginTop: 8, color: msg.error ? "#c00" : "#2a7a3b" }}>{msg.text}</div>}
      </section>

      <section className={styles.section} style={{ maxWidth: 900, margin: "0 auto" }}>
        <h2 className={styles.sectionTitle}>Użytkownicy ({users.length})</h2>
        <div className={styles.list}>
          {users.length === 0 && <div className={styles.empty}>Brak użytkowników.</div>}
          {users.map(u => {
            const self = u.id === me.id;
            return (
              <div key={u.id} className={styles.row}>
                <div className={styles.rowInfo}>
                  <span className={styles.name}>{u.full_name}{self ? " (Ty)" : ""}</span>
                  <span className={styles.sub}>{u.email}{u.last_login ? ` · ostatnio: ${new Date(u.last_login).toLocaleString("pl-PL")}` : " · jeszcze się nie logował"}</span>
                </div>
                <div className={styles.rowActions}>
                  {u.is_admin && <span className={`${styles.badge} ${styles.b_admin}`}>admin</span>}
                  {!u.is_active && <span className={`${styles.badge} ${styles.b_disabled}`}>zablokowany</span>}
                  {!self && (
                    <>
                      <button className={styles.btnSm} onClick={() => patch(u, { is_admin: !u.is_admin },
                        u.is_admin ? `Odebrać ${u.email} uprawnienia administratora?` : `Nadać ${u.email} uprawnienia administratora?`)}>
                        {u.is_admin ? "Odbierz admina" : "Nadaj admina"}
                      </button>
                      <button className={`${styles.btnSm} ${u.is_active ? "" : styles.btnGreen}`} onClick={() => patch(u, { is_active: !u.is_active },
                        u.is_active ? `Zablokować konto ${u.email}? Zostanie natychmiast wylogowany.` : `Odblokować konto ${u.email}?`)}>
                        {u.is_active ? "Zablokuj" : "Odblokuj"}
                      </button>
                    </>
                  )}
                  <button className={styles.btnSm} onClick={() => resetPassword(u)}>Reset hasła</button>
                  {!self && <button className={`${styles.btnSm} ${styles.btnRed}`} onClick={() => remove(u)}>Usuń</button>}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}


function AuditTab({ collections }: { collections: CollectionInfo[] }) {
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [fUser, setFUser] = useState("");
  const [fAction, setFAction] = useState("");
  const [fCol, setFCol] = useState("");
  const [fFrom, setFFrom] = useState("");
  const [fTo, setFTo] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try { setAudit(await auditLog()); } finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const actors = Array.from(new Set(audit.map(e => e.actor_email))).sort();
  const actions = Array.from(new Set(audit.map(e => e.action))).sort();
  // kolekcje z historii (także usunięte) + obecne
  const colNames = new Map<string, string>();
  audit.forEach(e => { if (e.collection_id) colNames.set(e.collection_id, e.collection_name ?? `(usunięta) ${e.target ?? ""}`); });
  collections.forEach(c => colNames.set(c.id, c.name));

  const filtered = audit.filter(e => {
    if (fUser && e.actor_email !== fUser) return false;
    if (fAction && e.action !== fAction) return false;
    if (fCol && e.collection_id !== fCol) return false;
    if (fFrom && new Date(e.created_at) < new Date(fFrom)) return false;
    if (fTo) { const to = new Date(fTo); to.setHours(23, 59, 59, 999); if (new Date(e.created_at) > to) return false; }
    return true;
  });
  const active = !!(fUser || fAction || fCol || fFrom || fTo);

  return (
    <div style={{ flex: 1, overflowY: "auto", padding: "24px", height: "100%", scrollbarGutter: "stable" }}>
      <section className={styles.section} style={{ maxWidth: 900, margin: "0 auto" }}>
        <h2 className={styles.sectionTitle} style={{ display: "flex", justifyContent: "space-between" }}>
          <span>Historia akcji</span>
          <button className={styles.btnSm} onClick={load} disabled={loading}>{loading ? "Wczytywanie..." : "Odśwież"}</button>
        </h2>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8, marginBottom: 16, alignItems: "center" }}>
          <select style={AUDIT_FILTER_CONTROL_STYLE} value={fUser} onChange={e => setFUser(e.target.value)}>
            <option value="">Wszyscy użytkownicy</option>
            {actors.map(a => <option key={a} value={a}>{a}</option>)}
          </select>
          <select style={AUDIT_FILTER_CONTROL_STYLE} value={fAction} onChange={e => setFAction(e.target.value)}>
            <option value="">Wszystkie rodzaje akcji</option>
            {actions.map(a => <option key={a} value={a}>{AUDIT_ACTION_LABELS[a] || a}</option>)}
          </select>
          <select style={AUDIT_FILTER_CONTROL_STYLE} value={fCol} onChange={e => setFCol(e.target.value)}>
            <option value="">Wszystkie kolekcje</option>
            {Array.from(colNames.entries()).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ fontSize: 12, color: "#888" }}>od</span>
            <input type="date" style={{ ...AUDIT_FILTER_CONTROL_STYLE, flex: 1 }} value={fFrom} onChange={e => setFFrom(e.target.value)} />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ fontSize: 12, color: "#888" }}>do</span>
            <input type="date" style={{ ...AUDIT_FILTER_CONTROL_STYLE, flex: 1 }} value={fTo} onChange={e => setFTo(e.target.value)} />
          </div>
          <button className={styles.btnSm} style={{ height: 32, visibility: active ? "visible" : "hidden" }}
            onClick={() => { setFUser(""); setFAction(""); setFCol(""); setFFrom(""); setFTo(""); }}>
            Wyczyść filtry
          </button>
        </div>
        <div className={styles.list}>
          {!loading && audit.length === 0 && <div className={styles.empty}>Brak wpisów.</div>}
          {audit.length > 0 && filtered.length === 0 && <div className={styles.empty}>Brak wpisów pasujących do filtrów.</div>}
          {filtered.map(e => (
            <div key={e.id} className={styles.auditRow}>
              <div className={styles.auditLeft}>
                <span className={styles.auditActor}>{e.actor_email}</span>
                <span className={styles.auditAction}>{AUDIT_ACTION_LABELS[e.action] || e.action}</span>
                {e.target && <span className={styles.auditTarget}>· {e.target}</span>}
                {e.collection_name && e.action !== "collection.create" && e.action !== "collection.rename" && (
                  <span className={styles.auditTarget}>· {e.collection_name}</span>
                )}
              </div>
              <span className={styles.auditTime}>{new Date(e.created_at).toLocaleString("pl-PL")}</span>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}