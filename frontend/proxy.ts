import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Tight matcher: the company page and its news archive only, not the other
// sub-routes (/companies/123/financing keeps working via the numeric id the
// page handler strips itself).
export const config = {
  matcher: ["/companies/:id", "/companies/:id/news"],
};

const COMPANY_PATH = /^\/companies\/([^/]+)(\/news)?\/?$/;
const NUMERIC_ONLY = /^\d+$/;
const ID_WITH_SLUG = /^(\d+)-(.+)$/;

/**
 * id -> canonical slug, cached in module scope.
 *
 * Two jobs. A stale slug for a real company (eighteen were renamed on
 * 2026-08-25 with the old URLs indexed) is redirected to the canonical URL.
 * And an id the API does not know gets a real 404 here, before the route:
 * the company routes render ids outside generateStaticParams on demand
 * (`dynamicParams = true`, so a company onboarded after the last build has
 * a page at once), and with dynamic params Next answers an unknown id with
 * an ISR shell and HTTP 200, which Google logged as a soft 404 over an
 * unbounded URL space. The lookup is what makes that safe.
 *
 * The cache keeps it off the API on the hot path -- without it every company
 * page view would add a lookup, and fetch-level caching is not dependable in
 * middleware. A missing id is cached for a short while too, so a crawler
 * walking garbage ids costs one API call per id per window, not per hit.
 */
const SLUG_TTL_MS = 60 * 60 * 1000;
const MISSING_TTL_MS = 10 * 60 * 1000;
const MISSING_CACHE_MAX = 5000;
const slugCache = new Map<string, { slug: string | null; at: number }>();
const missingCache = new Map<string, number>();

type Lookup =
  | { status: "found"; slug: string | null }
  | { status: "missing" }
  | { status: "unavailable" };

async function lookupCanonicalSlug(id: string): Promise<Lookup> {
  const hit = slugCache.get(id);
  if (hit && Date.now() - hit.at < SLUG_TTL_MS) {
    return { status: "found", slug: hit.slug };
  }
  const missedAt = missingCache.get(id);
  if (missedAt && Date.now() - missedAt < MISSING_TTL_MS) {
    return { status: "missing" };
  }

  try {
    const res = await fetch(`${API_BASE_URL}/companies/${id}/`, {
      next: { revalidate: 3600 },
    });
    if (res.status === 404) {
      // Bounded: the ids that miss are an unbounded space (a crawler
      // walking /companies/1..9999999), unlike the real companies the
      // slug cache holds. Drop expired entries first, then everything.
      if (missingCache.size >= MISSING_CACHE_MAX) {
        const now = Date.now();
        for (const [key, at] of missingCache) {
          if (now - at >= MISSING_TTL_MS) missingCache.delete(key);
        }
        if (missingCache.size >= MISSING_CACHE_MAX) missingCache.clear();
      }
      missingCache.set(id, Date.now());
      return { status: "missing" };
    }
    if (!res.ok) return { status: "unavailable" };

    const company = await res.json();
    const slug =
      typeof company.slug === "string" && company.slug ? company.slug : null;
    slugCache.set(id, { slug, at: Date.now() });
    missingCache.delete(id);
    return { status: "found", slug };
  } catch {
    return { status: "unavailable" };
  }
}

function canonicalRedirect(
  request: NextRequest,
  id: string,
  slug: string,
  suffix: string,
) {
  const canonical = new URL(
    `/companies/${id}-${slug}${suffix}`,
    request.nextUrl.origin,
  );
  // Preserve query + hash.
  canonical.search = request.nextUrl.search;
  canonical.hash = request.nextUrl.hash;
  return NextResponse.redirect(canonical, 308);
}

/**
 * A real 404 for an id the API says does not exist: rewrite to
 * app/company-not-found/page.tsx, a static page that calls notFound(), so
 * the response is app/not-found.tsx with status 404. Letting the route run
 * instead would stream the ISR shell with 200. The target must sit outside
 * /companies/, or the [id] route would catch it.
 *
 * Behind nginx the URL Next builds for the request is https://localhost:3000
 * (the host it listens on, the scheme from X-Forwarded-Proto), while the
 * server's own idea of itself is http://localhost:3000. A rewrite is only
 * internal when the destination's origin matches the latter, scheme
 * included; anything else is proxied as an external URL, which on
 * 2026-10-24 meant a TLS handshake against the plain HTTP port and a 500
 * for every unknown id, through two deploys. So the destination is the
 * request URL with the path changed and, when it points at this machine,
 * the scheme Next actually serves.
 */
function notFound(request: NextRequest) {
  const url = request.nextUrl.clone();
  url.pathname = "/company-not-found";
  url.search = "";
  if (url.hostname === "localhost" || url.hostname === "127.0.0.1") {
    url.protocol = "http:";
  }
  return NextResponse.rewrite(url);
}

// Next 16 renamed the file convention from middleware.ts to proxy.ts (the
// build warned on every run); the function name follows. Same matcher, same
// behaviour.
export async function proxy(request: NextRequest) {
  const match = COMPANY_PATH.exec(request.nextUrl.pathname);
  if (!match) return NextResponse.next();
  const [, segment, suffix = ""] = match;

  const withSlug = ID_WITH_SLUG.exec(segment);
  if (withSlug) {
    const [, id, slug] = withSlug;
    const result = await lookupCanonicalSlug(id);

    if (result.status === "missing") return notFound(request);
    // A lookup failure must not turn a good page into a redirect loop or a
    // 404 -- serve it and let the route decide.
    if (result.status !== "found") return NextResponse.next();
    // No slug on record: nothing better to point at.
    if (!result.slug) return NextResponse.next();
    // Stale or wrong slug for a real company -- send it to the canonical URL.
    if (result.slug !== slug)
      return canonicalRedirect(request, id, result.slug, suffix);

    return NextResponse.next();
  }

  // Not a number at all — let the page handler 404 it.
  if (!NUMERIC_ONLY.test(segment)) return NextResponse.next();

  const result = await lookupCanonicalSlug(segment);
  if (result.status === "missing") return notFound(request);
  if (result.status !== "found" || !result.slug) return NextResponse.next();
  return canonicalRedirect(request, segment, result.slug, suffix);
}
