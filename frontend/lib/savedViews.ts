/**
 * Saved tool views (backend core/views/saved_views.py, 2026-12-02): a tool
 * page as the member set it up, its filters in the address.
 */
import { useEffect, useState } from "react";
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

/* What the tool shows, in words ("Aston Bay Holdings", "gold, 12 months"),
   for the saved view's title (2026-12-02): "Dilution Tracker (filtered)"
   three times on the dashboard said nothing. Kept with the page's path so
   a label one tool set is never read on another tool's page. */
let viewLabel: { path: string; label: string } | null = null;

/** The label the current page's tool published, or null. */
export function currentViewLabel(): string | null {
  if (typeof window === "undefined" || !viewLabel) return null;
  return viewLabel.path === window.location.pathname ? viewLabel.label : null;
}

/**
 * Put the tool's state in the address and name it (2026-12-02). Until then
 * the tools read `?company_id=` and the like on arrival and never wrote
 * them back, so "Save this view" saved the bare page. `null` or "" removes
 * a parameter; other parameters (`via`) are left as they are. Uses
 * history.replaceState: no navigation, no new history entry, nothing
 * refetched.
 */
export function publishView(
  params: Record<string, string | null | undefined>,
  label: string | null,
) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  let changed = false;
  for (const [key, value] of Object.entries(params)) {
    const now = url.searchParams.get(key);
    if (value == null || value === "") {
      if (now !== null) {
        url.searchParams.delete(key);
        changed = true;
      }
    } else if (now !== value) {
      url.searchParams.set(key, value);
      changed = true;
    }
  }
  if (changed) {
    window.history.replaceState(
      window.history.state,
      "",
      `${url.pathname}${url.search}${url.hash}`,
    );
  }
  viewLabel = label
    ? { path: window.location.pathname, label: label.slice(0, 120) }
    : null;
}

/**
 * A filter tool's own state from the address, read once on mount (the
 * pages are prerendered, so it cannot be the initial state: hydration would
 * not match). Returns true once read, for useToolView's `ready`. `adopt`
 * sets the tool's state from the parameters it recognises (oneOf /
 * plainText below).
 */
export function useAdoptFromAddress(
  adopt: (params: URLSearchParams) => void,
): boolean {
  const [read, setRead] = useState(false);
  useEffect(() => {
    if (read) return;
    adopt(new URLSearchParams(window.location.search));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the address is read once, on mount
    setRead(true);
    // `adopt` runs once and only calls state setters, which never change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [read]);
  return read;
}

/** `value` when it is one of `allowed`, else null: a parameter from the
 *  address is only ever one of the tool's own options. */
export function oneOf(value: string | null, allowed: readonly string[]) {
  return value !== null && allowed.includes(value) ? value : null;
}

/** A free-text filter from the address (a search, a commodity or country
 *  the tool lists from its data), or null when it does not look like one. */
export function plainText(value: string | null, max = 60): string | null {
  const v = (value || "").trim();
  return v && v.length <= max && /^[\p{L}\p{N} .,&'()/-]+$/u.test(v) ? v : null;
}

/**
 * publishView whenever the tool's state changes, once `ready`: a tool that
 * adopts its state from the address must not write before it has read it,
 * or the first write would erase what it was about to adopt.
 */
export function useToolView(
  params: Record<string, string | null | undefined>,
  label: string | null,
  ready: boolean,
) {
  const key = JSON.stringify(params);
  useEffect(() => {
    if (!ready) return;
    publishView(JSON.parse(key), label);
  }, [key, label, ready]);
}
