"use client";

import { useState, useEffect, useCallback } from "react";
import { Stack, Group, Title, Text, Paper, Table, Select, TextInput, Button, SimpleGrid, Badge, Center, Loader } from "@mantine/core";
import { IconRefresh, IconFilterOff } from "@tabler/icons-react";
import { CollectionInfo, AuditEntry, auditLog, listCollections } from "@/lib/api";
import { useMe } from "@/lib/auth";
import AppLayout from "@/components/AppLayout";
import { cache } from "@/lib/cache";
import { notifyError } from "@/components/Modals";

const ACTION_LABELS: Record<string, string> = {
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

const target = (t: string) => t.replace(/: read$/, " (odczyt)").replace(/: review$/, " (edycja)");

export default function AuditPage() {
  const me = useMe("admin");
  const [collections, setCollections] = useState<CollectionInfo[]>(() => cache.get<CollectionInfo[]>("allCollections") ?? []);
  const [audit, setAudit] = useState<AuditEntry[]>(() => cache.get<AuditEntry[]>("audit") ?? []);
  const [loading, setLoading] = useState(true);
  const [fUser, setFUser] = useState<string | null>(null);
  const [fAction, setFAction] = useState<string | null>(null);
  const [fCol, setFCol] = useState<string | null>(null);
  const [fFrom, setFFrom] = useState("");
  const [fTo, setFTo] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try { setAudit(cache.set("audit", await auditLog())); } catch (e) { notifyError(e); } finally { setLoading(false); }
  }, []);
  useEffect(() => {
    if (!me) return;
    load();
    listCollections().then(c => setCollections(cache.set("allCollections", c))).catch(() => {});
  }, [me, load]);

  if (!me) return null;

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
    <AppLayout me={me} active="audit">
      <Stack maw={1100} mx="auto" gap="lg">
        <Group justify="space-between">
          <Title order={2}>Rejestr operacji</Title>
          <Button variant="default" size="xs" leftSection={<IconRefresh size={14} />} onClick={load} loading={loading}>Odśwież</Button>
        </Group>

        <Paper withBorder p="md">
          <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
            <Select label="Użytkownik" placeholder="Wszyscy użytkownicy" data={actors} value={fUser} onChange={setFUser} clearable searchable />
            <Select label="Rodzaj operacji" placeholder="Wszystkie rodzaje operacji" value={fAction} onChange={setFAction} clearable
              data={actions.map(a => ({ value: a, label: ACTION_LABELS[a] || a }))} />
            <Select label="Kolekcja" placeholder="Wszystkie kolekcje" value={fCol} onChange={setFCol} clearable searchable
              data={Array.from(colNames.entries()).map(([value, label]) => ({ value, label }))} />
            <TextInput label="Od dnia" type="date" value={fFrom} onChange={e => setFFrom(e.currentTarget.value)} />
            <TextInput label="Do dnia" type="date" value={fTo} onChange={e => setFTo(e.currentTarget.value)} />
            <Group align="flex-end">
              {active && (
                <Button variant="subtle" color="gray" leftSection={<IconFilterOff size={16} />}
                  onClick={() => { setFUser(null); setFAction(null); setFCol(null); setFFrom(""); setFTo(""); }}>
                  Wyczyść filtry
                </Button>
              )}
            </Group>
          </SimpleGrid>
        </Paper>

        <Paper withBorder p="md">
          <Group justify="space-between" mb="sm">
            <Title order={4}>Wpisy</Title>
            <Text size="sm" c="dimmed">{active ? `${filtered.length} z ${audit.length}` : audit.length}</Text>
          </Group>
          {loading && audit.length === 0 ? <Center h={120}><Loader color="gray" /></Center>
            : filtered.length === 0 ? <Text size="sm" c="dimmed">{audit.length ? "Brak wpisów pasujących do filtrów." : "Brak wpisów."}</Text>
            : (
              <Table verticalSpacing="xs" highlightOnHover>
                <Table.Thead>
                  <Table.Tr><Table.Th w={170}>Kiedy</Table.Th><Table.Th>Kto</Table.Th><Table.Th>Operacja</Table.Th><Table.Th>Czego dotyczy</Table.Th><Table.Th>Kolekcja</Table.Th></Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {filtered.map(e => (
                    <Table.Tr key={e.id} data-action={e.action}>
                      <Table.Td><Text size="sm" c="dimmed">{new Date(e.created_at).toLocaleString("pl-PL")}</Text></Table.Td>
                      <Table.Td><Text size="sm">{e.actor_email}</Text></Table.Td>
                      <Table.Td><Badge color="gray">{ACTION_LABELS[e.action] || e.action}</Badge></Table.Td>
                      <Table.Td><Text size="sm">{e.target ? target(e.target) : "—"}</Text></Table.Td>
                      <Table.Td><Text size="sm" c="dimmed">{e.collection_name ?? "—"}</Text></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
        </Paper>
      </Stack>
    </AppLayout>
  );
}
