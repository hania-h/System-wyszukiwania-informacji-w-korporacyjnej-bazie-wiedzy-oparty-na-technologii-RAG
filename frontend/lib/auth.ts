import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { notifications } from "@mantine/notifications";
import { tokens, getMe, logoutRequest, canUsePanel, Me, ApiError } from "./api";
import { cache } from "./cache";
import { AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";

/**
 * Sprawdza zalogowanie i uprawnienia. need:
 *  - "panel": admin albo poziom edycji w co najmniej jednej kolekcji,
 *  - "admin": tylko admin.
 */
export async function requireAuth(router: AppRouterInstance, need?: "panel" | "admin"): Promise<Me | null> {
  if (!tokens.get()) {
    router.replace("/login");
    return null;
  }
  try {
    const me = cache.set("me", await getMe());
    if (need === "admin" && !me.is_admin) { router.replace("/chat"); return null; }
    if (need === "panel" && !canUsePanel(me)) { router.replace("/chat"); return null; }
    return me;
  } catch (e) {
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
      tokens.clear();
      router.replace("/login");
    } else {
      // Awaria serwera (np. 503 przy niedostępnym Redisie) albo sieci: bez wylogowania, tylko komunikat.
      notifications.show({ id: "server-unavailable", color: "red", radius: "md", title: "Serwer niedostępny",
        message: e instanceof Error && e.message ? e.message : "Spróbuj ponownie za chwilę." });
    }
    return null;
  }
}

function allowed(me: Me, need?: "panel" | "admin") {
  return need === "admin" ? me.is_admin : need === "panel" ? canUsePanel(me) : true;
}

/**
 * Zalogowany użytkownik dla strony; null do czasu sprawdzenia (albo przekierowania).
 * Po pierwszym wczytaniu zwraca od razu zapamiętane dane, a sprawdza je ponownie w tle,
 * więc przejście między widokami nie pokazuje pustej strony.
 */
export function useMe(need?: "panel" | "admin"): Me | null {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(() => {
    const c = cache.get<Me>("me");
    return c && tokens.get() && allowed(c, need) ? c : null;
  });
  // null bez przekierowania = chwilowa awaria: zostają ostatnie znane dane, strona nie znika
  useEffect(() => { requireAuth(router, need).then(m => { if (m) setMe(m); }); }, [router, need]);
  return me;
}

/** Inicjały do awatara: z imienia i nazwiska, a gdy go brak, z adresu e-mail. */
export function initials(name: string | null | undefined, email: string): string {
  const parts = (name ?? "").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return email.slice(0, 2).toUpperCase();
}

/**
 * Wylogowanie: najpierw unieważnienie tokenu w API (czarna lista), potem wyczyszczenie przeglądarki.
 * Gdy API nie odpowie w ciągu 3 s, użytkownik i tak zostaje wylogowany lokalnie.
 */
export async function logout(router: AppRouterInstance) {
  if (tokens.get()) {
    try {
      await Promise.race([logoutRequest(), new Promise((_, reject) => setTimeout(reject, 3000))]);
    } catch { /* wylogowanie lokalne mimo błędu */ }
  }
  tokens.clear();
  cache.clear();
  try {
    sessionStorage.removeItem("chat_messages");
    sessionStorage.removeItem("chat_collections");
  } catch {}
  router.replace("/login");
}
