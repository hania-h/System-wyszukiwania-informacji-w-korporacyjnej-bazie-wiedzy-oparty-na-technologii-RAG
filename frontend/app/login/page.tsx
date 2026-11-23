"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { Box, Paper, Stack, Title, Text, TextInput, PasswordInput, Button, Alert, Group, Center } from "@mantine/core";
import { IconBooks, IconAlertCircle } from "@tabler/icons-react";
import { login, tokens, getMe, ApiError, isEmail } from "@/lib/api";
import { APP_NAME } from "@/lib/config";

/** Komunikat dla użytkownika: co się stało i co zrobić. */
function loginError(e: unknown): string {
  if (!(e instanceof ApiError)) return "Nie udało się zalogować. Spróbuj ponownie.";
  switch (e.status) {
    case 0: return "Brak połączenia z serwerem. Sprawdź połączenie z siecią i spróbuj ponownie.";
    case 401: return "Nieprawidłowy e-mail lub hasło. Sprawdź wpisane dane i spróbuj ponownie.";
    case 403: return "To konto jest zablokowane. Skontaktuj się z administratorem.";
    case 429: return "Zbyt wiele nieudanych prób logowania. Odczekaj chwilę i spróbuj ponownie.";
    default: return e.message || "Nie udało się zalogować. Spróbuj ponownie.";
  }
}

function checkEmail(value: string): string {
  if (!value.trim()) return "Podaj adres e-mail";
  if (!isEmail(value)) return "Wpisz poprawny adres e-mail, np. jan.kowalski@firma.pl";
  return "";
}

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [emailError, setEmailError] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // Już zalogowany → rozmowa
  useEffect(() => {
    if (!tokens.get()) return;
    getMe().then(() => router.replace("/chat")).catch(() => tokens.clear());
  }, [router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const eErr = checkEmail(email);
    const pErr = password ? "" : "Podaj hasło";
    setEmailError(eErr);
    setPasswordError(pErr);
    if (eErr || pErr) return;
    setLoading(true);
    try {
      const data = await login(email.trim(), password);
      tokens.save(data.access_token);
      router.replace("/chat");
    } catch (err: unknown) {
      setError(loginError(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <Box bg="gray.0" mih="100dvh">
      <Center mih="100dvh" p="md">
        <Stack w="100%" maw={400} gap="lg">
          <Group gap={10} justify="center">
            <IconBooks size={30} stroke={1.6} />
            <Text fw={600} fz={26}>{APP_NAME}</Text>
          </Group>
          <Paper withBorder p="xl" shadow="xs">
            <Title order={3} mb={4}>Zaloguj się</Title>
            <Text size="sm" c="dimmed" mb="lg">Użyj adresu e-mail i hasła otrzymanych od administratora.</Text>
            {error && (
              <Alert color="red" variant="light" icon={<IconAlertCircle size={18} />} mb="md" role="alert">{error}</Alert>
            )}
            <form onSubmit={handleSubmit} noValidate>
              <Stack gap="md">
                <TextInput label="E-mail" type="email" placeholder="jan.kowalski@firma.pl" value={email}
                  onChange={e => { const v = e.currentTarget.value; setEmail(v); if (emailError) setEmailError(checkEmail(v)); }}
                  onBlur={() => email && setEmailError(checkEmail(email))}
                  error={emailError || undefined} autoFocus autoComplete="username" />
                <PasswordInput label="Hasło" value={password}
                  onChange={e => { setPassword(e.currentTarget.value); if (passwordError) setPasswordError(""); }}
                  error={passwordError || undefined} autoComplete="current-password" />
                <Button type="submit" fullWidth loading={loading} mt="xs" size="md">Zaloguj</Button>
              </Stack>
            </form>
          </Paper>
          <Text size="sm" c="dimmed" ta="center">Nie masz konta? Konto zakłada administrator.</Text>
        </Stack>
      </Center>
    </Box>
  );
}
