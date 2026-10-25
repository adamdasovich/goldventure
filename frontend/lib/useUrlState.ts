"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

/**
 * Keep a tool's controls in the query string.
 *
 * Every investor tool held its entire configuration in component state, so a
 * comparison someone spent five minutes assembling could not be bookmarked,
 * shared or reloaded. This mirrors a small record of control values into the
 * URL and reads it back on mount.
 *
 * Values equal to their default are omitted, so an untouched tool keeps a clean
 * URL rather than accumulating `?window=90&metal=XAU&sort=grade` for settings
 * nobody changed.
 *
 * History is replaced rather than pushed: typing in a search box should not
 * bury the previous page under a dozen back-button entries.
 */
export function useUrlState<T extends Record<string, string>>(
  defaults: T,
): [T, (patch: Partial<T>) => void] {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Defaults are captured once. A caller that rebuilds the object inline each
  // render would otherwise reset state on every render.
  const [initialDefaults] = useState(defaults);

  const readFromUrl = useCallback((): T => {
    const next = { ...initialDefaults };
    for (const key of Object.keys(initialDefaults) as (keyof T)[]) {
      const fromUrl = searchParams.get(String(key));
      if (fromUrl !== null) {
        next[key] = fromUrl as T[keyof T];
      }
    }
    return next;
  }, [initialDefaults, searchParams]);

  const [state, setState] = useState<T>(readFromUrl);

  // Adopt browser navigation (back/forward, or a pasted link). The query
  // string is re-read in the render that sees it change, rather than in an
  // effect one render later.
  const [syncedParams, setSyncedParams] = useState(searchParams);
  if (searchParams !== syncedParams) {
    setSyncedParams(searchParams);
    setState(readFromUrl());
  }

  // The URL is written from an effect on the new value, not inside the state
  // updater: updaters must be pure (React may call them twice), and a
  // navigation from inside one is a side effect in render.
  const pendingWriteRef = useRef(false);

  const update = useCallback((patch: Partial<T>) => {
    pendingWriteRef.current = true;
    setState((prev) => ({ ...prev, ...patch }));
  }, []);

  useEffect(() => {
    if (!pendingWriteRef.current) return;
    pendingWriteRef.current = false;

    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(state)) {
      if (value !== "" && value !== initialDefaults[key]) {
        params.set(key, value as string);
      }
    }
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [state, initialDefaults, pathname, router]);

  return [state, update];
}
