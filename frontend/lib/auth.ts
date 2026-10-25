import { tokens, getMe, canUsePanel, Me, ApiError } from "./api";
import { AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";

/**
 * Sprawdza zalogowanie i uprawnienia. need:
 *  - "panel": admin albo poziom review w co najmniej jednej kolekcji,
 *  - "admin": tylko admin.
 */
export async function requireAuth(router: AppRouterInstance, need?: "panel" | "admin"): Promise<Me | null> {
  if (!tokens.get()) {
    router.replace("/login");
    return null;
  }
  try {
    const me = await getMe();
    if (need === "admin" && !me.is_admin) { router.replace("/chat"); return null; }
    if (need === "panel" && !canUsePanel(me)) { router.replace("/chat"); return null; }
    return me;
  } catch (e) {
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
      tokens.clear();
      router.replace("/login");
    }
    return null;
  }
}
