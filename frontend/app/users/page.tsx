"use client";

import { useState, useEffect, useCallback } from "react";
import {
  Stack, Group, Title, Text, Paper, Table, Badge, ActionIcon, Avatar, Menu, TextInput, PasswordInput, Checkbox, Button,
  SimpleGrid, Alert,
} from "@mantine/core";
import { IconDots, IconShield, IconShieldOff, IconLock, IconLockOpen, IconKey, IconTrash, IconUserPlus } from "@tabler/icons-react";
import { Me, UserItem, listUsers, createUser, updateUser, deleteUser, isEmail, MIN_PASSWORD_LENGTH } from "@/lib/api";
import { useMe, initials } from "@/lib/auth";
import AppLayout from "@/components/AppLayout";
import { cache } from "@/lib/cache";
import { Modal, useModal, notifyError, notifyOk } from "@/components/Modals";

export default function UsersPage() {
  const me = useMe("admin");
  const modalApi = useModal();
  const [users, setUsers] = useState<UserItem[]>(() => cache.get<UserItem[]>("users") ?? []);
  const refresh = useCallback(async () => { setUsers(cache.set("users", await listUsers())); }, []);
  useEffect(() => { if (me) refresh().catch(notifyError); }, [me, refresh]);
  if (!me) return null;
  return (
    <AppLayout me={me} active="users">
      <Modal modal={modalApi.modal} onClose={modalApi.close} />
      <Stack maw={1000} mx="auto" gap="lg">
        <Title order={2}>Użytkownicy</Title>
        <AddUser onCreated={refresh} />
        <UsersList me={me} users={users} refresh={refresh} modalApi={modalApi} />
      </Stack>
    </AppLayout>
  );
}

type Errors = Partial<Record<"email" | "password", string>>;

function AddUser({ onCreated }: { onCreated: () => Promise<void> }) {
  const empty = { email: "", full_name: "", password: "", is_admin: false };
  const [form, setForm] = useState(empty);
  const [errors, setErrors] = useState<Errors>({});
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    const errs: Errors = {};
    if (!isEmail(form.email)) errs.email = "Wpisz poprawny adres e-mail, np. jan.kowalski@firma.pl";
    if (form.password.length < MIN_PASSWORD_LENGTH) errs.password = `Hasło musi mieć co najmniej ${MIN_PASSWORD_LENGTH} znaków`;
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setSaving(true);
    try {
      const u = await createUser({ ...form, email: form.email.trim() });
      setMsg({ text: `Utworzono konto ${u.email}. Przekaż hasło użytkownikowi, a dostęp do kolekcji nadaj w widoku Kolekcje.` });
      setForm(empty);
      await onCreated();
    } catch (err) { setMsg({ text: err instanceof Error ? err.message : "Błąd", error: true }); }
    finally { setSaving(false); }
  }

  return (
    <Paper withBorder p="md">
      <Title order={4} mb="sm">Dodaj użytkownika</Title>
      <form onSubmit={submit} noValidate>
        <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
          <TextInput label="E-mail" placeholder="jan.kowalski@firma.pl" value={form.email} error={errors.email}
            autoComplete="off" name="new-user-email"
            onChange={e => { setForm({ ...form, email: e.currentTarget.value }); setErrors({ ...errors, email: undefined }); }} />
          <TextInput label="Imię i nazwisko" placeholder="Jan Kowalski" value={form.full_name} autoComplete="off"
            onChange={e => setForm({ ...form, full_name: e.currentTarget.value })} />
          <PasswordInput label="Hasło początkowe" description={errors.password ? undefined : `Co najmniej ${MIN_PASSWORD_LENGTH} znaków`} value={form.password} error={errors.password}
            inputWrapperOrder={["label", "input", "description", "error"]} autoComplete="new-password"
            onChange={e => { setForm({ ...form, password: e.currentTarget.value }); setErrors({ ...errors, password: undefined }); }} />
        </SimpleGrid>
        <Group mt="md" justify="space-between">
          <Checkbox label="Administrator" checked={form.is_admin} onChange={e => setForm({ ...form, is_admin: e.currentTarget.checked })} />
          <Button type="submit" loading={saving} leftSection={<IconUserPlus size={16} />}>Dodaj użytkownika</Button>
        </Group>
      </form>
      {msg && <Alert mt="md" color={msg.error ? "red" : "green"} variant="light">{msg.text}</Alert>}
    </Paper>
  );
}

function UsersList({ me, users, refresh, modalApi }: {
  me: Me; users: UserItem[]; refresh: () => Promise<void>; modalApi: ReturnType<typeof useModal>;
}) {
  const { confirmPw, askInput, confirm, close } = modalApi;

  function patch(u: UserItem, p: Parameters<typeof updateUser>[1], title: string, desc: string, label: string, danger = false) {
    confirm({ title, desc, confirmLabel: label, danger }, async () => { await updateUser(u.id, p); await refresh(); });
  }

  function resetPassword(u: UserItem) {
    askInput({ title: "Reset hasła", type: "password", placeholder: "Nowe hasło", submitLabel: "Zmień hasło",
      desc: `Nowe hasło dla ${u.email} (min. ${MIN_PASSWORD_LENGTH} znaków). Jego dotychczasowe sesje zostaną wylogowane.` },
      async pw => {
        if (pw.length < MIN_PASSWORD_LENGTH) throw new Error(`Hasło musi mieć co najmniej ${MIN_PASSWORD_LENGTH} znaków`);
        await updateUser(u.id, { password: pw });
        close();
        notifyOk(`Zmieniono hasło ${u.email}.`);
      });
  }

  function remove(u: UserItem) {
    confirmPw("Usuń użytkownika", `Usunąć konto ${u.email}? Tej operacji nie można cofnąć.`, async pw => {
      await deleteUser(u.id, pw);
      await refresh();
    });
  }

  return (
    <Paper withBorder p="md">
      <Group justify="space-between" mb="sm">
        <Title order={4}>Lista kont</Title>
        <Text size="sm" c="dimmed">{users.length}</Text>
      </Group>
      <Table verticalSpacing="sm" highlightOnHover>
        <Table.Thead>
          <Table.Tr><Table.Th>Użytkownik</Table.Th><Table.Th>Rola</Table.Th><Table.Th>Stan</Table.Th><Table.Th>Ostatnie logowanie</Table.Th><Table.Th w={50} /></Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {users.map(u => {
            const self = u.id === me.id;
            return (
              <Table.Tr key={u.id} data-user={u.email}>
                <Table.Td>
                  <Group gap="sm" wrap="nowrap">
                    <Avatar size={32} radius="xl" color={u.is_admin ? "dark" : "gray"}>{initials(u.full_name, u.email)}</Avatar>
                    <div>
                      <Text size="sm">{u.full_name || "—"}{self && <Text span c="dimmed" size="sm"> (Ty)</Text>}</Text>
                      <Text size="xs" c="dimmed">{u.email}</Text>
                    </div>
                  </Group>
                </Table.Td>
                <Table.Td><Badge color={u.is_admin ? "dark" : "gray"}>{u.is_admin ? "administrator" : "użytkownik"}</Badge></Table.Td>
                <Table.Td><Badge color={u.is_active ? "green" : "red"}>{u.is_active ? "aktywne" : "zablokowane"}</Badge></Table.Td>
                <Table.Td><Text size="sm" c="dimmed">{u.last_login ? new Date(u.last_login).toLocaleString("pl-PL") : "jeszcze się nie logował"}</Text></Table.Td>
                <Table.Td>
                  <Menu position="bottom-end" width={230}>
                    <Menu.Target>
                      <ActionIcon variant="subtle" color="gray" aria-label={`Akcje: ${u.email}`}><IconDots size={18} /></ActionIcon>
                    </Menu.Target>
                    <Menu.Dropdown>
                      {!self && (u.is_admin
                        ? <Menu.Item leftSection={<IconShieldOff size={16} />} onClick={() => patch(u, { is_admin: false }, "Odbierz uprawnienia administratora", `Odebrać ${u.email} uprawnienia administratora?`, "Odbierz")}>Odbierz administratora</Menu.Item>
                        : <Menu.Item leftSection={<IconShield size={16} />} onClick={() => patch(u, { is_admin: true }, "Nadaj uprawnienia administratora", `Nadać ${u.email} uprawnienia administratora? Będzie miał dostęp do wszystkich kolekcji.`, "Nadaj")}>Nadaj administratora</Menu.Item>)}
                      {!self && (u.is_active
                        ? <Menu.Item leftSection={<IconLock size={16} />} onClick={() => patch(u, { is_active: false }, "Zablokuj konto", `Zablokować konto ${u.email}? Zostanie natychmiast wylogowany.`, "Zablokuj", true)}>Zablokuj</Menu.Item>
                        : <Menu.Item leftSection={<IconLockOpen size={16} />} onClick={() => patch(u, { is_active: true }, "Odblokuj konto", `Odblokować konto ${u.email}?`, "Odblokuj")}>Odblokuj</Menu.Item>)}
                      <Menu.Item leftSection={<IconKey size={16} />} onClick={() => resetPassword(u)}>Reset hasła</Menu.Item>
                      {!self && (
                        <>
                          <Menu.Divider />
                          <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={() => remove(u)}>Usuń konto</Menu.Item>
                        </>
                      )}
                    </Menu.Dropdown>
                  </Menu>
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
    </Paper>
  );
}
