"use client";

import { useState } from "react";
import { Stack, Group, Title, Text, Paper, Table, Badge, Avatar, PasswordInput, Button, Alert } from "@mantine/core";
import { IconFolders, IconLock, IconCheck, IconAlertCircle } from "@tabler/icons-react";
import { changePassword, tokens, ApiError, MIN_PASSWORD_LENGTH, LEVEL_LABEL, plural } from "@/lib/api";
import { useMe, initials } from "@/lib/auth";
import AppLayout from "@/components/AppLayout";

type Field = "current" | "next" | "repeat";

export default function AccountPage() {
  const me = useMe();
  const [form, setForm] = useState<Record<Field, string>>({ current: "", next: "", repeat: "" });
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});
  const [result, setResult] = useState<{ text: string; error?: boolean } | null>(null);
  const [saving, setSaving] = useState(false);

  function validate(): Partial<Record<Field, string>> {
    const e: Partial<Record<Field, string>> = {};
    if (!form.current) e.current = "Podaj obecne hasło";
    if (form.next.length < MIN_PASSWORD_LENGTH) e.next = `Nowe hasło musi mieć co najmniej ${MIN_PASSWORD_LENGTH} znaków`;
    else if (form.next === form.current) e.next = "Nowe hasło musi się różnić od obecnego";
    if (!e.next && form.repeat !== form.next) e.repeat = "Hasła nie są zgodne";
    return e;
  }

  async function submit(ev: React.FormEvent) {
    ev.preventDefault();
    setResult(null);
    const e = validate();
    setErrors(e);
    if (Object.keys(e).length) return;
    setSaving(true);
    try {
      const r = await changePassword(form.current, form.next);
      tokens.save(r.access_token);            // ta sesja zostaje, pozostałe tracą ważność
      setForm({ current: "", next: "", repeat: "" });
      setResult({ text: "Hasło zostało zmienione. Sesje otwarte na innych urządzeniach zostały zakończone." });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) setErrors({ current: "Obecne hasło jest nieprawidłowe" });
      else setResult({ text: err instanceof Error ? err.message : "Nie udało się zmienić hasła", error: true });
    } finally {
      setSaving(false);
    }
  }

  const field = (name: Field) => ({
    value: form[name],
    error: errors[name],
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      setForm({ ...form, [name]: e.currentTarget.value });
      setErrors({ ...errors, [name]: undefined });
    },
  });

  if (!me) return null;
  const n = me.collections.length;

  return (
    <AppLayout me={me} active="account">
      <Stack maw={760} mx="auto" gap="lg">
        <Group gap="md">
          <Avatar size={64} radius="xl" color="dark">{initials(me.full_name, me.email)}</Avatar>
          <div>
            <Group gap="xs">
              <Title order={2}>{me.full_name || me.email}</Title>
              <Badge color={me.is_admin ? "dark" : "gray"}>{me.is_admin ? "administrator" : "użytkownik"}</Badge>
            </Group>
            <Text c="dimmed" size="sm">{me.email}</Text>
          </div>
        </Group>

        <Paper withBorder p="md" data-section="access">
          <Group justify="space-between" mb="sm">
            <Title order={4}>Dostęp do kolekcji</Title>
            <Text size="sm" c="dimmed">{n} {plural(n, ["kolekcja", "kolekcje", "kolekcji"])}</Text>
          </Group>
          {n === 0
            ? <Text size="sm" c="dimmed">Nie masz jeszcze dostępu do żadnej kolekcji.</Text>
            : (
              <Table verticalSpacing="sm">
                <Table.Tbody>
                  {me.collections.map(c => (
                    <Table.Tr key={c.id}>
                      <Table.Td><Group gap={8}><IconFolders size={18} stroke={1.6} /><Text size="sm">{c.name}</Text></Group></Table.Td>
                      <Table.Td ta="right"><Badge color={c.level === "review" ? "dark" : "gray"}>{LEVEL_LABEL[c.level]}</Badge></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          <Text size="xs" c="dimmed" mt="sm">
            {me.is_admin
              ? "Jako administrator masz pełny dostęp do wszystkich kolekcji."
              : "O dostęp do kolejnych kolekcji poproś administratora."}
          </Text>
        </Paper>

        <Paper withBorder p="md" data-section="password">
          <Group gap={8} mb="sm"><IconLock size={18} /><Title order={4}>Zmiana hasła</Title></Group>
          <form onSubmit={submit} noValidate>
            <Stack gap="sm" maw={420}>
              <PasswordInput label="Obecne hasło" autoComplete="current-password" {...field("current")} />
              <PasswordInput label="Nowe hasło" description={`Co najmniej ${MIN_PASSWORD_LENGTH} znaków`} autoComplete="new-password" {...field("next")} />
              <PasswordInput label="Powtórz nowe hasło" autoComplete="new-password" {...field("repeat")} />
              <Group><Button type="submit" loading={saving}>Zmień hasło</Button></Group>
              {result && (
                <Alert variant="light" color={result.error ? "red" : "green"}
                  icon={result.error ? <IconAlertCircle size={16} /> : <IconCheck size={16} />}>
                  {result.text}
                </Alert>
              )}
            </Stack>
          </form>
        </Paper>
      </Stack>
    </AppLayout>
  );
}
