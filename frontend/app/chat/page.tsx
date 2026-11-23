"use client";

import { useState, useEffect, useRef } from "react";
import {
  Box, Stack, Group, Paper, Text, Button, ActionIcon, Textarea, Popover, Checkbox, Divider, Loader, Collapse,
  UnstyledButton, Badge, Table, Center, Tooltip,
} from "@mantine/core";
import {
  IconArrowUp, IconPlayerStopFilled, IconEraser, IconFolders, IconChevronUp, IconChevronDown,
  IconFileTypePdf, IconFileTypeDocx, IconFileTypeXls, IconFile,
} from "@tabler/icons-react";
import { ask, Source, CollectionRef, plural } from "@/lib/api";
import { useMe } from "@/lib/auth";
import AppLayout from "@/components/AppLayout";

interface Message {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
}

const NO_ANSWER = "Nie znalazłem pasujących informacji w dokumentach.";

export default function ChatPage() {
  const user = useMe();
  // Wybrane kolekcje; pusta lista = pytanie do wszystkich dostępnych
  const [selected, setSelected] = useState<string[]>(() => {
    if (typeof window === "undefined") return [];
    try { return JSON.parse(sessionStorage.getItem("chat_collections") || "[]"); } catch { return []; }
  });
  const [messages, setMessages] = useState<Message[]>(() => {
    if (typeof window === "undefined") return [];
    try {
      const saved = sessionStorage.getItem("chat_messages");
      if (!saved) return [];
      return JSON.parse(saved).filter((m: Message) => m.content.trim().length > 0);
    } catch { return []; }
  });
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const messagesEl = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // usuń z wyboru kolekcje, do których nie ma już dostępu
  useEffect(() => {
    if (user) setSelected(prev => prev.filter(id => user.collections.some(c => c.id === id)));
  }, [user]);
  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    try { sessionStorage.setItem("chat_collections", JSON.stringify(selected)); } catch {}
  }, [selected]);

  useEffect(() => {
    const el = messagesEl.current;
    if (el) el.scrollTop = el.scrollHeight;
    if (messages.length > 0) {
      try { sessionStorage.setItem("chat_messages", JSON.stringify(messages.filter(m => m.content.trim()))); } catch {}
    }
  }, [messages]);

  function clearChat() {
    setMessages([]);
    try { sessionStorage.removeItem("chat_messages"); } catch {}
  }

  // Przerywa pobieranie odpowiedzi; wynik (z dopiskiem) zapisuje send() po przechwyceniu przerwania.
  function stop() { abortRef.current?.abort(); }

  async function send() {
    const q = question.trim();
    if (!q || sending) return;

    setMessages(prev => [...prev, { role: "user", content: q }, { role: "assistant", content: "" }]);
    setQuestion("");
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setSending(true);

    let answer = "";
    let sources: Source[] | null = null;
    const update = () => setMessages(prev => {
      const u = [...prev];
      u[u.length - 1] = { role: "assistant", content: answer, sources: sources ?? undefined };
      return u;
    });

    try {
      await ask(q, selected.length ? selected : null, {
        onSources(s) { sources = s; update(); },
        onToken(t) { answer += t; update(); },
      }, controller.signal);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "";
      if (controller.signal.aborted) {
        answer = answer ? `${answer}\n\n[Odpowiedź zatrzymana]` : "Zatrzymano przed udzieleniem odpowiedzi.";
      } else {
        answer = answer ? `${answer}\n\n[${msg || "Błąd serwera"}]` : (msg || "Błąd połączenia z serwerem.");
      }
    }
    if (abortRef.current === controller) abortRef.current = null;

    setSending(false);
    setMessages(prev => {
      const u = [...prev];
      u[u.length - 1] = { role: "assistant", content: answer, sources: sources ?? [] };
      return u;
    });
  }

  if (!user) return null;

  const clearBtn = (
    <Button variant="default" size="xs" radius="xl" leftSection={<IconEraser size={14} />}
      onClick={clearChat} disabled={sending || messages.length === 0}>
      Wyczyść rozmowę
    </Button>
  );

  return (
    <AppLayout me={user} active="chat" headerExtra={clearBtn} fullHeight>
      {() => (
        <Stack gap={0} style={{ flex: 1, minHeight: 0 }} w="100%">
          {/* wiadomości */}
          {/* Dymki przy krawędziach: pytania po prawej, odpowiedzi po lewej. Po zwinięciu menu
              obszar rośnie razem z animacją menu, więc dymki płynnie odsuwają się na boki. */}
          <Box ref={messagesEl} style={{ flex: 1, overflowY: "auto" }} px="xl" pt="lg" pb="md">
            <Stack gap="lg">
              {messages.length === 0 && (
                <Center mih="50vh">
                  <Stack gap={6} align="center">
                    <Text c="dimmed">
                      {user.collections.length
                        ? "Zadaj pytanie dotyczące dokumentów firmy."
                        : "Nie masz jeszcze dostępu do żadnej kolekcji. Poproś administratora o dostęp."}
                    </Text>
                    <Text size="xs" c="gray.5">Pierwsze zapytanie może potrwać chwilę dłużej.</Text>
                  </Stack>
                </Center>
              )}
              {messages.map((m, i) => m.role === "user"
                ? <UserBubble key={i} text={m.content} />
                : <AssistantBubble key={i} msg={m} loading={sending && i === messages.length - 1} />)}
            </Stack>
          </Box>

          {/* pole pytania */}
          <Box px="lg" py="md" style={{ borderTop: "1px solid var(--mantine-color-gray-3)" }} bg="gray.0">
            <Group gap="sm" wrap="nowrap" align="flex-end">
              <CollectionPicker collections={user.collections} selected={selected} onChange={setSelected} disabled={sending} />
              {/* Pole i przycisk w jednym obramowaniu: przy jednej linii przycisk jest dokładnie na środku,
                  przy dłuższym pytaniu zostaje na dole, jak w komunikatorach. */}
              <Group className="composer" gap={6} wrap="nowrap" align="flex-end" style={{ flex: 1 }}>
                <Textarea variant="unstyled" placeholder="Zadaj pytanie…" aria-label="Pytanie" autosize minRows={1} maxRows={6}
                  value={question} onChange={e => setQuestion(e.currentTarget.value)} style={{ flex: 1 }}
                  onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
                  styles={{ input: { padding: "4px 4px 4px 12px", minHeight: 34, lineHeight: "24px", fontSize: 16 } }} />
                {sending ? (
                  <Tooltip label="Zatrzymaj odpowiedź">
                    <ActionIcon size={34} radius="xl" onClick={stop} title="Zatrzymaj odpowiedź" aria-label="Zatrzymaj odpowiedź">
                      <IconPlayerStopFilled size={14} />
                    </ActionIcon>
                  </Tooltip>
                ) : (
                  <ActionIcon size={34} radius="xl" onClick={send} disabled={!question.trim()} aria-label="Wyślij">
                    <IconArrowUp size={18} />
                  </ActionIcon>
                )}
              </Group>
            </Group>
          </Box>
        </Stack>
      )}
    </AppLayout>
  );
}

// ------------------------------------------------------------------ dymki

function UserBubble({ text }: { text: string }) {
  return (
    <Group justify="flex-end">
      <Paper bg="dark.7" c="white" px="md" py={10} maw="min(640px, 75%)" radius={18} style={{ borderBottomRightRadius: 6 }}>
        <Text size="sm" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{text}</Text>
      </Paper>
    </Group>
  );
}

function AssistantBubble({ msg, loading }: { msg: Message; loading: boolean }) {
  const hasSources = !!msg.sources?.length && msg.content !== NO_ANSWER;
  const waiting = loading && !msg.content;
  return (
    // Odpowiedź do ok. 900 px szerokości: dłuższe linie tekstu czyta się gorzej.
    <Paper withBorder p="md" radius={18} maw="min(900px, 85%)" w={hasSources ? "min(900px, 85%)" : undefined}
      style={{ borderTopLeftRadius: 6, alignSelf: "flex-start" }}>
      {waiting && (
        <Group gap={10} c="dimmed">
          <Text size="sm" c="dimmed">{msg.sources ? "Generuję odpowiedź" : "Szukam w dokumentach"}</Text>
          <Loader type="dots" size="sm" color="gray" />
        </Group>
      )}
      {msg.content && <Text size="sm" lh={1.65} component="div">{renderContent(msg.content)}</Text>}
      {msg.content === NO_ANSWER && (
        <Text size="xs" c="dimmed" mt={4}>Spróbuj zadać pytanie inaczej albo wybrać inne kolekcje.</Text>
      )}
      {hasSources && <Sources sources={msg.sources!} />}
    </Paper>
  );
}

function renderContent(text: string) {
  // Część modeli wypisuje listę w jednej linii ("…: - a - b"): punkt zaczyna się po dwukropku albo kropce.
  text = text.replace(/([.:;])[ \t]+- (?=\S)/g, "$1\n- ");
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return <>{parts.map((part, i) =>
    part.startsWith("**") && part.endsWith("**")
      ? <strong key={i}>{part.slice(2, -2)}</strong>
      : <span key={i} style={{ whiteSpace: "pre-wrap" }}>{part}</span>
  )}</>;
}

// ------------------------------------------------------------------ wybór kolekcji

function CollectionPicker({ collections, selected, onChange, disabled }: {
  collections: CollectionRef[]; selected: string[]; onChange: (ids: string[]) => void; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  if (collections.length < 2) return null;
  const names = selected.map(id => collections.find(c => c.id === id)?.name).filter(Boolean) as string[];
  const label = names.length === 0 ? "Wszystkie kolekcje"
    : names.length <= 2 ? names.join(", ")
    : `${names.length} ${plural(names.length, ["kolekcja", "kolekcje", "kolekcji"])}`;
  const toggle = (id: string) => onChange(selected.includes(id) ? selected.filter(x => x !== id) : [...selected, id]);

  return (
    <Popover opened={open} onChange={setOpen} position="top-start" width={260} shadow="md">
      <Popover.Target>
        <Button variant="default" radius="xl" h={48} maw={280} disabled={disabled} onClick={() => setOpen(o => !o)}
          leftSection={<IconFolders size={16} />} rightSection={<IconChevronUp size={14} />}
          title="W których kolekcjach szukać" styles={{ label: { overflow: "hidden", textOverflow: "ellipsis" } }}>
          {label}
        </Button>
      </Popover.Target>
      <Popover.Dropdown p="sm">
        <Stack gap={10} mah={320} style={{ overflowY: "auto" }}>
          <Checkbox label="Wszystkie kolekcje" checked={selected.length === 0} onChange={() => onChange([])} />
          <Divider />
          {collections.map(c => (
            <Checkbox key={c.id} label={c.name} checked={selected.includes(c.id)} onChange={() => toggle(c.id)} />
          ))}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}

// ------------------------------------------------------------------ źródła

function fileIcon(name: string) {
  const ext = name.split(".").pop()?.toLowerCase();
  if (ext === "pdf") return <IconFileTypePdf size={16} stroke={1.6} />;
  if (ext === "docx") return <IconFileTypeDocx size={16} stroke={1.6} />;
  if (ext === "xlsx") return <IconFileTypeXls size={16} stroke={1.6} />;
  return <IconFile size={16} stroke={1.6} />;
}

function Sources({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState<number | null>(null);
  const seen = new Set<string>();
  const unique = sources.filter(s => {
    const key = `${s.source_file}__${s.page_num}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });

  return (
    <Box mt="md">
      <UnstyledButton onClick={() => setOpen(o => !o)} w="100%" px="sm" py={8}
        style={{ border: "1px solid var(--mantine-color-gray-3)", borderRadius: 10 }}>
        <Group justify="space-between">
          <Text size="xs" fw={600}>Źródła ({unique.length})</Text>
          {open ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />}
        </Group>
      </UnstyledButton>
      <Collapse in={open}>
        <Stack gap={6} mt={6}>
          {unique.map((s, i) => {
            const isActive = active === i;
            return (
              <Box key={i} style={{ border: "1px solid var(--mantine-color-gray-2)", borderRadius: 10 }} bg="gray.0">
                <UnstyledButton w="100%" px="sm" py={8} onClick={() => s.excerpt && setActive(isActive ? null : i)}
                  style={{ cursor: s.excerpt ? "pointer" : "default" }}>
                  <Group gap={8} wrap="nowrap">
                    <Badge size="sm" color="gray">{i + 1}</Badge>
                    {fileIcon(s.source_file)}
                    <Text size="sm" truncate>{s.source_file}</Text>
                    <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
                      {s.page_num && s.page_num > 0 ? `str. ${s.page_num} · ` : ""}{s.collection_name}
                    </Text>
                    {s.excerpt && <Text size="xs" c="dimmed" ml="auto" style={{ whiteSpace: "nowrap" }}>{isActive ? "zwiń" : "czytaj"}</Text>}
                  </Group>
                </UnstyledButton>
                <Collapse in={isActive}>
                  <Box px="sm" pb="sm" pt={4} style={{ borderTop: "1px solid var(--mantine-color-gray-2)", wordBreak: "break-word" }}>
                    {renderExcerpt(s.excerpt)}
                  </Box>
                </Collapse>
              </Box>
            );
          })}
        </Stack>
      </Collapse>
    </Box>
  );
}

function renderExcerpt(text: string) {
  const lines = text.split("\n");
  const result: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i].trim();
    if (!line) { i++; continue; }

    // Tabela markdown
    if (line.startsWith("|") && line.endsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const l = lines[i].trim();
        i++;
        if (!l.replace(/[\s|:-]/g, "")) continue;
        rows.push(l.split("|").filter(c => c !== "").map(c => c.trim()));
      }
      result.push(
        <Table key={`t${i}`} fz="xs" my={6} withTableBorder withColumnBorders>
          <Table.Tbody>
            {rows.map((row, ri) => (
              <Table.Tr key={ri}>
                {row.map((cell, ci) => ri === 0 ? <Table.Th key={ci}>{cell}</Table.Th> : <Table.Td key={ci}>{cell}</Table.Td>)}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      );
      continue;
    }

    const num = line.match(/^(\d+)\.\s+(.+)/);
    const bullet = line.match(/^[-•*]\s+(.+)/);
    if (num || bullet) {
      result.push(
        <Group key={i} gap={6} wrap="nowrap" align="flex-start">
          <Text size="xs" c="dimmed" miw={14} ta="right">{num ? `${num[1]}.` : "•"}</Text>
          <Text size="xs" c="dark.4">{renderInline(num ? num[2] : bullet![1])}</Text>
        </Group>
      );
      i++; continue;
    }

    // Nagłówek sekcji (krótka linia zakończona ":")
    if (line.endsWith(":") && line.length < 60) {
      result.push(<Text key={i} size="xs" fw={600} c="dimmed" mt={8} mb={2}>{line}</Text>);
      i++; continue;
    }

    result.push(<Text key={i} size="xs" c="dark.4" my={2}>{renderInline(line)}</Text>);
    i++;
  }
  return result;
}

function renderInline(text: string): React.ReactNode {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return <>{parts.map((p, k) =>
    p.startsWith("**") && p.endsWith("**") ? <strong key={k}>{p.slice(2, -2)}</strong> : <span key={k}>{p}</span>
  )}</>;
}
