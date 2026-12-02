/**
 * The forums' index API (backend core/views/forums.py, rules in
 * core/forum_activity.py): the most active company forums over a window,
 * a search by company name or ticker, and Join / Leave (follow).
 */

import { apiFetch } from "@/lib/api";

export type ForumWindow = "24h" | "3d" | "7d";
export type ForumSort = "active" | "members" | "recent";

export const FORUM_WINDOWS: { value: ForumWindow; label: string }[] = [
  { value: "24h", label: "24 hours" },
  { value: "3d", label: "3 days" },
  { value: "7d", label: "7 days" },
];

export const FORUM_SORTS: { value: ForumSort; label: string }[] = [
  { value: "active", label: "Most active" },
  { value: "members", label: "Most members" },
  { value: "recent", label: "Latest message" },
];

export interface ForumRow {
  company_id: number;
  name: string;
  ticker: string;
  exchange: string;
  logo_url: string;
  profile_path: string;
  /** The company profile's Community Forum tab. */
  forum_path: string;
  /** Over the chosen window: messages that start a thread. */
  posts: number;
  /** Over the chosen window: replies. */
  comments: number;
  /** Over the chosen window: distinct authors. */
  participants: number;
  /** Members who joined (follow) the forum. */
  members: number;
  score: number;
  /** The forum's newest message, any date. */
  last_active: string | null;
  joined: boolean;
  /** Suggestions only: press releases in the window. */
  releases?: number;
}

export interface ForumPage {
  window: ForumWindow;
  sort: ForumSort;
  page: number;
  page_size: number;
  total: number;
  has_more: boolean;
  results: ForumRow[];
  /** First page of the active list only: forums to start. */
  suggestions: ForumRow[];
  weights: Record<string, number>;
}

export interface ForumListParams {
  window: ForumWindow;
  sort: ForumSort;
  page: number;
  mine: boolean;
}

/* Pages already fetched this page load, for a minute: switching the window
   or the tab back shows them at once. A join or leave clears them, since
   every row carries the reader's own `joined`. */
const CACHE_MS = 60_000;
const pageCache = new Map<string, { at: number; data: ForumPage }>();
/* Bumped by every clear. A request already on its way when the cache was
   cleared read the memberships before the change, so it may not refill the
   cache with that page (code review, 2026-12-01). */
let cacheGeneration = 0;

function cacheKey(p: ForumListParams, signedIn: boolean): string {
  return `${signedIn ? "m" : "v"}|${p.window}|${p.sort}|${p.page}|${p.mine ? 1 : 0}`;
}

export function cachedForums(
  p: ForumListParams,
  signedIn: boolean,
): ForumPage | null {
  const hit = pageCache.get(cacheKey(p, signedIn));
  return hit && Date.now() - hit.at < CACHE_MS ? hit.data : null;
}

export function clearForumCache(): void {
  pageCache.clear();
  cacheGeneration += 1;
}

export async function fetchForums(
  p: ForumListParams,
  signedIn: boolean,
  signal?: AbortSignal,
): Promise<ForumPage> {
  const qs = new URLSearchParams({
    window: p.window,
    sort: p.sort,
    page: String(p.page),
  });
  if (p.mine) qs.set("mine", "1");
  const generation = cacheGeneration;
  const data = await apiFetch<ForumPage>(`/forums/active/?${qs}`, { signal });
  if (generation === cacheGeneration) {
    pageCache.set(cacheKey(p, signedIn), { at: Date.now(), data });
  }
  return data;
}

/**
 * The company's forum tab with a release in the reader's message box,
 * unsent (2026-12-02): discussion attached to the record it is about, the
 * reader's own words around it. `profilePath` is the company's profile
 * address (companyHref).
 */
export function discussHref(
  profilePath: string,
  title: string,
  url?: string | null,
): string {
  const draft = `${title.trim()}${url ? `\n${url}` : ""}\n\n`;
  const qs = new URLSearchParams({ tab: "forum", discuss: draft });
  return `${profilePath}?${qs}`;
}

/** The longest query the server reads (core/forum_activity.QUERY_MAX_CHARS). */
export const FORUM_QUERY_MAX = 50;

/** A search box's text as it is sent: control characters out, whitespace
 *  collapsed, at most FORUM_QUERY_MAX characters. The server cleans it
 *  again; this keeps an empty or overlong query from being sent at all. */
export function cleanForumQuery(raw: string): string {
  return (
    raw
      .replace(/[\u0000-\u001f\u007f]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      // A ticker written as a cashtag ("$NFG"), as the server reads it:
      // "$" alone is then no query, not a search for "$".
      .replace(/^\$+/, "")
      .trim()
      .slice(0, FORUM_QUERY_MAX)
  );
}

export function searchForums(
  query: string,
  signal?: AbortSignal,
): Promise<{ query: string; results: ForumRow[] }> {
  return apiFetch(`/forums/search/?q=${encodeURIComponent(query)}`, {
    signal,
  });
}

export function setForumMembership(
  companyId: number,
  join: boolean,
): Promise<{ company_id: number; joined: boolean; members: number }> {
  return apiFetch(`/forums/${companyId}/membership/`, {
    method: join ? "POST" : "DELETE",
  });
}

export function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/** Fired after a forum is joined outside the page's own buttons (the
 *  sign-up replay in components/PendingActions.tsx), so an open /forums
 *  page shows it at once. */
export const FORUM_JOINED_EVENT = "jmi:forum-joined";

export interface ForumJoinedDetail {
  companyId: number;
  members: number;
}

export function announceForumJoined(detail: ForumJoinedDetail): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<ForumJoinedDetail>(FORUM_JOINED_EVENT, { detail }),
  );
}
