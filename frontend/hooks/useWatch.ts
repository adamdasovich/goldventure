"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { watchlistAPI } from "@/lib/api";
import { savePendingAction } from "@/lib/pendingAction";
import { trackWatch } from "@/lib/analytics";

/*
 * One copy of the watchlist for the whole tab. A list page renders a Watch
 * star on every row; each fetching the watchlist itself would be twenty
 * identical requests, and a star toggled on one row would not show on
 * another row (or the profile header) for the same company.
 */
let watched: Set<number> = new Set();
let loadedFor: string | null = null;
let inflight: Promise<void> | null = null;
/* True once a load has finished, failed included (a failure reads as "not
   watched", as before this store existed). Kept across a token refresh:
   the hourly refresh is the same reader, and resetting it made every star
   go back to "unknown" once an hour. */
let loaded = false;
/* Changes made here while a load is in flight. The response was read
   before them, so it would otherwise overwrite a Watch made a moment ago
   (the sign-up replay, a fast click); they are reapplied on top of it. */
const editsDuringLoad = new Map<number, boolean>();
const listeners = new Set<() => void>();

function emit() {
  for (const l of listeners) l();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Load the watchlist once per session token. */
function ensureLoaded(token: string): Promise<void> {
  if (loadedFor === token && (loaded || inflight)) {
    return inflight ?? Promise.resolve();
  }
  loadedFor = token;
  editsDuringLoad.clear();
  const load: Promise<void> = watchlistAPI
    .get(token)
    .then((res) => {
      if (loadedFor !== token) return;
      const next = new Set((res.companies || []).map((c) => c.id));
      for (const [id, on] of editsDuringLoad) {
        if (on) next.add(id);
        else next.delete(id);
      }
      watched = next;
    })
    .catch(() => {
      /* non-critical: stars read as not watched, and a click still works
         because it sends the state it wants (see useWatch.toggle) */
    })
    .finally(() => {
      // Only the newest load settles the store. A token refresh can start
      // a second load before the first returns; the first one clearing the
      // marker left edits made meanwhile unrecorded, and the second's
      // response then overwrote them.
      if (inflight !== load) return;
      inflight = null;
      if (loadedFor === token) {
        loaded = true;
        editsDuringLoad.clear();
        emit();
      }
    });
  inflight = load;
  return load;
}

function forget() {
  watched = new Set();
  loadedFor = null;
  loaded = false;
  editsDuringLoad.clear();
  emit();
}

/** Mark a company watched or not in the shared copy (after a toggle made
 *  elsewhere, e.g. the pending-action runner or the dashboard). */
export function setWatchedLocally(companyId: number, isWatched: boolean) {
  if (inflight) editsDuringLoad.set(companyId, isWatched);
  const next = new Set(watched);
  if (isWatched) next.add(companyId);
  else next.delete(companyId);
  watched = next;
  emit();
}

/** True once the first watchlist load has finished (a failure included).
 *  Read during render by a component that also calls useWatchedIds, which
 *  re-renders it when this changes. */
export function isWatchlistLoaded(): boolean {
  return loaded;
}

/** The watched company ids, kept current. */
export function useWatchedIds(): Set<number> {
  const { accessToken } = useAuth();
  useEffect(() => {
    if (accessToken) void ensureLoaded(accessToken);
    else if (loadedFor) forget();
  }, [accessToken]);
  return useSyncExternalStore(
    subscribe,
    () => watched,
    () => watched,
  );
}

/** Ask for the latest watchlist, e.g. after the pending runner added one. */
export async function refreshWatchlist(token: string) {
  loadedFor = null;
  await ensureLoaded(token);
}

/** Fired after a company is added, so the Saturday-email offer
 *  (components/WatchEmailPrompt.tsx) can appear wherever it happened. */
export const WATCH_ADDED_EVENT = "jmi:watch-added";

export interface WatchAddedDetail {
  companyId: number;
  companyName?: string;
}

export function announceWatchAdded(detail: WatchAddedDetail) {
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<WatchAddedDetail>(WATCH_ADDED_EVENT, { detail }),
  );
}

export interface WatchManyCompany {
  id: number;
  name?: string;
}

/**
 * Watch several companies with one tap (2026-12-02): "Watch all" on a
 * metal's suggestions in Start here, "Watch these N" under an answer that
 * lists several. Signed-in readers only; each company not yet watched is
 * added with the same explicit-state call the star makes, in order, and the
 * Saturday-email offer is announced once, for the first one added. Resolves
 * to how many were added.
 */
export function useWatchMany(surface: string) {
  const { accessToken } = useAuth();
  const ids = useWatchedIds();
  const [busy, setBusy] = useState(false);

  const watchAll = useCallback(
    async (companies: WatchManyCompany[]): Promise<number> => {
      if (!accessToken || busy) return 0;
      const todo = companies.filter((c) => !ids.has(c.id));
      if (!todo.length) return 0;
      setBusy(true);
      let added = 0;
      try {
        for (const c of todo) {
          setWatchedLocally(c.id, true);
          try {
            const res = await watchlistAPI.toggle(c.id, accessToken, true);
            setWatchedLocally(c.id, res.watched);
            if (res.watched) {
              trackWatch("add", { surface, company_id: c.id, bulk: 1 });
              if (added === 0) {
                announceWatchAdded({ companyId: c.id, companyName: c.name });
              }
              added += 1;
            }
          } catch {
            setWatchedLocally(c.id, false);
          }
        }
      } finally {
        setBusy(false);
      }
      return added;
    },
    [accessToken, busy, ids, surface],
  );

  return { watchAll, busy, signedIn: Boolean(accessToken), watchedIds: ids };
}

interface UseWatchOptions {
  /** Where the star sits, for the `watch_*` events. */
  surface: string;
  companyName?: string;
  /** A signed-out click. Defaults to the registration form; the action is
   *  saved first and carried out after the reload either way. */
  onRequireLogin?: () => void;
}

/**
 * Watch state and toggle for one company. A signed-out click is not lost:
 * the company is saved as the pending action and added to the watchlist
 * once the visitor has signed in (components/PendingActions.tsx).
 */
export function useWatch(companyId: number, options: UseWatchOptions) {
  const { accessToken } = useAuth();
  const { openRegister } = useAuthModal();
  const ids = useWatchedIds();
  const [busy, setBusy] = useState(false);
  const { surface, companyName, onRequireLogin } = options;

  const isWatched = ids.has(companyId);
  /* null until the first load has finished, so a star can show "unknown"
     rather than flash from empty to filled. Signed out it is false. */
  const state: boolean | null = !accessToken
    ? false
    : loaded
      ? isWatched
      : isWatched || null;

  const toggle = useCallback(async () => {
    if (!accessToken) {
      savePendingAction({ kind: "watch", companyId, companyName });
      trackWatch("signin_prompt", { surface, company_id: companyId });
      (onRequireLogin ?? openRegister)();
      return;
    }
    if (busy) return;
    setBusy(true);
    const before = ids.has(companyId);
    /* The state the reader sees is the one the click changes, and it is
       sent explicitly: a plain toggle sent before the list had loaded
       removed a company the reader already watched. */
    const want = !before;
    setWatchedLocally(companyId, want);
    try {
      const res = await watchlistAPI.toggle(companyId, accessToken, want);
      setWatchedLocally(companyId, res.watched);
      trackWatch(res.watched ? "add" : "remove", {
        surface,
        company_id: companyId,
      });
      if (res.watched && !before) {
        announceWatchAdded({ companyId, companyName });
      }
    } catch {
      setWatchedLocally(companyId, before);
    } finally {
      setBusy(false);
    }
  }, [
    accessToken,
    busy,
    companyId,
    companyName,
    ids,
    onRequireLogin,
    openRegister,
    surface,
  ]);

  return {
    watched: state,
    toggle,
    busy,
    signedIn: Boolean(accessToken),
  };
}
