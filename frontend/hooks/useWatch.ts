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
let loaded = false;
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
  loaded = false;
  inflight = watchlistAPI
    .get(token)
    .then((res) => {
      if (loadedFor !== token) return;
      watched = new Set((res.companies || []).map((c) => c.id));
      loaded = true;
      emit();
    })
    .catch(() => {
      /* non-critical: stars stay empty */
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

function forget() {
  watched = new Set();
  loadedFor = null;
  loaded = false;
  emit();
}

/** Mark a company watched or not in the shared copy (after a toggle made
 *  elsewhere, e.g. the pending-action runner or the dashboard). */
export function setWatchedLocally(companyId: number, isWatched: boolean) {
  const next = new Set(watched);
  if (isWatched) next.add(companyId);
  else next.delete(companyId);
  watched = next;
  emit();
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
  /* null until the watchlist has loaded, so a star can show "unknown"
     rather than flash from empty to filled. Signed out it is false. */
  const state: boolean | null = !accessToken
    ? false
    : loaded && loadedFor === accessToken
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
    setWatchedLocally(companyId, !before);
    try {
      const res = await watchlistAPI.toggle(companyId, accessToken);
      setWatchedLocally(companyId, res.watched);
      trackWatch(res.watched ? "add" : "remove", {
        surface,
        company_id: companyId,
      });
      if (res.watched) announceWatchAdded({ companyId, companyName });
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
