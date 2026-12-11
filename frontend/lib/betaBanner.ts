import { useSyncExternalStore } from "react";

/**
 * Whether the site's open-beta banner (components/BetaBanner.tsx) is
 * showing. One beta message at a time (the owner, 2026-12-11): the banner
 * until it is dismissed, then the home hero's "Open Beta · 100% Free" pill
 * (app/HomeClient.tsx BetaNote). Both read this one value, so they change in
 * the same render: on a first visit the banner comes in as the pill goes,
 * and dismissing the banner brings the pill back.
 *
 * The server snapshot is false: the server HTML has no banner (its
 * dismissal lives in localStorage) and carries the pill, as before.
 */
let showing = false;
const listeners = new Set<() => void>();

export function setBetaBannerShowing(value: boolean): void {
  if (value === showing) return;
  showing = value;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useBetaBannerShowing(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => showing,
    () => false,
  );
}
