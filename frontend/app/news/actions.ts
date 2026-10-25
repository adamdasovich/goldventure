"use server";

import { revalidatePath } from "next/cache";

// One revalidation a minute per server process. The action is
// unauthenticated (the page is public), so without this every click from
// anyone rebuilt /news and refetched the 7-day feed.
const MIN_INTERVAL_MS = 60_000;
let lastRevalidatedAt = 0;

/**
 * Drops the cached render of /news (and the 7-day feed fetch behind it) so
 * the next request rebuilds from the API. The page is ISR with a 30-minute
 * window; without this, a client-side refresh would just re-serve the cached
 * HTML and look like it did nothing.
 *
 * Returns true when the cache was dropped, false when a refresh ran within
 * the last minute and this one was skipped -- the page is at most a minute
 * old then, and the button says so.
 */
export async function refreshNews(): Promise<boolean> {
  const now = Date.now();
  if (now - lastRevalidatedAt < MIN_INTERVAL_MS) return false;
  lastRevalidatedAt = now;
  revalidatePath("/news");
  return true;
}
