"use client";

import { useSyncExternalStore } from "react";

const subscribe = () => () => {};

/**
 * False in the server's HTML and on the render that hydrates it, true from
 * the next render on (and at once on a client-side navigation).
 *
 * For text computed from the clock or the reader's time zone ("3h ago"):
 * render a value that reads the same on the server and in the browser until
 * this is true. An ISR page's HTML is minutes old when it arrives, so "2h
 * ago" written then can read "3h ago" in the browser, and React fails the
 * hydration (minified error #418) and re-renders the page in the browser.
 * The mobile suite caught it on the home page's news list on 2026-12-01.
 *
 * useSyncExternalStore, not a mounted flag set in an effect: no state is
 * set inside an effect (react-hooks/set-state-in-effect).
 */
export function useHydrated(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => true,
    () => false,
  );
}
