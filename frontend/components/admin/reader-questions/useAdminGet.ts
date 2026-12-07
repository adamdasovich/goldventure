"use client";

import { useCallback, useEffect, useState } from "react";
import { getJson } from "@/lib/readerQuestionsApi";

/* What a request answered, kept under the address it answered for and the
   reload it belonged to. Nothing is read from it for any other address, so
   a reply that lands after the filters have moved on cannot be shown. */
interface Entry<T> {
  path: string;
  stamp: string;
  data: T | null;
  error: string | null;
}

export interface AdminGet<T> {
  /** The answer for the current address; null until it has one. */
  data: T | null;
  /** Why the current request failed; null while it is still on its way. */
  error: string | null;
  loading: boolean;
  reload: () => void;
  /** Put a write's own answer in place of the data (same address). */
  replace: (data: T) => void;
  /** Change the data on screen after a write (same address). */
  update: (change: (prev: T) => T) => void;
}

/**
 * One GET of /admin/socrates-questions, keyed by its address (path and
 * query). A new address aborts the request in flight and shows nothing of
 * the old one; a reload of the same address keeps what is on screen until
 * the new answer arrives. `tick` is the page's own Reload button.
 *
 * State is set only in the request's handlers, never in the effect body.
 */
export function useAdminGet<T>(path: string | null, tick = 0): AdminGet<T> {
  const [own, setOwn] = useState(0);
  const [entry, setEntry] = useState<Entry<T> | null>(null);
  const stamp = `${tick}.${own}`;

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    getJson<T>(path, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setEntry({ path, stamp, data, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setEntry((prev) => ({
          path,
          stamp,
          // A failed reload leaves the last good answer on screen.
          data: prev && prev.path === path ? prev.data : null,
          error: err instanceof Error ? err.message : "The request failed",
        }));
      });
    return () => controller.abort();
  }, [path, stamp]);

  const reload = useCallback(() => setOwn((n) => n + 1), []);

  const replace = useCallback(
    (data: T) => {
      if (path === null) return;
      setEntry((prev) => ({
        path,
        stamp: prev && prev.path === path ? prev.stamp : "",
        data,
        error: null,
      }));
    },
    [path],
  );

  const update = useCallback(
    (change: (prev: T) => T) => {
      setEntry((prev) =>
        prev && prev.path === path && prev.data !== null
          ? { ...prev, data: change(prev.data) }
          : prev,
      );
    },
    [path],
  );

  const mine = entry && entry.path === path ? entry : null;
  const settled = mine !== null && mine.stamp === stamp;
  return {
    data: mine ? mine.data : null,
    error: settled && mine ? mine.error : null,
    loading: path !== null && !settled,
    reload,
    replace,
    update,
  };
}
