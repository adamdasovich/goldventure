"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { ago } from "@/lib/format";
import { trackForums } from "@/lib/analytics";
import { savePendingAction } from "@/lib/pendingAction";
import { withMembership, type MembershipSnapshot } from "@/lib/forumMembership";
import {
  FORUM_JOINED_EVENT,
  FORUM_QUERY_MAX,
  FORUM_SORTS,
  FORUM_WINDOWS,
  cachedForums,
  cleanForumQuery,
  clearForumCache,
  fetchForums,
  isAbort,
  searchForums,
  setForumMembership,
  type ForumJoinedDetail,
  type ForumRow,
  type ForumSort,
  type ForumWindow,
} from "@/lib/forums";

/*
 * The company forums' index (/forums, 2026-12-01). Two tabs (the most
 * active forums over a window, the reader's own), a search by company name
 * or ticker that takes the list's place while it has words in it, and Join
 * / Leave on every row (follow; posting needs no join). Rules and the score:
 * backend core/forum_activity.py.
 *
 * Request state is held by the key it answers (`list.key`, `search.key`):
 * loading is "the held key is not the wanted one", so no effect sets state
 * before its request returns, and a stale answer can never be shown as the
 * current one (each request is also aborted when its key changes).
 */

type Tab = "active" | "mine";
type ListName = "active" | "suggested" | "mine" | "search";

const SEARCH_DEBOUNCE_MS = 250;
const SKELETON_ROWS = 5;
/** Suggestions shown under a search that found nothing. */
const NO_RESULT_SUGGESTIONS = 5;

const WINDOW_WORDS: Record<ForumWindow, string> = {
  "24h": "24 hours",
  "3d": "3 days",
  "7d": "7 days",
};

const TABS: { id: Tab; label: string }[] = [
  { id: "active", label: "Most active" },
  { id: "mine", label: "My forums" },
];

interface ListState {
  key: string;
  rows: ForumRow[];
  suggested: ForumRow[];
  page: number;
  total: number;
  hasMore: boolean;
  error: boolean;
}

const EMPTY_LIST: ListState = {
  key: "",
  rows: [],
  suggested: [],
  page: 1,
  total: 0,
  hasMore: false,
  error: false,
};

interface SearchState {
  key: string;
  rows: ForumRow[];
  error: boolean;
}

function plural(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

function initials(name: string): string {
  const words = name
    .replace(/\b(inc|corp|corporation|ltd|limited|resources|co)\b\.?/gi, "")
    .split(/\s+/)
    .filter(Boolean);
  return (
    (words[0]?.[0] ?? name[0] ?? "?") + (words[1]?.[0] ?? "")
  ).toUpperCase();
}

/** The company's logo, or its initials where it has none or it fails. */
function Logo({ row }: { row: ForumRow }) {
  const [broken, setBroken] = useState(false);
  const box =
    "flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-slate-700/60 bg-slate-800";
  if (!row.logo_url || broken) {
    return (
      <span
        aria-hidden="true"
        className={`${box} text-xs font-semibold text-slate-300`}
      >
        {initials(row.name)}
      </span>
    );
  }
  return (
    <span className={`${box} bg-white`}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={row.logo_url}
        alt=""
        width={40}
        height={40}
        loading="lazy"
        onError={() => setBroken(true)}
        className="h-full w-full object-contain p-1"
      />
    </span>
  );
}

function JoinButton({
  row,
  busy,
  onToggle,
}: {
  row: ForumRow;
  busy: boolean;
  onToggle: () => void;
}) {
  /* A joined forum's button reads "Leave" under the pointer or keyboard
     focus; not straight after the Join that made it "Joined", while the
     pointer or the focus is still on it (it read "Leave" the moment it was
     pressed). Re-armed when the pointer leaves or the focus moves. */
  const [justJoined, setJustJoined] = useState(false);
  const label = row.joined
    ? `Leave the ${row.name} forum`
    : `Join the ${row.name} forum`;
  const swap = row.joined && !justJoined;
  return (
    <button
      type="button"
      onClick={() => {
        if (busy) return;
        setJustJoined(!row.joined);
        onToggle();
      }}
      onMouseLeave={() => setJustJoined(false)}
      onBlur={() => setJustJoined(false)}
      /* aria-disabled, not disabled, while the request runs: a disabled
         button drops the focus, and the blur re-armed "Leave" at once. */
      aria-disabled={busy || undefined}
      aria-label={label}
      title={label}
      className={`group inline-flex min-h-11 min-w-22 shrink-0 cursor-pointer items-center justify-center gap-1 rounded-full border px-4 text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-300 aria-disabled:cursor-wait aria-disabled:opacity-60 ${
        !row.joined
          ? "border-gold-400 bg-gold-500 text-slate-950 hover:bg-gold-400 active:bg-gold-600"
          : swap
            ? "border-gold-500/60 bg-gold-500/15 text-gold-300 hover:border-slate-500 hover:bg-slate-800 hover:text-slate-200"
            : "border-gold-500/60 bg-gold-500/15 text-gold-300"
      }`}
    >
      {row.joined ? (
        <>
          <span
            className={
              swap ? "group-hover:hidden group-focus-visible:hidden" : ""
            }
          >
            <span aria-hidden="true">✓ </span>Joined
          </span>
          {swap && (
            <span className="hidden group-hover:inline group-focus-visible:inline">
              Leave
            </span>
          )}
        </>
      ) : (
        "Join"
      )}
    </button>
  );
}

function ForumItem({
  row,
  kind,
  windowWords,
  now,
  busy,
  onToggle,
}: {
  row: ForumRow;
  kind: ListName;
  windowWords: string;
  now: number;
  busy: boolean;
  onToggle: () => void;
}) {
  const last = row.last_active
    ? `Last message ${ago(row.last_active, now)}`
    : "No messages yet";
  let activity: string;
  if (kind === "suggested") {
    activity = `${plural(row.releases ?? 0, "press release", "press releases")} in ${windowWords}`;
  } else if (kind === "search") {
    activity =
      row.posts + row.comments > 0
        ? `${plural(row.posts + row.comments, "message", "messages")} in 7 days`
        : "";
  } else {
    activity = `${plural(row.posts, "post", "posts")} · ${plural(row.comments, "comment", "comments")} · ${plural(row.participants, "person", "people")} in ${windowWords}`;
  }
  return (
    <li className="flex items-center gap-3 rounded-xl border border-slate-700/60 bg-white/5 p-3 sm:p-4">
      <Logo row={row} />
      <div className="min-w-0 flex-1">
        {/* A 44px target below md, the mobile suite's goal for a text link;
            the 24px floor from md. */}
        <Link
          href={row.forum_path}
          className="flex min-h-11 min-w-0 items-center gap-1 text-sm font-semibold text-slate-100 transition-colors hover:text-gold-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-300 sm:text-base md:min-h-6"
        >
          <span className="truncate">{row.name}</span>
          <span aria-hidden="true" className="shrink-0 text-slate-500">
            &rarr;
          </span>
        </Link>
        <p className="text-xs text-slate-400">
          {[row.ticker, row.exchange.toUpperCase()].filter(Boolean).join(" · ")}
        </p>
        {activity && (
          <p className="mt-0.5 text-xs text-slate-300">{activity}</p>
        )}
        <p className="text-xs text-slate-500">
          {plural(row.members, "member", "members")} · {last}
        </p>
      </div>
      <JoinButton row={row} busy={busy} onToggle={onToggle} />
    </li>
  );
}

function SkeletonList() {
  return (
    <ul aria-hidden="true" className="space-y-2">
      {Array.from({ length: SKELETON_ROWS }, (_, i) => (
        <li
          key={i}
          className="flex items-center gap-3 rounded-xl border border-slate-700/40 bg-white/5 p-3 sm:p-4"
        >
          <span className="h-10 w-10 shrink-0 rounded-lg bg-slate-700/60 motion-safe:animate-pulse" />
          <span className="flex-1 space-y-2">
            <span className="block h-3.5 w-1/2 rounded bg-slate-700/60 motion-safe:animate-pulse" />
            <span className="block h-3 w-3/4 rounded bg-slate-700/40 motion-safe:animate-pulse" />
          </span>
          <span className="h-11 w-22 shrink-0 rounded-full bg-slate-700/40 motion-safe:animate-pulse" />
        </li>
      ))}
    </ul>
  );
}

const PILL =
  "inline-flex min-h-11 cursor-pointer items-center justify-center rounded-full border px-4 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-300";

export default function ForumsClient() {
  const { accessToken, isLoading: authLoading } = useAuth();
  const { openLogin, openRegister } = useAuthModal();
  const signedIn = Boolean(accessToken);

  const [tab, setTab] = useState<Tab>("active");
  const [win, setWin] = useState<ForumWindow>("7d");
  const [sort, setSort] = useState<ForumSort>("active");
  const [reload, setReload] = useState(0);
  const [list, setList] = useState<ListState>(EMPTY_LIST);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(false);

  const [query, setQuery] = useState("");
  const [searchRetry, setSearchRetry] = useState(0);
  const [search, setSearch] = useState<SearchState>({
    key: "",
    rows: [],
    error: false,
  });

  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set());
  const [announcement, setAnnouncement] = useState("");
  // For "Last message 2 d ago": read when data arrives, never in render.
  const [now, setNow] = useState(() => Date.now());
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({
    active: null,
    mine: null,
  });

  const mineSignedOut = tab === "mine" && !signedIn;
  const listKey = `${tab}|${win}|${sort}|${signedIn ? 1 : 0}|${reload}`;
  const listReady = list.key === listKey;
  const listLoading = !mineSignedOut && !listReady;

  useEffect(() => {
    if (authLoading || (tab === "mine" && !signedIn)) return;
    const ctrl = new AbortController();
    const params = { window: win, sort, page: 1, mine: tab === "mine" };
    // A retry asks the server again; anything else may use a page fetched
    // in the last minute.
    const hit = reload === 0 ? cachedForums(params, signedIn) : null;
    (hit ? Promise.resolve(hit) : fetchForums(params, signedIn, ctrl.signal))
      .then((d) => {
        if (ctrl.signal.aborted) return;
        setNow(Date.now());
        setList({
          key: listKey,
          rows: d.results,
          suggested: d.suggestions,
          page: d.page,
          total: d.total,
          hasMore: d.has_more,
          error: false,
        });
      })
      .catch((err) => {
        if (isAbort(err) || ctrl.signal.aborted) return;
        setList({ ...EMPTY_LIST, key: listKey, error: true });
      });
    return () => ctrl.abort();
  }, [authLoading, listKey, reload, signedIn, sort, tab, win]);

  const loadMore = async () => {
    if (loadingMore || !listReady) return;
    setLoadingMore(true);
    setMoreError(false);
    const key = listKey;
    try {
      const d = await fetchForums(
        { window: win, sort, page: list.page + 1, mine: tab === "mine" },
        signedIn,
      );
      setNow(Date.now());
      setList((l) =>
        l.key !== key
          ? l
          : {
              ...l,
              rows: [
                ...l.rows,
                ...d.results.filter(
                  (r) => !l.rows.some((x) => x.company_id === r.company_id),
                ),
              ],
              page: d.page,
              total: d.total,
              hasMore: d.has_more,
            },
      );
    } catch {
      setMoreError(true);
    } finally {
      setLoadingMore(false);
    }
  };

  const cleaned = cleanForumQuery(query);
  const searchKey = `${cleaned}|${signedIn ? 1 : 0}|${searchRetry}`;
  const searching = cleaned !== "" && search.key !== searchKey;

  useEffect(() => {
    if (!cleaned) return;
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => {
      searchForums(cleaned, ctrl.signal)
        .then((r) => {
          if (ctrl.signal.aborted) return;
          setNow(Date.now());
          setSearch({ key: searchKey, rows: r.results, error: false });
          trackForums("search", { results: r.results.length });
        })
        .catch((err) => {
          if (isAbort(err) || ctrl.signal.aborted) return;
          setSearch({ key: searchKey, rows: [], error: true });
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      ctrl.abort();
    };
  }, [cleaned, searchKey]);

  /** One forum's membership in every list on the page. */
  const applyMembership = useCallback(
    (companyId: number, joined: boolean, members?: number) => {
      setList((l) => ({
        ...l,
        rows: withMembership(l.rows, companyId, joined, members),
        suggested: withMembership(l.suggested, companyId, joined, members),
      }));
      setSearch((s) => ({
        ...s,
        rows: withMembership(s.rows, companyId, joined, members),
      }));
    },
    [],
  );

  // A join the sign-up replay carried out (components/PendingActions.tsx).
  // It runs beside this page's first list request: patching the rows is not
  // enough, since that request may have read the memberships before the
  // join was saved, or answer after the patch (code review, 2026-12-01).
  // The list is asked for again; the patch covers the moment in between.
  useEffect(() => {
    const onJoined = (e: Event) => {
      const d = (e as CustomEvent<ForumJoinedDetail>).detail;
      applyMembership(d.companyId, true, d.members);
      setReload((n) => n + 1);
    };
    window.addEventListener(FORUM_JOINED_EVENT, onJoined);
    return () => window.removeEventListener(FORUM_JOINED_EVENT, onJoined);
  }, [applyMembership]);

  const toggleJoin = async (row: ForumRow, kind: ListName) => {
    if (!signedIn) {
      // Kept through sign-up and joined after the reload.
      savePendingAction({
        kind: "forum_join",
        companyId: row.company_id,
        companyName: row.name,
      });
      trackForums("signin_prompt", { company_id: row.company_id, list: kind });
      openRegister();
      return;
    }
    if (busy.has(row.company_id)) return;
    const want = !row.joined;
    const before: MembershipSnapshot = {
      joined: row.joined,
      members: row.members,
    };
    setBusy((b) => new Set(b).add(row.company_id));
    applyMembership(row.company_id, want);
    try {
      const res = await setForumMembership(row.company_id, want);
      applyMembership(row.company_id, res.joined, res.members);
      setAnnouncement(
        `${res.joined ? "Joined" : "Left"} the ${row.name} forum.`,
      );
      trackForums(want ? "join" : "leave", {
        company_id: row.company_id,
        list: kind,
      });
    } catch {
      applyMembership(row.company_id, before.joined, before.members);
      setAnnouncement(
        `Could not ${want ? "join" : "leave"} the ${row.name} forum. Try again.`,
      );
    } finally {
      clearForumCache();
      setBusy((b) => {
        const next = new Set(b);
        next.delete(row.company_id);
        return next;
      });
    }
  };

  const onTabKey = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    e.preventDefault();
    const next: Tab = tab === "active" ? "mine" : "active";
    setTab(next);
    tabRefs.current[next]?.focus();
  };

  const windowWords = WINDOW_WORDS[win];

  const item = (row: ForumRow, kind: ListName) => (
    <ForumItem
      key={`${kind}-${row.company_id}`}
      row={row}
      kind={kind}
      windowWords={windowWords}
      now={now}
      busy={busy.has(row.company_id)}
      onToggle={() => toggleJoin(row, kind)}
    />
  );

  let searchStatus = "";
  if (cleaned) {
    if (searching) searchStatus = "Searching…";
    else if (search.error) searchStatus = "The search did not answer.";
    else if (search.rows.length === 0)
      searchStatus = `No company matches “${cleaned}”.`;
    else
      searchStatus = `${plural(search.rows.length, "forum", "forums")} found.`;
  }

  // Under a search that found nothing: forums worth a look instead, from
  // the Most active tab only. On My forums the list is the reader's own,
  // which is no suggestion (code review, 2026-12-01).
  const fallbackRows =
    tab !== "active" ? [] : list.rows.length > 0 ? list.rows : list.suggested;
  const fallbackKind: ListName = list.rows.length > 0 ? "active" : "suggested";
  const fallback = fallbackRows.slice(0, NO_RESULT_SUGGESTIONS);

  return (
    <section className="relative px-4 pt-6 pb-14 sm:px-6 sm:pt-10 lg:px-8">
      <div className="mx-auto max-w-3xl">
        <h1 className="font-display text-2xl font-semibold italic tracking-tight text-gold-400 sm:text-3xl">
          Community Forums
        </h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-slate-300 sm:text-base">
          Every company on the platform has its own forum, on the Community
          Forum tab of its profile. Here are the busiest, and any company&apos;s
          is a search away. Join a forum to keep it on your list; any member can
          post in any forum.
        </p>

        {/* Visually hidden: join and leave outcomes for screen readers. */}
        <p role="status" aria-live="polite" className="sr-only">
          {announcement}
        </p>

        <form
          role="search"
          aria-label="Company forums"
          onSubmit={(e) => e.preventDefault()}
          className="mt-6"
        >
          <label
            htmlFor="forum-search"
            className="block text-sm font-medium text-slate-200"
          >
            Find a company&apos;s forum
          </label>
          <input
            id="forum-search"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            maxLength={FORUM_QUERY_MAX}
            placeholder="Company name or ticker"
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="search"
            aria-describedby="forum-search-status"
            className="mt-2 min-h-11 w-full rounded-full border border-slate-600 bg-slate-800/60 px-5 py-2 text-base text-white placeholder-slate-400 focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60"
          />
          <p
            id="forum-search-status"
            role="status"
            aria-live="polite"
            className={`text-sm text-slate-400 ${searchStatus ? "mt-2" : ""}`}
          >
            {searchStatus}
          </p>
        </form>

        {cleaned ? (
          <div className="mt-4">
            {search.error && !searching ? (
              <button
                type="button"
                onClick={() => setSearchRetry((n) => n + 1)}
                className={`${PILL} border-slate-600 text-slate-200 hover:border-slate-400`}
              >
                Try the search again
              </button>
            ) : search.rows.length > 0 ? (
              <ul
                aria-label="Search results"
                aria-busy={searching}
                className={`space-y-2 transition-opacity ${searching ? "opacity-60" : ""}`}
              >
                {search.rows.map((r) => item(r, "search"))}
              </ul>
            ) : searching ? (
              <SkeletonList />
            ) : (
              <div className="rounded-xl border border-slate-700/60 bg-white/5 p-4 text-sm text-slate-300">
                <p>
                  Try the ticker (NFG, AUMB) or part of the name. Only companies
                  listed on the platform have a forum.
                </p>
                {fallback.length > 0 && (
                  <>
                    <p className="mt-4 mb-2 font-medium text-slate-200">
                      Forums worth a look
                    </p>
                    <ul className="space-y-2">
                      {fallback.map((r) => item(r, fallbackKind))}
                    </ul>
                  </>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="mt-6">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div
                role="tablist"
                aria-label="Forums"
                className="inline-flex rounded-full border border-slate-700/60 bg-slate-900/60 p-1"
              >
                {TABS.map((t) => (
                  <button
                    key={t.id}
                    ref={(el) => {
                      tabRefs.current[t.id] = el;
                    }}
                    type="button"
                    role="tab"
                    id={`forums-tab-${t.id}`}
                    aria-selected={tab === t.id}
                    aria-controls="forums-panel"
                    tabIndex={tab === t.id ? 0 : -1}
                    onClick={() => setTab(t.id)}
                    onKeyDown={onTabKey}
                    className={`min-h-11 cursor-pointer rounded-full px-4 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-300 ${
                      tab === t.id
                        ? "bg-gold-500/20 text-gold-300"
                        : "text-slate-300 hover:text-slate-100"
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div
                  role="group"
                  aria-label="Activity over the last"
                  className="inline-flex rounded-full border border-slate-700/60 bg-slate-900/60 p-1"
                >
                  {FORUM_WINDOWS.map((w) => (
                    <button
                      key={w.value}
                      type="button"
                      aria-pressed={win === w.value}
                      aria-label={`Activity over the last ${w.label}`}
                      onClick={() => setWin(w.value)}
                      className={`min-h-11 min-w-11 cursor-pointer rounded-full px-3 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-300 ${
                        win === w.value
                          ? "bg-gold-500/20 text-gold-300"
                          : "text-slate-300 hover:text-slate-100"
                      }`}
                    >
                      {w.value}
                    </button>
                  ))}
                </div>
                <label className="sr-only" htmlFor="forums-sort">
                  Sort forums by
                </label>
                {/* 16px text: iOS zooms the page on focus for anything smaller. */}
                <select
                  id="forums-sort"
                  value={sort}
                  onChange={(e) => setSort(e.target.value as ForumSort)}
                  className="min-h-11 cursor-pointer rounded-full border border-slate-700/60 bg-slate-900/60 px-4 text-base text-slate-200 scheme-dark focus:border-gold-500 focus:outline-none focus:ring-2 focus:ring-gold-500/60"
                >
                  {FORUM_SORTS.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div
              role="tabpanel"
              id="forums-panel"
              aria-labelledby={`forums-tab-${tab}`}
              aria-busy={listLoading}
              className="mt-4"
            >
              {mineSignedOut ? (
                <div className="rounded-xl border border-slate-700/60 bg-white/5 p-4 text-sm text-slate-300">
                  <p>Sign in to see the forums you have joined.</p>
                  <button
                    type="button"
                    onClick={openLogin}
                    className={`${PILL} mt-3 border-gold-500/60 text-gold-300 hover:bg-gold-500/10`}
                  >
                    Sign in
                  </button>
                </div>
              ) : listLoading ? (
                <>
                  <p className="sr-only" role="status">
                    Loading forums…
                  </p>
                  <SkeletonList />
                </>
              ) : list.error ? (
                <div
                  role="alert"
                  className="rounded-xl border border-red-500/40 bg-red-500/10 p-4 text-sm text-slate-200"
                >
                  <p>The forums could not be loaded.</p>
                  <button
                    type="button"
                    onClick={() => setReload((n) => n + 1)}
                    className={`${PILL} mt-3 border-slate-500 text-slate-100 hover:border-slate-300`}
                  >
                    Retry
                  </button>
                </div>
              ) : (
                <>
                  {list.rows.length === 0 ? (
                    <p className="rounded-xl border border-slate-700/60 bg-white/5 p-4 text-sm text-slate-300">
                      {tab === "mine"
                        ? "You have not joined a forum yet. Search for a company above, or join one from the Most active tab."
                        : `No forum has had a message in the last ${windowWords}.`}
                    </p>
                  ) : (
                    <ul
                      aria-label={
                        tab === "mine"
                          ? "Your forums"
                          : `Most active forums, last ${windowWords}`
                      }
                      className="space-y-2"
                    >
                      {list.rows.map((r) =>
                        item(r, tab === "mine" ? "mine" : "active"),
                      )}
                    </ul>
                  )}

                  {list.hasMore && (
                    <div className="mt-4 flex flex-col items-center gap-2">
                      <button
                        type="button"
                        onClick={loadMore}
                        disabled={loadingMore}
                        aria-busy={loadingMore}
                        className={`${PILL} border-slate-600 text-slate-200 hover:border-slate-400 disabled:cursor-wait disabled:opacity-60`}
                      >
                        {loadingMore ? "Loading…" : "Load more forums"}
                      </button>
                      {moreError && (
                        <p role="alert" className="text-sm text-red-300">
                          More forums could not be loaded. Press the button to
                          try again.
                        </p>
                      )}
                    </div>
                  )}

                  {tab === "active" && list.suggested.length > 0 && (
                    <section
                      aria-labelledby="forums-suggested-heading"
                      className="mt-8"
                    >
                      <h2
                        id="forums-suggested-heading"
                        className="font-display text-lg font-semibold text-gold-400"
                      >
                        Start the conversation
                      </h2>
                      <p className="mt-1 mb-3 text-sm text-slate-400">
                        The companies with the most press releases in the last{" "}
                        {windowWords}. Their forums are open to every member.
                      </p>
                      <ul aria-label="Forums to start" className="space-y-2">
                        {list.suggested.map((r) => item(r, "suggested"))}
                      </ul>
                    </section>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
