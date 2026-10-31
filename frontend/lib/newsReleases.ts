/**
 * Helpers for the `/companies/<id>/news-releases/` payload.
 *
 * That endpoint returns two buckets, `financial` and `non_financial`, but the
 * names are misleading: `non_financial` is actually *every* release for the
 * company and `financial` is the `is_material` subset of it. Anything that
 * concatenates the two buckets therefore lists each financing release twice,
 * so every consumer runs the result through `dedupeReleases`.
 */

type ReleaseLike = {
  id?: number | string;
  url?: string;
  title?: string;
  release_date?: string;
};

/**
 * Drop duplicate releases, keeping first-seen order. Matches on `id` when the
 * record has one, otherwise falls back to url, then title+date — the same
 * release can arrive from different buckets without a stable id only if the
 * serializer changes, but the fallback keeps that from resurfacing dupes.
 */
/**
 * The `?fields=` list the company profile asks `/news-releases/` for. One
 * constant for the layout's JSON-LD and the page's list, so both fetches
 * ask for the same URL and Next's fetch cache serves the second from the
 * first (and `full_text`, the 3 MB that broke caching, stays out).
 */
export const PROFILE_NEWS_RELEASE_FIELDS =
  "id,title,release_date,release_type,url,summary,updated_at";

export function dedupeReleases<T extends ReleaseLike>(releases: T[]): T[] {
  const seen = new Set<string>();
  const out: T[] = [];

  for (const release of releases) {
    if (!release) continue;
    const key =
      release.id != null
        ? `id:${release.id}`
        : release.url
          ? `url:${release.url}`
          : `t:${release.title ?? ""}|${release.release_date ?? ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(release);
  }

  return out;
}

/**
 * True for an absolute http(s) URL -- the only kind rendered as an href.
 * Release URLs are scraped text; a "javascript:" or "data:" value must
 * render as plain text, never as a link.
 */
export function isHttpUrl(url: string | null | undefined): url is string {
  return !!url && /^https?:\/\//i.test(url);
}

/**
 * A release link that works from our domain. Some scraped rows store the
 * path the company's site used (a Sego "/wp-content/uploads/..." PDF, found
 * 2026-09-29), which rendered as a link to a 404 on our own domain. Resolve
 * it against the company website, or give no link at all.
 */
export function releaseHref(
  url: string | null | undefined,
  website: string | null | undefined,
): string | null {
  if (!url) return null;
  if (isHttpUrl(url)) return url;
  if (!website) return null;
  try {
    const resolved = new URL(url, website);
    // A scheme-relative "//host/x" or an absolute non-http value ("mailto:",
    // "javascript:") resolves fine; only http(s) becomes a link.
    if (resolved.protocol !== "http:" && resolved.protocol !== "https:")
      return null;
    return resolved.toString();
  } catch {
    return null;
  }
}
