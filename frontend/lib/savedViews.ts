/**
 * Saved tool views (backend core/views/saved_views.py, 2026-12-02): a tool
 * page as the member set it up, its filters in the address.
 */
import { apiFetch } from "@/lib/api";

export interface SavedView {
  id: number;
  path: string;
  title: string;
  tool: string;
  created_at: string;
}

export const savedViewsAPI = {
  list: () => apiFetch<{ results: SavedView[] }>("/account/saved-views/"),
  save: (view: { path: string; title: string; tool?: string }) =>
    apiFetch<SavedView>("/account/saved-views/", {
      method: "POST",
      body: JSON.stringify(view),
    }),
  remove: (id: number) =>
    apiFetch<void>(`/account/saved-views/${id}/`, { method: "DELETE" }),
};

/** The page the visitor is on, path and query, as a view is stored. */
export function currentView(): string {
  if (typeof window === "undefined") return "";
  return `${window.location.pathname}${window.location.search}`;
}
