// Klient API backendu.
// Adres API: NEXT_PUBLIC_API_URL (wkompilowany przy budowaniu), pusty = ten sam adres co frontend.

export const API = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");

// ---------------------------------------------------------------- typy

export type Level = "read" | "review";

export interface CollectionRef { id: string; name: string; level: Level; }
export interface Me { id: string; email: string; full_name: string; is_admin: boolean; collections: CollectionRef[]; }
export interface CollectionInfo extends CollectionRef { documents: Record<string, number>; }

export type DocStatus = "queued" | "extracting" | "awaiting_review" | "embedding" | "ready" | "failed";
export interface Doc {
  id: string; collection_id: string; filename: string; size_bytes: number; status: DocStatus;
  step: string | null; error: string | null; chunk_count: number; pending_images?: number;
  created_at: string; updated_at: string;
}
export interface UploadResult { created: Doc[]; rejected: { filename: string; reason: string }[]; replaced: string[]; }

export interface ReviewImage {
  id: string; document_id: string; filename: string; page_num: number | null; origin: string;
  width: number | null; height: number | null; status: string; ai_suggestion: string | null; description: string | null;
}
export interface ReviewItem { image_id: string; description?: string; skip?: boolean; }

export interface GrantInfo { user_id: string; email: string; level: Level; }
export interface UserItem {
  id: string; email: string; full_name: string; is_admin: boolean; is_active: boolean;
  created_at: string; last_login: string | null;
}
export interface AuditEntry {
  id: string; created_at: string; actor_email: string; action: string; collection_id: string | null;
  collection_name: string | null; target: string | null; detail: Record<string, unknown> | null;
}
export interface Source {
  collection_id: string; collection_name: string; source_file: string; page_num: number | null;
  block_type: string; score: number; excerpt: string;
}

// ---------------------------------------------------------------- token (osobna sesja per karta)

export const tokens = {
  save: (access: string) => sessionStorage.setItem("access_token", access),
  get: () => (typeof window === "undefined" ? null : sessionStorage.getItem("access_token")),
  clear: () => sessionStorage.removeItem("access_token"),
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

function errorMessage(detail: unknown): string {
  if (Array.isArray(detail)) {
    return detail.map((e: { loc?: string[]; msg?: string }) => {
      const field = e.loc?.[e.loc.length - 1];
      return field === "password" ? "Podaj hasło" : e.msg ?? "Nieprawidłowe dane";
    }).join(", ");
  }
  return typeof detail === "string" ? detail : "Błąd serwera";
}

function onUnauthorized() {
  tokens.clear();
  if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
    window.location.replace("/login");
  }
}

async function request<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const headers: Record<string, string> = { ...(rest.headers as Record<string, string>) };
  const token = tokens.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (json !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(`${API}/api${path}`, { ...rest, headers, body: json !== undefined ? JSON.stringify(json) : rest.body });
  } catch {
    throw new ApiError(0, "Brak połączenia z serwerem");
  }
  if (res.status === 401 && !path.startsWith("/auth/login")) onUnauthorized();
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, errorMessage(data?.detail));
  return data as T;
}

// ---------------------------------------------------------------- auth

export const login = (email: string, password: string) =>
  request<{ access_token: string }>("/auth/login", { method: "POST", json: { email, password } });
export const getMe = () => request<Me>("/me");
/** Unieważnia bieżący token po stronie serwera (czarna lista do końca jego ważności). */
export const logoutRequest = () => request<void>("/auth/logout", { method: "POST" });
export const changePassword = (current_password: string, new_password: string) =>
  request<{ access_token: string }>("/auth/change-password", { method: "POST", json: { current_password, new_password } });
export const canUsePanel = (me: Me) => me.is_admin || me.collections.some(c => c.level === "review");

// ---------------------------------------------------------------- kolekcje i dostęp

export const listCollections = () => request<CollectionInfo[]>("/collections");
export const createCollection = (name: string) =>
  request<{ id: string; name: string }>("/collections", { method: "POST", json: { name } });
export const renameCollection = (id: string, name: string, password: string) =>
  request<{ id: string; name: string }>(`/collections/${id}`, { method: "PATCH", json: { name, password } });
export const deleteCollection = (id: string, password: string) =>
  request<void>(`/collections/${id}`, { method: "DELETE", json: { password } });
export const reindexCollection = (id: string) =>
  request<{ queued: string[] }>(`/collections/${id}/reindex`, { method: "POST" });

export const listGrants = (collectionId: string) => request<GrantInfo[]>(`/collections/${collectionId}/grants`);
export const setGrant = (collectionId: string, user: string, level: Level) =>
  request<GrantInfo>(`/collections/${collectionId}/grants`, { method: "PUT", json: { user, level } });
export const revokeGrant = (collectionId: string, userId: string) =>
  request<void>(`/collections/${collectionId}/grants/${userId}`, { method: "DELETE" });

// ---------------------------------------------------------------- dokumenty

export const listDocuments = (collectionId: string) => request<Doc[]>(`/collections/${collectionId}/documents`);
export function uploadDocuments(collectionId: string, files: File[]) {
  const fd = new FormData();
  files.forEach(f => fd.append("files", f));
  return request<UploadResult>(`/collections/${collectionId}/documents`, { method: "POST", body: fd });
}
export const deleteDocument = (id: string, password: string) =>
  request<void>(`/documents/${id}`, { method: "DELETE", json: { password } });
export const retryDocument = (id: string) => request<Doc>(`/documents/${id}/retry`, { method: "POST" });

// ---------------------------------------------------------------- review obrazów

export const reviewQueue = (collectionId: string) => request<ReviewImage[]>(`/collections/${collectionId}/review`);
export const reviewBatch = (collectionId: string, items: ReviewItem[]) =>
  request<{ updated: number }>(`/collections/${collectionId}/review`, { method: "POST", json: { items } });
export const reviewOne = (imageId: string, item: { description?: string; skip?: boolean }) =>
  request<{ pending_images: number; document_status: DocStatus }>(`/images/${imageId}`, { method: "POST", json: item });

/** Obraz wymaga tokenu, więc pobieramy go jako blob i zwracamy adres do <img src>. */
export async function imageUrl(imageId: string): Promise<string> {
  const res = await fetch(`${API}/api/images/${imageId}/file`, { headers: { Authorization: `Bearer ${tokens.get()}` } });
  if (!res.ok) throw new ApiError(res.status, "Nie udało się wczytać obrazu");
  return URL.createObjectURL(await res.blob());
}

// ---------------------------------------------------------------- użytkownicy i historia

export const listUsers = () => request<UserItem[]>("/admin/users");
export const createUser = (u: { email: string; full_name: string; password: string; is_admin: boolean }) =>
  request<UserItem>("/admin/users", { method: "POST", json: u });
export const updateUser = (id: string, patch: Partial<{ full_name: string; is_admin: boolean; is_active: boolean; password: string }>) =>
  request<UserItem>(`/admin/users/${id}`, { method: "PATCH", json: patch });
export const deleteUser = (id: string, password: string) =>
  request<void>(`/admin/users/${id}`, { method: "DELETE", json: { password } });
export const auditLog = () => request<AuditEntry[]>("/admin/audit-log?limit=1000");

export const MIN_PASSWORD_LENGTH = 8;
export const LEVEL_LABEL: Record<Level, string> = { read: "odczyt", review: "edycja" };

/** Polska odmiana: plural(5, ["kolekcja", "kolekcje", "kolekcji"]) → "kolekcji". */
export function plural(n: number, [one, few, many]: [string, string, string]): string {
  if (n === 1) return one;
  const d = n % 10, h = n % 100;
  return d >= 2 && d <= 4 && (h < 12 || h > 14) ? few : many;
}
export const isEmail = (v: string) => /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim());

// ---------------------------------------------------------------- czat (SSE przez fetch)

export interface AskHandlers {
  onSources(sources: Source[]): void;
  onToken(text: string): void;
}

/** POST /api/ask. Zdarzenia: sources, token (wiele), done albo error. Rzuca ApiError przy błędzie. */
export async function ask(question: string, collectionIds: string[] | null, handlers: AskHandlers, signal?: AbortSignal) {
  const res = await fetch(`${API}/api/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream", Authorization: `Bearer ${tokens.get()}` },
    body: JSON.stringify({ question, collection_ids: collectionIds }),
    signal,
  });
  if (res.status === 401) onUnauthorized();
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => null);
    throw new ApiError(res.status, errorMessage(data?.detail));
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep: number;
      while ((sep = buffer.indexOf("\n\n")) !== -1) {
        const raw = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        let event = "message", data = "";
        for (const line of raw.split("\n")) {
          if (line.startsWith("event: ")) event = line.slice(7);
          else if (line.startsWith("data: ")) data += line.slice(6);
        }
        if (!data) continue;                       // np. komentarz ": ping"
        const payload = JSON.parse(data);
        if (event === "sources") handlers.onSources(payload);
        else if (event === "token") handlers.onToken(payload.text);
        else if (event === "error") throw new ApiError(500, payload.message || "Błąd serwera");
        else if (event === "done") return;
      }
    }
  } finally {
    reader.cancel().catch(() => {});
  }
}
