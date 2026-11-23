"use client";

import { useState } from "react";
import { Modal as MModal, Text, PasswordInput, TextInput, Button, Group, Stack } from "@mantine/core";
import { notifications } from "@mantine/notifications";

export const errMsg = (e: unknown) => (e instanceof Error ? e.message : "Błąd");

/** Krótki komunikat w rogu ekranu (zamiast alert()). */
export function notifyError(e: unknown) {
  notifications.show({ color: "red", title: "Nie udało się", message: errMsg(e), radius: "md" });
}
export function notifyOk(message: string) {
  notifications.show({ color: "green", message, radius: "md" });
}

export type ModalState =
  | { kind: "password"; title: string; desc: string; onConfirm: (pw: string) => Promise<void> }
  | { kind: "input"; title: string; desc: string; initial?: string; type?: "text" | "password"; placeholder?: string; submitLabel?: string; onSubmit: (v: string) => Promise<void> }
  | { kind: "confirm"; title: string; desc: string; confirmLabel?: string; danger?: boolean; onConfirm: () => Promise<void> };

function Body({ modal, onClose }: { modal: ModalState; onClose: () => void }) {
  const [value, setValue] = useState(modal.kind === "input" ? modal.initial ?? "" : "");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const needsValue = modal.kind !== "confirm";

  async function submit() {
    if (needsValue && !value.trim()) return;
    setErr(""); setLoading(true);
    try {
      if (modal.kind === "password") await modal.onConfirm(value);
      else if (modal.kind === "input") await modal.onSubmit(value.trim());
      else await modal.onConfirm();
    } catch (e) { setErr(errMsg(e)); } finally { setLoading(false); }
  }

  const confirmLabel = modal.kind === "password" ? "Potwierdź"
    : modal.kind === "input" ? modal.submitLabel ?? "Zapisz"
    : modal.confirmLabel ?? "Potwierdź";
  const danger = modal.kind === "confirm" && modal.danger;

  return (
    <form onSubmit={e => { e.preventDefault(); submit(); }}>
      <Stack gap="md">
        <Text size="sm" c="dimmed">{modal.desc}</Text>
        {modal.kind === "password" && (
          <PasswordInput data-autofocus placeholder="Twoje hasło" label="Potwierdź swoim hasłem" value={value}
            onChange={e => setValue(e.currentTarget.value)} error={err || undefined} />
        )}
        {modal.kind === "input" && (modal.type === "password"
          ? <PasswordInput data-autofocus placeholder={modal.placeholder} value={value} onChange={e => setValue(e.currentTarget.value)} error={err || undefined} />
          : <TextInput data-autofocus placeholder={modal.placeholder} value={value} onChange={e => setValue(e.currentTarget.value)} error={err || undefined} />)}
        {modal.kind === "confirm" && err && <Text size="sm" c="red">{err}</Text>}
        <Group justify="flex-end" gap="xs">
          <Button variant="default" onClick={onClose}>Anuluj</Button>
          <Button type="submit" color={danger ? "red" : undefined} loading={loading} disabled={needsValue && !value.trim()}>
            {confirmLabel}
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

/** Wyświetla aktywne okno: potwierdzenie hasłem, pole tekstowe albo zwykłe potwierdzenie. */
export function Modal({ modal, onClose }: { modal: ModalState | null; onClose: () => void }) {
  return (
    <MModal opened={!!modal} onClose={onClose} title={modal?.title} size="md">
      {/* key: nowe okno = świeży stan pola */}
      {modal && <Body key={modal.title + modal.desc} modal={modal} onClose={onClose} />}
    </MModal>
  );
}

/** Wspólne pomocniki okien dla stron panelu. */
export function useModal() {
  const [modal, setModal] = useState<ModalState | null>(null);
  const close = () => setModal(null);
  function confirmPw(title: string, desc: string, action: (pw: string) => Promise<void>) {
    setModal({ kind: "password", title, desc, onConfirm: async pw => { await action(pw); close(); } });
  }
  function askInput(opts: Omit<Extract<ModalState, { kind: "input" }>, "kind" | "onSubmit">, action: (v: string) => Promise<void>) {
    setModal({ kind: "input", ...opts, onSubmit: action });
  }
  function confirm(opts: Omit<Extract<ModalState, { kind: "confirm" }>, "kind" | "onConfirm">, action: () => Promise<void>) {
    setModal({ kind: "confirm", ...opts, onConfirm: async () => { await action(); close(); } });
  }
  return { modal, close, confirmPw, askInput, confirm };
}
