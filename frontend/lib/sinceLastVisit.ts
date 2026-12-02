import { apiFetch } from "@/lib/api";

/* The count of watchlist items (releases, financings, insider filings)
   recorded since the member last opened the dashboard briefing
   (dashboard/since-last-visit/). Read by the header's Dashboard pill and,
   since 2026-12-02, the homepage's member line: one request per page load
   for both. Failure (signed out, endpoint missing, network) reads as zero:
   both are hints, and a header that throws is worse than one without it. */
let pending: Promise<number> | null = null;

export function loadSinceLastVisit(): Promise<number> {
  pending ??= apiFetch<{ count: number; since: string | null }>(
    "/dashboard/since-last-visit/",
  )
    .then((d) => (typeof d?.count === "number" && d.count > 0 ? d.count : 0))
    .catch(() => 0);
  return pending;
}

/** On the dashboard the items are on screen: the count is zero for the rest
 *  of the page load. */
export function markSinceLastVisitSeen(): void {
  pending = Promise.resolve(0);
}
