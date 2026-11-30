"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import {
  Stack, Group, Title, Text, Button, Paper, Table, Badge, ActionIcon, Select, Avatar, NavLink, Box, Textarea,
  Progress, Code, Image, Center, Loader, Tooltip, CloseButton, Anchor,
} from "@mantine/core";
import { Dropzone } from "@mantine/dropzone";
import {
  IconRefresh, IconPencil, IconTrash, IconPlus, IconUpload, IconFileTypePdf, IconFileTypeDocx, IconFileTypeXls,
  IconFile, IconRotateClockwise, IconCheck, IconPlayerSkipForward, IconArrowBackUp,
} from "@tabler/icons-react";
import {
  Me, CollectionInfo, Doc, DocStatus, ReviewImage, GrantInfo, UserItem, Level, LEVEL_LABEL, plural,
  listCollections, createCollection, renameCollection, deleteCollection, reindexCollection,
  listGrants, setGrant, revokeGrant, listDocuments, uploadDocuments, deleteDocument, retryDocument,
  reviewQueue, reviewBatch, imageUrl, listUsers,
} from "@/lib/api";
import { useMe, initials } from "@/lib/auth";
import AppLayout from "@/components/AppLayout";
import { cache } from "@/lib/cache";
import { Modal, useModal, notifyError } from "@/components/Modals";

const ACCEPT_MIME = {
  "application/pdf": [".pdf"],
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [".docx"],
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [".xlsx"],
};
const PROCESSING: DocStatus[] = ["queued", "extracting", "embedding"];
const LEVELS = [{ value: "read", label: "Odczyt" }, { value: "review", label: "Edycja" }];
const now = () => new Date().toLocaleTimeString("pl-PL");
const docCount = (c: CollectionInfo) => Object.values(c.documents).reduce((a, b) => a + b, 0);

function statusBadge(d: Doc) {
  if (PROCESSING.includes(d.status)) return <Badge color="blue" leftSection={<Loader size={10} color="blue" />}>przetwarzanie</Badge>;
  if (d.status === "awaiting_review") return <Badge color="yellow">czeka na recenzję ({d.pending_images ?? "?"})</Badge>;
  if (d.status === "ready") return <Badge color="green">zaindeksowany</Badge>;
  return <Badge color="red">błąd</Badge>;
}

function describe(d: Doc): string {
  if (d.status === "failed") return `BŁĄD: ${d.error ?? "nieznany"}`;
  if (d.status === "ready") return d.step ?? "zaindeksowany";
  if (d.status === "awaiting_review") return `czeka na opis obrazów (${d.pending_images ?? 0})`;
  return d.step ?? d.status;
}

// ------------------------------------------------------------------ dane kolekcji (z pamięcią podręczną)

interface ColData { docs: Doc[]; grants: GrantInfo[]; queue: ReviewImage[] }
const colKey = (id: string) => `col:${id}`;

/** Pobiera komplet danych kolekcji naraz i zapamiętuje go, żeby panel od razu pokazał całość. */
async function loadColData(id: string, isAdmin: boolean): Promise<ColData> {
  const [docs, grants, queue] = await Promise.all([
    listDocuments(id), isAdmin ? listGrants(id) : Promise.resolve([] as GrantInfo[]), reviewQueue(id),
  ]);
  return cache.set(colKey(id), { docs, grants, queue });
}
function patchColData(id: string, patch: Partial<ColData>) {
  const cur = cache.get<ColData>(colKey(id));
  if (cur) cache.set(colKey(id), { ...cur, ...patch });
}

function fileIcon(name: string) {
  const ext = name.split(".").pop()?.toLowerCase();
  if (ext === "pdf") return <IconFileTypePdf size={18} stroke={1.6} />;
  if (ext === "docx") return <IconFileTypeDocx size={18} stroke={1.6} />;
  if (ext === "xlsx") return <IconFileTypeXls size={18} stroke={1.6} />;
  return <IconFile size={18} stroke={1.6} />;
}

export default function CollectionsPage() {
  const me = useMe("panel");
  const { modal, close, confirmPw, askInput, confirm } = useModal();
  const [collections, setCollections] = useState<CollectionInfo[]>(() => cache.get<CollectionInfo[]>("collections") ?? []);
  const [selectedCol, setSelectedCol] = useState<string | null>(() => cache.get<string>("selectedCol") ?? cache.get<CollectionInfo[]>("collections")?.[0]?.id ?? null);
  const [switching, setSwitching] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(() => cache.has("collections"));
  const [users, setUsers] = useState<UserItem[]>(() => cache.get<UserItem[]>("users") ?? []);
  const [logs, setLogs] = useState<Record<string, string[]>>({});

  const refreshCollections = useCallback(async () => {
    const cols = await listCollections();
    // Panel pokazuje kolekcje, którymi można zarządzać (admin: wszystkie, użytkownik: z poziomem edycji)
    const manageable = cache.set("collections", cols.filter(c => c.level === "review"));
    setCollections(manageable);
    setSelectedCol(prev => (prev && manageable.some(c => c.id === prev)) ? prev : manageable[0]?.id ?? null);
    setLoaded(true);
    return manageable;
  }, []);

  useEffect(() => {
    if (!me) return;
    refreshCollections().then(cols => {
      // dane pozostałych kolekcji w tle: przełączanie między nimi jest potem natychmiastowe
      for (const c of cols) if (!cache.has(colKey(c.id))) loadColData(c.id, me.is_admin).catch(() => {});
    }).catch(notifyError);
    if (me.is_admin) listUsers().then(u => setUsers(cache.set("users", u))).catch(() => {});
  }, [me, refreshCollections]);

  useEffect(() => { if (selectedCol) cache.set("selectedCol", selectedCol); }, [selectedCol]);

  /** Przełącza kolekcję dopiero, gdy jej dane są gotowe (bez pustego panelu w międzyczasie). */
  async function selectCol(id: string) {
    if (id === selectedCol) return;
    if (!cache.has(colKey(id))) {
      setSwitching(id);
      try { await loadColData(id, !!me?.is_admin); } catch (e) { notifyError(e); }
      setSwitching(null);
    }
    setSelectedCol(id);
  }

  const appendLog = useCallback((colId: string, lines: string[]) => {
    setLogs(prev => ({ ...prev, [colId]: [...(prev[colId] ?? []), ...lines].slice(-500) }));
  }, []);

  function handleCreate() {
    askInput({ title: "Nowa kolekcja", desc: "Kolekcja grupuje dokumenty jednego działu albo tematu. Dostęp nadaje się do całej kolekcji.",
      placeholder: "np. Kadry", submitLabel: "Utwórz" }, async name => {
      const created = await createCollection(name);
      close();
      cache.set(colKey(created.id), { docs: [], grants: [], queue: [] });
      await refreshCollections();
      setSelectedCol(created.id);
    });
  }

  function handleRename(c: CollectionInfo) {
    askInput({ title: "Zmień nazwę kolekcji", desc: `Nowa nazwa dla „${c.name}”:`, initial: c.name, submitLabel: "Dalej" }, async name => {
      if (name === c.name) { close(); return; }
      confirmPw("Potwierdź zmianę nazwy", `Zmienić nazwę „${c.name}” na „${name}”?`, async pw => {
        await renameCollection(c.id, name, pw);
        await refreshCollections();
      });
    });
  }

  function handleDelete(c: CollectionInfo) {
    const n = docCount(c);
    confirmPw("Usuń kolekcję", `Usunąć kolekcję „${c.name}” razem z ${n} ${plural(n, ["dokumentem", "dokumentami", "dokumentami"])} i indeksem? Tej operacji nie można cofnąć.`, async pw => {
      await deleteCollection(c.id, pw);
      setLogs(prev => { const x = { ...prev }; delete x[c.id]; return x; });
      await refreshCollections();
    });
  }

  if (!me) return null;
  const isAdmin = me.is_admin;
  const col = collections.find(c => c.id === selectedCol) ?? null;

  const side = (
    <Stack gap={2}>
      <Text size="xs" fw={600} c="dimmed" px={8} mb={4}>Kolekcje</Text>
      {collections.map(c => {
        const n = docCount(c);
        return (
          <NavLink key={c.id} label={c.name} description={`${n} ${plural(n, ["dokument", "dokumenty", "dokumentów"])}`}
            active={c.id === selectedCol} onClick={() => selectCol(c.id)} variant="light" color="dark"
            rightSection={switching === c.id ? <Loader size={12} color="gray" /> : undefined}
            style={{ borderRadius: 10 }} data-collection={c.name} />
        );
      })}
      {loaded && collections.length === 0 && <Text size="sm" c="dimmed" px={8}>Brak kolekcji.</Text>}
    </Stack>
  );
  const footer = isAdmin
    ? <Button fullWidth variant="default" leftSection={<IconPlus size={16} />} onClick={handleCreate}>Nowa kolekcja</Button>
    : undefined;

  return (
    <AppLayout me={me} active="collections" side={side} footer={footer}>
      <Modal modal={modal} onClose={close} />
      {col ? (
        <CollectionPanel key={col.id} col={col} me={me} users={users}
          logs={logs[col.id] ?? []} appendLog={lines => appendLog(col.id, lines)}
          clearLog={() => setLogs(prev => ({ ...prev, [col.id]: [] }))}
          confirmPw={confirmPw} confirm={confirm}
          onRename={() => handleRename(col)} onDelete={() => handleDelete(col)} onChanged={refreshCollections} />
      ) : loaded && (
        <Center mih="60vh">
          <Stack align="center" gap="sm">
            <Text c="dimmed">{isAdmin ? "Nie ma jeszcze żadnej kolekcji." : "Nie masz uprawnień do edycji żadnej kolekcji."}</Text>
            {isAdmin && <Button leftSection={<IconPlus size={16} />} onClick={handleCreate}>Utwórz pierwszą kolekcję</Button>}
          </Stack>
        </Center>
      )}
    </AppLayout>
  );
}

function CollectionPanel({ col, me, users, logs, appendLog, clearLog, confirmPw, confirm, onRename, onDelete, onChanged }: {
  col: CollectionInfo; me: Me; users: UserItem[]; logs: string[];
  appendLog: (lines: string[]) => void; clearLog: () => void;
  confirmPw: ReturnType<typeof useModal>["confirmPw"]; confirm: ReturnType<typeof useModal>["confirm"];
  onRename: () => void; onDelete: () => void; onChanged: () => Promise<unknown>;
}) {
  const isAdmin = me.is_admin;
  const initial = cache.get<ColData>(colKey(col.id));
  const [docs, setDocsState] = useState<Doc[]>(initial?.docs ?? []);
  const [grants, setGrantsState] = useState<GrantInfo[]>(initial?.grants ?? []);
  const [queue, setQueueState] = useState<ReviewImage[]>(initial?.queue ?? []);
  const setDocs = (v: Doc[]) => { setDocsState(v); patchColData(col.id, { docs: v }); };
  const setGrants = (v: GrantInfo[]) => { setGrantsState(v); patchColData(col.id, { grants: v }); };
  const setQueue = (v: ReviewImage[]) => { setQueueState(v); patchColData(col.id, { queue: v }); };
  const [staged, setStaged] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [newGrantUser, setNewGrantUser] = useState<string | null>(null);
  const [newGrantLevel, setNewGrantLevel] = useState<Level>("read");
  const [pollKey, setPollKey] = useState(0);
  const logBoxRef = useRef<HTMLPreElement>(null);
  const pendingSigRef = useRef("");
  const appendLogRef = useRef(appendLog);
  const onChangedRef = useRef(onChanged);
  appendLogRef.current = appendLog;
  onChangedRef.current = onChanged;

  const refreshGrants = useCallback(async () => { if (isAdmin) setGrants(await listGrants(col.id)); }, [col.id, isAdmin]);
  const refreshQueue = useCallback(async () => { setQueue(await reviewQueue(col.id)); }, [col.id]);

  useEffect(() => { refreshGrants().catch(notifyError); refreshQueue().catch(() => {}); }, [refreshGrants, refreshQueue]);
  useEffect(() => { if (logBoxRef.current) logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight; }, [logs]);

  // Odświeżanie listy dokumentów + dziennik przetwarzania. Częściej, gdy coś się przetwarza.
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
          if (prev.get(d.id) !== sig && (!first || PROCESSING.includes(d.status))) lines.push(`${now()}  ${d.filename}: ${describe(d)}`);
          prev.set(d.id, sig);
        }
        if (lines.length) appendLogRef.current(lines);
        busy = list.some(d => PROCESSING.includes(d.status));
        const pendingSig = list.filter(d => d.status === "awaiting_review").map(d => `${d.id}:${d.pending_images}`).join(",");
        if (pendingSig !== pendingSigRef.current) { pendingSigRef.current = pendingSig; refreshQueue().catch(() => {}); }
        if (!first && !busy && lines.some(l => l.includes("Zaindeksowano"))) onChangedRef.current();
        first = false;
      } catch { /* chwilowy błąd sieci: spróbuj ponownie */ }
      if (!stopped) timer = setTimeout(tick, busy ? 1500 : 6000);
    }
    tick();
    return () => { stopped = true; clearTimeout(timer); };
  }, [col.id, pollKey, refreshQueue]);

  function addFiles(list: File[]) {
    setUploadMsg(null);
    setStaged(prev => {
      const all = [...prev];
      for (const f of list) if (!all.some(x => x.name === f.name && x.size === f.size)) all.push(f);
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
      setUploadMsg({ text: e instanceof Error ? e.message : "Błąd", error: true });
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
    } catch (e) { notifyError(e); }
  }

  function handleReindex() {
    confirm({ title: "Reindeks kolekcji", confirmLabel: "Przelicz indeks",
      desc: `Przeliczyć indeks wszystkich gotowych dokumentów w „${col.name}”? Opisy obrazów zostają.` }, async () => {
      const r = await reindexCollection(col.id);
      appendLog([`${now()}  Reindeks: ${r.queued.length} dokumentów w kolejce`]);
      setPollKey(k => k + 1);
    });
  }

  async function handleGrant(email: string, level: Level) {
    try { await setGrant(col.id, email, level); await refreshGrants(); setNewGrantUser(null); }
    catch (e) { notifyError(e); }
  }

  function handleRevoke(g: GrantInfo) {
    confirm({ title: "Odbierz dostęp", confirmLabel: "Odbierz", danger: true,
      desc: `Odebrać ${g.email} dostęp do „${col.name}”?` }, async () => {
      await revokeGrant(col.id, g.user_id);
      await refreshGrants();
    });
  }

  const processing = docs.filter(d => PROCESSING.includes(d.status)).length;
  const userByEmail = new Map(users.map(u => [u.email, u]));
  const candidates = users.filter(u => u.is_active && !u.is_admin && !grants.some(g => g.user_id === u.id))
    .map(u => ({ value: u.email, label: u.full_name ? `${u.full_name} (${u.email})` : u.email }));

  return (
    <Stack maw={1000} mx="auto" gap="lg" className="fade-in">
      <Group justify="space-between">
        <Title order={2}>{col.name}</Title>
        {isAdmin && (
          <Group gap="xs">
            <Button variant="default" size="xs" leftSection={<IconRefresh size={14} />} onClick={handleReindex}>Reindeks</Button>
            <Button variant="default" size="xs" leftSection={<IconPencil size={14} />} onClick={onRename}>Zmień nazwę</Button>
            <Button variant="light" color="red" size="xs" leftSection={<IconTrash size={14} />} onClick={onDelete}>Usuń kolekcję</Button>
          </Group>
        )}
      </Group>

      {isAdmin && (
        <Paper withBorder p="md" data-section="grants">
          <Title order={4} mb="sm">Uprawnienia</Title>
          {grants.length === 0 && <Text size="sm" c="dimmed" mb="sm">Nikt poza administratorami nie ma dostępu do tej kolekcji.</Text>}
          {grants.length > 0 && (
            <Table verticalSpacing="xs">
              <Table.Tbody>
                {grants.map(g => {
                  const u = userByEmail.get(g.email);
                  return (
                    <Table.Tr key={g.user_id} data-grant={g.email}>
                      <Table.Td>
                        <Group gap="sm" wrap="nowrap">
                          <Avatar size={30} radius="xl">{initials(u?.full_name, g.email)}</Avatar>
                          <div>
                            <Text size="sm">{u?.full_name || g.email}</Text>
                            {u?.full_name && <Text size="xs" c="dimmed">{g.email}</Text>}
                          </div>
                        </Group>
                      </Table.Td>
                      <Table.Td w={150}>
                        <Select size="xs" data={LEVELS} value={g.level} allowDeselect={false} aria-label="Poziom dostępu"
                          onChange={v => v && v !== g.level && handleGrant(g.email, v as Level)} />
                      </Table.Td>
                      <Table.Td w={44}>
                        <Tooltip label="Odbierz dostęp">
                          <ActionIcon variant="subtle" color="gray" onClick={() => handleRevoke(g)} aria-label="Odbierz dostęp">
                            <IconTrash size={16} />
                          </ActionIcon>
                        </Tooltip>
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          )}
          <Group mt="sm" gap="xs">
            <Select size="xs" w={300} placeholder={candidates.length ? "Wyszukaj użytkownika…" : "Brak użytkowników do dodania"}
              searchable data={candidates} value={newGrantUser} onChange={setNewGrantUser} nothingFoundMessage="Nie znaleziono"
              disabled={!candidates.length} aria-label="Użytkownik" />
            <Select size="xs" w={120} data={LEVELS} value={newGrantLevel} allowDeselect={false}
              onChange={v => v && setNewGrantLevel(v as Level)} aria-label="Poziom nowego dostępu" />
            <Button size="xs" disabled={!newGrantUser} onClick={() => newGrantUser && handleGrant(newGrantUser, newGrantLevel)}>Nadaj dostęp</Button>
          </Group>
        </Paper>
      )}

      <Paper withBorder p="md" data-section="documents">
        <Group justify="space-between" mb="sm">
          <Title order={4}>Dokumenty</Title>
          <Text size="sm" c="dimmed">{docs.length} {plural(docs.length, ["plik", "pliki", "plików"])}</Text>
        </Group>
        {docs.length === 0
          ? <Text size="sm" c="dimmed" mb="sm">Brak dokumentów. Dodaj pierwsze pliki poniżej.</Text>
          : (
            <Table verticalSpacing="sm" highlightOnHover>
              <Table.Thead>
                <Table.Tr><Table.Th>Plik</Table.Th><Table.Th w={130}>Dodano</Table.Th><Table.Th w={230}>Stan</Table.Th><Table.Th w={90} /></Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {docs.map(d => {
                  const busy = PROCESSING.includes(d.status);
                  return (
                    <Table.Tr key={d.id} data-doc={d.filename}>
                      <Table.Td>
                        <Group gap={8} wrap="nowrap">
                          {fileIcon(d.filename)}
                          <div style={{ minWidth: 0 }}>
                            <Text size="sm" truncate title={d.filename}>{d.filename}</Text>
                            {(busy || d.status === "failed") && (
                              <Text size="xs" c={d.status === "failed" ? "red" : "dimmed"}>{d.status === "failed" ? d.error : d.step}</Text>
                            )}
                          </div>
                        </Group>
                      </Table.Td>
                      <Table.Td><Text size="sm" c="dimmed">{new Date(d.created_at).toLocaleDateString("pl-PL")}</Text></Table.Td>
                      <Table.Td>{statusBadge(d)}</Table.Td>
                      <Table.Td>
                        <Group gap={4} justify="flex-end" wrap="nowrap">
                          {d.status === "failed" && (
                            <Tooltip label="Ponów przetwarzanie">
                              <ActionIcon variant="subtle" color="gray" onClick={() => handleRetry(d)} aria-label="Ponów"><IconRotateClockwise size={16} /></ActionIcon>
                            </Tooltip>
                          )}
                          <Tooltip label={busy ? "Zatrzymaj i usuń" : "Usuń dokument"}>
                            <ActionIcon variant="subtle" color="gray" onClick={() => handleDeleteDoc(d)} aria-label="Usuń dokument"><IconTrash size={16} /></ActionIcon>
                          </Tooltip>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          )}

        <Dropzone mt="md" radius="lg" onDrop={addFiles} accept={ACCEPT_MIME} disabled={uploading}
          onReject={r => setUploadMsg({ error: true, text: `Pominięto: ${r.map(x => x.file.name).join(", ")} (dozwolone: PDF, DOCX, XLSX)` })}>
          <Group justify="center" gap="sm" mih={80} style={{ pointerEvents: "none" }}>
            <IconUpload size={22} stroke={1.5} />
            <div>
              <Text size="sm">Przeciągnij pliki albo kliknij, aby wybrać</Text>
              <Text size="xs" c="dimmed">PDF, DOCX, XLSX · można dodawać kilka razy</Text>
            </div>
          </Group>
        </Dropzone>

        {staged.length > 0 && (
          <Group gap={6} mt="sm">
            {staged.map((f, i) => (
              <Badge key={`${f.name}-${i}`} color="gray" size="lg" pr={4}
                rightSection={<CloseButton size="xs" aria-label={`Usuń ${f.name}`} onClick={() => setStaged(p => p.filter((_, j) => j !== i))} />}>
                {f.name}
              </Badge>
            ))}
          </Group>
        )}
        <Group mt="sm" gap="sm">
          <Button onClick={handleUpload} disabled={!staged.length} loading={uploading} leftSection={<IconUpload size={16} />}>
            {`Wgraj i przetwórz${staged.length ? ` (${staged.length})` : ""}`}
          </Button>
          {staged.length > 0 && !uploading && <Button variant="default" onClick={() => setStaged([])}>Wyczyść listę</Button>}
          {processing > 0 && <Text size="sm" c="dimmed">W przetwarzaniu: {processing}</Text>}
        </Group>
        {uploadMsg && <Text size="sm" mt="xs" c={uploadMsg.error ? "red" : "green.8"}>{uploadMsg.text}</Text>}
        {processing > 0 && <Progress value={100} animated striped mt="sm" size="sm" color="dark" />}
        {logs.length > 0 && (
          <Box mt="md">
            <Group justify="space-between" mb={4}>
              <Text size="xs" fw={600} c="dimmed">Dziennik przetwarzania</Text>
              <Anchor size="xs" c="dimmed" component="button" onClick={clearLog}>Wyczyść dziennik</Anchor>
            </Group>
            <Code block ref={logBoxRef} mah={200} style={{ overflowY: "auto", borderRadius: 10 }}>{logs.join("\n")}</Code>
          </Box>
        )}
      </Paper>

      {queue.length > 0 && (
        <Paper withBorder p="md" data-section="review">
          <Group justify="space-between" mb={4}>
            <Title order={4}>Recenzja obrazów</Title>
            <Badge color="yellow">{queue.length} do sprawdzenia</Badge>
          </Group>
          <Text size="sm" c="dimmed" mb="md">
            Zatwierdź opis albo pomiń każdy obraz, a potem zapisz decyzje. Dokument trafia do indeksowania, gdy wszystkie jego obrazy zostaną rozpatrzone.
          </Text>
          <ReviewPanel colId={col.id} items={queue} onDone={async () => { await refreshQueue(); setPollKey(k => k + 1); }} />
        </Paper>
      )}
    </Stack>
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

  // Zmiana treści cofa zatwierdzenie: zatwierdza się konkretny tekst.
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
    } catch (e) { setErr(e instanceof Error ? e.message : "Błąd"); }
    finally { setBusy(false); }
  }

  return (
    <Stack gap="md">
      {items.map(it => {
        const d = decisions[it.id];
        return (
          <Paper key={it.id} withBorder p="sm" radius="md" data-image={it.id}
            bg={d === "approve" ? "green.0" : d === "skip" ? "gray.1" : undefined}
            style={{ borderColor: d === "approve" ? "var(--mantine-color-green-3)" : undefined, opacity: d === "skip" ? 0.65 : 1 }}>
            <Group align="flex-start" gap="md" wrap="nowrap">
              <Box w={220} style={{ flexShrink: 0 }}>
                {images[it.id] ? (
                  <a href={images[it.id]} target="_blank" rel="noreferrer" title="Otwórz w pełnym rozmiarze">
                    <Image src={images[it.id]} alt={`${it.filename}, strona ${it.page_num}`} radius="md" mah={200} fit="contain"
                      bg="gray.0" style={{ cursor: "zoom-in" }} />
                  </a>
                ) : (
                  <Center h={140} bg="gray.1" style={{ borderRadius: 12 }}><Loader size="sm" color="gray" /></Center>
                )}
                <Text size="xs" c="dimmed" mt={6} style={{ overflowWrap: "anywhere" }}>
                  {it.filename} · str. {it.page_num ?? "?"} · {it.origin === "vector_rasterized" ? "diagram" : "obraz"}
                </Text>
              </Box>
              <Stack gap="xs" style={{ flex: 1 }}>
                <Textarea autosize minRows={4} maxRows={10} value={descs[it.id] ?? ""} disabled={d === "skip" || busy}
                  placeholder="Opisz wszystko, co widać: teksty, liczby, elementy i relacje między nimi…"
                  onChange={e => edit(it.id, e.currentTarget.value)} aria-label="Opis obrazu" />
                {it.ai_suggestion && !d && (
                  <Text size="xs" c="yellow.8">Wstępny opis wygenerowało AI: sprawdź go i zatwierdź.</Text>
                )}
                <Group gap="xs">
                  <Button size="xs" color={d === "approve" ? "green" : "dark"} variant={d === "approve" ? "light" : "filled"}
                    leftSection={d === "approve" ? <IconArrowBackUp size={14} /> : <IconCheck size={14} />}
                    disabled={busy} onClick={() => toggle(it.id, "approve")}>
                    {d === "approve" ? "Cofnij zatwierdzenie" : "Zatwierdź opis"}
                  </Button>
                  <Button size="xs" variant="default"
                    leftSection={d === "skip" ? <IconArrowBackUp size={14} /> : <IconPlayerSkipForward size={14} />}
                    disabled={busy} onClick={() => toggle(it.id, "skip")}>
                    {d === "skip" ? "Cofnij pominięcie" : "Pomiń obraz"}
                  </Button>
                  <Text size="xs" c={d === "approve" ? "green.8" : "dimmed"} ml="auto">
                    {d === "approve" ? "Opis zatwierdzony" : d === "skip" ? "Pominięty (nie będzie zaindeksowany)" : "Bez decyzji"}
                  </Text>
                </Group>
              </Stack>
            </Group>
          </Paper>
        );
      })}
      {err && <Text size="sm" c="red">{err}</Text>}
      <Group gap="sm">
        <Button disabled={!decided.length} loading={busy} onClick={save}>
          {`Zapisz decyzje (${decided.length} z ${items.length})`}
        </Button>
        {decided.length > 0 && decided.length < items.length && (
          <Text size="xs" c="dimmed">Obrazy bez decyzji zostaną w kolejce.</Text>
        )}
      </Group>
    </Stack>
  );
}
