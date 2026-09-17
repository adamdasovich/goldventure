/**
 * Server-side API fetch for pages that are prerendered or ISR-cached.
 *
 * The rule these pages need: a 404 from the API means the thing does not
 * exist, and nothing else does. A dropped connection, a 5xx or a 429 must
 * never be rendered as "not found" or "empty", because Next caches that
 * result (as a 404 page, or as a thin page) until the next revalidation or
 * the next build. Search Console reported exactly that on 2026-09-16: three
 * financing roundups built as 404s, profiles cached as empty, archives
 * cached as noindexed.
 *
 * So: retry with backoff, return null only on 404, throw on anything else.
 * At request time the throw makes ISR keep the last good render; during a
 * build it fails the build, and deploy.sh keeps the previous one.
 */

const DELAYS_MS = [0, 2000, 6000];

export class ApiUnavailable extends Error {}

/** Response or null (404). Throws after three failed attempts. */
export async function fetchOr404(
  url: string,
  init: RequestInit & { next?: { revalidate?: number } },
): Promise<Response | null> {
  let last = "";
  for (let attempt = 0; attempt < DELAYS_MS.length; attempt++) {
    if (DELAYS_MS[attempt])
      await new Promise((r) => setTimeout(r, DELAYS_MS[attempt]));
    try {
      const res = await fetch(url, init);
      if (res.status === 404) return null;
      if (res.ok) return res;
      last = `HTTP ${res.status}`;
      // 4xx other than 404 will not change on retry.
      if (res.status >= 400 && res.status < 500 && res.status !== 429) break;
    } catch (err) {
      last = err instanceof Error ? err.message : String(err);
    }
  }
  throw new ApiUnavailable(
    `${url}: ${last || "no response"} after ${DELAYS_MS.length} attempts`,
  );
}

/** Parsed JSON or null (404). Throws when the API is unavailable. */
export async function fetchJsonOr404<T>(
  url: string,
  init: RequestInit & { next?: { revalidate?: number } },
): Promise<T | null> {
  const res = await fetchOr404(url, init);
  return res ? ((await res.json()) as T) : null;
}
