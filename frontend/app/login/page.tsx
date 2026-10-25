"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import Header from "@/components/Header";
import { login, tokens, getMe } from "@/lib/api";
import styles from "./page.module.css";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  // Już zalogowany → czat
  useEffect(() => {
    if (!tokens.get()) return;
    getMe().then(() => router.replace("/chat")).catch(() => tokens.clear());
  }, [router]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const data = await login(email, password);
      tokens.save(data.access_token);
      router.replace("/chat");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Błąd logowania");
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <Header />
      <main className={styles.main}>
        <div className={styles.box}>
          <h2>Zaloguj się</h2>
          {error && <p className="auth-error">{error}</p>}
          <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <input className="auth-input" type="email" placeholder="E-mail..." value={email}
              onChange={e => setEmail(e.target.value)} required autoFocus autoComplete="username" />
            <input className="auth-input" type="password" placeholder="Hasło..." value={password}
              onChange={e => setPassword(e.target.value)} required autoComplete="current-password" />
            <button className="auth-btn" type="submit" disabled={loading}>{loading ? "Logowanie..." : "Zaloguj"}</button>
          </form>
          <p className="auth-foot">Konto zakłada administrator.</p>
        </div>
      </main>
    </>
  );
}
