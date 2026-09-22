"use server";

import { revalidatePath } from "next/cache";

/**
 * Drops the cached render of /news (and the 7-day feed fetch behind it) so
 * the next request rebuilds from the API. The page is ISR with a 30-minute
 * window; without this, a client-side refresh would just re-serve the cached
 * HTML and look like it did nothing.
 */
export async function refreshNews() {
  revalidatePath("/news");
}
