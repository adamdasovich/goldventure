import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { newsPageIndexable } from "@/lib/companyNewsIndexing";
import { profileIndexable } from "@/lib/companyProfileIndexing";
import {
  PROFILE_B_SEGMENT,
  armCookie,
  chooseArm,
  cookieName,
  readCookie,
} from "@/lib/experiments";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Tight matcher: the company page, its news archive and its project pages,
// not the other sub-routes (/companies/123/financing keeps working via the
// numeric id the page handler strips itself); and a published answer's
// page, whose outdated addresses redirect (answerProxy, 2026-12-11).
export const config = {
  matcher: [
    "/companies/:id",
    "/companies/:id/news",
    "/companies/:id/projects/:projectId",
    "/companies/:id/events/:eventId",
    "/ask-socrates/q/:slug",
    // The profile's A/B arm B (lib/experiments.ts): reached only by the
    // rewrite below, never by its own address. A literal: Next reads the
    // matcher statically. It is PROFILE_B_SEGMENT.
    "/companies/:id/ab-b",
  ],
};

const COMPANY_PATH = /^\/companies\/([^/]+)(\/news)?\/?$/;
const PROJECT_PATH = /^\/companies\/([^/]+)\/projects\/([^/]+)\/?$/;
const EVENT_PATH = /^\/companies\/(\d+)(?:-[^/]*)?\/events\/[^/]+\/?$/;
const NUMERIC_ONLY = /^\d+$/;
const ID_WITH_SLUG = /^(\d+)-(.+)$/;
// The page handler (lib/companyUrl.ts parseCompanyIdParam) reads the leading
// digits of the segment and ignores the rest, so `123abc`, `123_x` and `123.`
// all rendered company 123 with a 200 and a canonical link. Same anchor here:
// a segment that starts with digits but is neither the bare id nor
// `{id}-{slug}` is sent to the canonical URL instead.
const LEADING_DIGITS = /^(\d+)/;

// A company address with a trailing slash reaches here without it: nginx
// drops the slash internally and sets this header to "1"
// (nginx/juniorminingintelligence.conf). Next's own trailing-slash 308 runs
// before this file, so an outdated segment with a slash took two redirects
// (that one, then ours). Every branch below that would let the page answer
// sends such a request to the address without the slash instead (pass(),
// serve()); a redirect to the canonical URL or a 404 stands as it is.
const TRAILING_SLASH_HEADER = "x-trailing-slash";

function slashDropped(request: NextRequest): boolean {
  return request.headers.get(TRAILING_SLASH_HEADER) === "1";
}

/**
 * Let the route answer, or, for an address nginx took a trailing slash off,
 * 308 to the same address without it: the redirect Next's trailing-slash
 * rule would have made, so the slash form is never served with a 200.
 */
function pass(request: NextRequest) {
  if (!slashDropped(request)) return NextResponse.next();
  const url = new URL(request.nextUrl.pathname, request.nextUrl.origin);
  url.search = request.nextUrl.search;
  url.hash = request.nextUrl.hash;
  return NextResponse.redirect(url, 308);
}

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
// A company under the news-archive bar or the profile bar is looked up again
// this soon, so the noindex header below goes within minutes of its fifth
// release, or of its description and first project.
const THIN_TTL_MS = 5 * 60 * 1000;
const MISSING_TTL_MS = 10 * 60 * 1000;
const MISSING_CACHE_MAX = 5000;
type CompanyFacts = {
  slug: string | null;
  newsCount: number | null;
  thinProfile: boolean;
};
const slugCache = new Map<string, CompanyFacts & { at: number }>();
const missingCache = new Map<string, number>();

type Lookup =
  | ({ status: "found" } & CompanyFacts)
  | { status: "missing" }
  | { status: "unavailable" };

function isThin(newsCount: number | null): boolean {
  return newsCount !== null && !newsPageIndexable(newsCount);
}

async function lookupCanonicalSlug(id: string): Promise<Lookup> {
  const hit = slugCache.get(id);
  if (
    hit &&
    Date.now() - hit.at <
      (hit.thinProfile || isThin(hit.newsCount) ? THIN_TTL_MS : SLUG_TTL_MS)
  ) {
    return {
      status: "found",
      slug: hit.slug,
      newsCount: hit.newsCount,
      thinProfile: hit.thinProfile,
    };
  }
  const missedAt = missingCache.get(id);
  if (missedAt && Date.now() - missedAt < MISSING_TTL_MS) {
    return { status: "missing" };
  }

  try {
    // no-store: slugCache above is the cache, and its thin entries must be
    // able to see a count that changed five minutes ago.
    const res = await fetch(`${API_BASE_URL}/companies/${id}/`, {
      cache: "no-store",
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
    const newsCount =
      typeof company.news_count === "number" ? company.news_count : null;
    const thinProfile = !profileIndexable(company);
    slugCache.set(id, { slug, newsCount, thinProfile, at: Date.now() });
    missingCache.delete(id);
    return { status: "found", slug, newsCount, thinProfile };
  } catch {
    return { status: "unavailable" };
  }
}

/**
 * project id -> owning company id, cached like the slugs above. The project
 * route renders on demand too (generateStaticParams is empty), so it has the
 * same soft-404 problem over an even larger space: every company segment
 * times every project id. A project the API does not have, or one filed
 * under another company, gets a real 404 here.
 */
const projectCache = new Map<string, { companyId: string; at: number }>();
const projectMissing = new Map<string, number>();

type ProjectLookup =
  | { status: "found"; companyId: string }
  | { status: "missing" }
  | { status: "unavailable" };

async function lookupProjectCompany(projectId: string): Promise<ProjectLookup> {
  const hit = projectCache.get(projectId);
  if (hit && Date.now() - hit.at < SLUG_TTL_MS) {
    return { status: "found", companyId: hit.companyId };
  }
  const missedAt = projectMissing.get(projectId);
  if (missedAt && Date.now() - missedAt < MISSING_TTL_MS) {
    return { status: "missing" };
  }

  try {
    // The owner only (backend project_owner), not the whole project record
    // the route is about to fetch anyway. 404 for unknown or inactive.
    const res = await fetch(`${API_BASE_URL}/project-owner/${projectId}/`, {
      next: { revalidate: 3600 },
    });
    if (res.status === 404) {
      // Bounded the same way as missingCache.
      if (projectMissing.size >= MISSING_CACHE_MAX) projectMissing.clear();
      projectMissing.set(projectId, Date.now());
      return { status: "missing" };
    }
    if (!res.ok) return { status: "unavailable" };
    const { company_id: owner } = (await res.json()) as {
      company_id?: number | null;
    };
    if (owner === undefined || owner === null) return { status: "unavailable" };
    const companyId = String(owner);
    projectCache.set(projectId, { companyId, at: Date.now() });
    projectMissing.delete(projectId);
    return { status: "found", companyId };
  } catch {
    return { status: "unavailable" };
  }
}

/** A miss remembered for a while, in a map that cannot grow without bound
 *  (a crawler walking guessed words would otherwise fill it). */
function rememberMiss(map: Map<string, number>, key: string, ttl: number) {
  if (map.size >= MISSING_CACHE_MAX) {
    const now = Date.now();
    for (const [k, at] of map) if (now - at >= ttl) map.delete(k);
    if (map.size >= MISSING_CACHE_MAX) map.clear();
  }
  map.set(key, Date.now());
}

/**
 * A ticker or a slug in the company segment (2026-12-11): /companies/atx,
 * /companies/ATX and /companies/atex-resources are what people and AI
 * assistants guess (an outside SEO audit did, for ATEX), and the [id] route
 * reads only a leading id, so they were 404s. The API names the one visible
 * company a slug or a ticker belongs to (companies/resolve/; a ticker two
 * companies hold names neither) and the proxy redirects to its canonical
 * address. The route's own static siblings are never looked up, and a word
 * the API does not know is left to the page, which 404s it as before.
 */
const STATIC_SEGMENTS = new Set(["new", "commodity"]);
const COMPANY_REF = /^[A-Za-z0-9][A-Za-z0-9.-]{0,99}$/;
const refCache = new Map<
  string,
  { id: string; slug: string | null; at: number }
>();
const refMissing = new Map<string, number>();

type RefLookup =
  | { status: "found"; id: string; slug: string | null }
  | { status: "missing" }
  | { status: "unavailable" };

async function lookupCompanyRef(ref: string): Promise<RefLookup> {
  // Tickers match in any case and slugs are lower case: one key for both.
  const key = ref.toLowerCase();
  const hit = refCache.get(key);
  if (hit && Date.now() - hit.at < SLUG_TTL_MS) {
    return { status: "found", id: hit.id, slug: hit.slug };
  }
  const missedAt = refMissing.get(key);
  if (missedAt && Date.now() - missedAt < MISSING_TTL_MS) {
    return { status: "missing" };
  }
  try {
    const res = await fetch(
      `${API_BASE_URL}/companies/resolve/${encodeURIComponent(ref)}/`,
      { cache: "no-store" },
    );
    if (res.status === 404) {
      rememberMiss(refMissing, key, MISSING_TTL_MS);
      return { status: "missing" };
    }
    if (!res.ok) return { status: "unavailable" };
    const body = (await res.json()) as { id?: number; slug?: string | null };
    if (typeof body.id !== "number") return { status: "unavailable" };
    const id = String(body.id);
    const slug = typeof body.slug === "string" && body.slug ? body.slug : null;
    refCache.set(key, { id, slug, at: Date.now() });
    refMissing.delete(key);
    return { status: "found", id, slug };
  } catch {
    return { status: "unavailable" };
  }
}

/**
 * A published answer's outdated address (2026-12-11): every public slug is
 * "<words>-<id>", and the API gives the current slug for the slug itself or
 * any address ending in its id (socrates/public-slug/). A different slug
 * redirects there, so a slug can change without breaking a link; the
 * current one, an unknown one and a failed lookup are left to the page,
 * which 404s an answer that is not public. Cached a minute, the page's own
 * window for an answer taken down.
 */
const ANSWER_PATH = /^\/ask-socrates\/q\/([^/]+)\/?$/;
const ANSWER_REF = /^[A-Za-z0-9-]{1,240}$/;
const ANSWER_TTL_MS = 60 * 1000;
const answerCache = new Map<string, { slug: string; at: number }>();
const answerMissing = new Map<string, number>();

type AnswerLookup =
  | { status: "found"; slug: string }
  | { status: "missing" }
  | { status: "unavailable" };

async function lookupAnswerSlug(ref: string): Promise<AnswerLookup> {
  const hit = answerCache.get(ref);
  if (hit && Date.now() - hit.at < ANSWER_TTL_MS) {
    return { status: "found", slug: hit.slug };
  }
  const missedAt = answerMissing.get(ref);
  if (missedAt && Date.now() - missedAt < ANSWER_TTL_MS) {
    return { status: "missing" };
  }
  try {
    const res = await fetch(
      `${API_BASE_URL}/socrates/public-slug/${encodeURIComponent(ref)}/`,
      { cache: "no-store" },
    );
    if (res.status === 404) {
      rememberMiss(answerMissing, ref, ANSWER_TTL_MS);
      return { status: "missing" };
    }
    if (!res.ok) return { status: "unavailable" };
    const body = (await res.json()) as { slug?: string };
    if (typeof body.slug !== "string" || !body.slug)
      return { status: "unavailable" };
    answerCache.set(ref, { slug: body.slug, at: Date.now() });
    answerMissing.delete(ref);
    return { status: "found", slug: body.slug };
  } catch {
    return { status: "unavailable" };
  }
}

async function answerProxy(request: NextRequest, segment: string) {
  if (!ANSWER_REF.test(segment)) return pass(request);
  const result = await lookupAnswerSlug(segment);
  if (result.status !== "found" || result.slug === segment)
    return pass(request);
  const url = new URL(`/ask-socrates/q/${result.slug}`, request.nextUrl.origin);
  url.search = request.nextUrl.search;
  url.hash = request.nextUrl.hash;
  return NextResponse.redirect(url, 308);
}

async function projectProxy(
  request: NextRequest,
  segment: string,
  projectSegment: string,
) {
  const lead = LEADING_DIGITS.exec(segment);
  // Not a number at all: the page handler 404s it, as for the profile.
  if (!lead) return pass(request);
  const id = lead[1];
  // The project segment is the bare id; anything else names no project.
  if (!NUMERIC_ONLY.test(projectSegment)) return notFound(request);

  const [company, project] = await Promise.all([
    lookupCanonicalSlug(id),
    lookupProjectCompany(projectSegment),
  ]);
  if (company.status === "missing" || project.status === "missing")
    return notFound(request);
  if (project.status === "found" && project.companyId !== id)
    return notFound(request);
  // A failed lookup passes through and lets the route decide.
  if (company.status !== "found" || !company.slug) return pass(request);
  if (segment !== `${id}-${company.slug}`)
    return canonicalRedirect(
      request,
      id,
      company.slug,
      `/projects/${projectSegment}`,
    );
  return pass(request);
}

function canonicalRedirect(
  request: NextRequest,
  id: string,
  slug: string | null,
  suffix: string,
) {
  // Same shape lib/companyUrl.ts companyHref builds: the bare id when the
  // company has no slug on record.
  const canonical = new URL(
    `/companies/${slug ? `${id}-${slug}` : id}${suffix}`,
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

/**
 * Serve the route; on a news archive under the bar, or a thin profile (no
 * description or no projects), with a noindex header.
 *
 * The rule used to be a robots meta tag in the page, which ISR caches: an
 * archive rendered with four releases kept saying noindex after the fifth
 * arrived, until its first visitor, who was served that stale copy and was
 * often Googlebot, coming from the sitemap that already listed the page
 * (Vista Gold 2026-11-04, TomaGold 2026-11-17; Google then holds the noindex
 * for months). A header set here is decided per request from a count at
 * most THIN_TTL_MS old, on both pm2 instances, whatever the page cache
 * holds. A failed lookup never reaches here, so it leaves the page indexable.
 * The profile's rule moved here from the layout's metadata on 2026-11-19 for
 * the same reason.
 */
function serve(request: NextRequest, suffix: string, facts: CompanyFacts) {
  if (slashDropped(request)) return pass(request);
  // The profile's A/B test (lib/experiments.ts, prof1): arm B is the same
  // page with the catalyst strip, rendered by its own route so neither arm
  // flashes the other. The address, the canonical and the headers stay the
  // profile's; only the route that answers changes.
  const choice = suffix ? null : profileArm(request);
  let response;
  if (choice?.arm === "b") {
    const url = request.nextUrl.clone();
    url.pathname = `${url.pathname.replace(/\/$/, "")}/${PROFILE_B_SEGMENT}`;
    if (url.hostname === "localhost" || url.hostname === "127.0.0.1") {
      url.protocol = "http:";
    }
    // Marked, so the proxy lets the rewritten request through when it sees
    // it again under /ab-b, which `next start` does (AB_INTERNAL_HEADER).
    const headers = new Headers(request.headers);
    headers.set(AB_INTERNAL_HEADER, abInternalToken());
    response = NextResponse.rewrite(url, { request: { headers } });
  } else {
    response = NextResponse.next();
  }
  const noindex = suffix ? isThin(facts.newsCount) : facts.thinProfile;
  if (noindex) response.headers.set("X-Robots-Tag", "noindex, follow");
  if (choice?.assign) {
    response.headers.set(
      "Set-Cookie",
      armCookie("prof1", choice.arm, request.nextUrl.protocol === "https:"),
    );
  }
  return response;
}

/** The profile test's arm for this request (lib/experiments.ts chooseArm):
 *  the cookie's, else a new one while the test runs; null otherwise. Read
 *  from the Cookie header: never from the user agent. */
function profileArm(request: NextRequest) {
  const cookies = request.headers.get("cookie") || "";
  return chooseArm(
    "prof1",
    readCookie(cookies, cookieName("prof1")),
    readCookie(cookies, "_ga"),
    new Date(),
  );
}

const PROFILE_B_PATH = new RegExp(`^/companies/[^/]+/${PROFILE_B_SEGMENT}/?$`);

/**
 * The request header serve() puts on arm B's rewrite, and its value.
 * `next start` hands the proxy the rewritten /ab-b request a second time
 * (`next dev` does not), and without the mark the guard below answered it
 * with a 404: every arm-B profile on production, 2026-12-11, behind nginx
 * and asked of Next directly alike. The value comes from a server-side
 * secret, so a visitor cannot send the header to reach /ab-b by its own
 * address. Without the secret (a local build) it falls back to a fixed
 * value: guessable, which costs only arm B shown at an address nothing
 * links, where failing closed would give every arm-B visitor a 404.
 */
const AB_INTERNAL_HEADER = "x-jmi-ab-internal";
function abInternalToken(): string {
  return `prof1:${process.env.REVALIDATE_SECRET || "local"}`;
}

// Next 16 renamed the file convention from middleware.ts to proxy.ts (the
// build warned on every run); the function name follows. Same matcher, same
// behaviour.
export async function proxy(request: NextRequest) {
  // Arm B's route answers only through the rewrite in serve(); asked for
  // by its own address it is a 404, so it can never be a second URL for a
  // profile.
  if (PROFILE_B_PATH.test(request.nextUrl.pathname)) {
    return request.headers.get(AB_INTERNAL_HEADER) === abInternalToken()
      ? NextResponse.next()
      : notFound(request);
  }

  const answerMatch = ANSWER_PATH.exec(request.nextUrl.pathname);
  if (answerMatch) return answerProxy(request, answerMatch[1]);

  const projectMatch = PROJECT_PATH.exec(request.nextUrl.pathname);
  if (projectMatch)
    return projectProxy(request, projectMatch[1], projectMatch[2]);

  // An event page of a thin profile takes the profile's noindex. It has no
  // robots of its own and its canonical is the profile; it inherited the
  // layout's meta tag until that rule moved here on 2026-11-19, and then
  // had none. Served as it is otherwise: the page decides its own 404s.
  const eventMatch = EVENT_PATH.exec(request.nextUrl.pathname);
  if (eventMatch) {
    const result = await lookupCanonicalSlug(eventMatch[1]);
    const response = NextResponse.next();
    if (result.status === "found" && result.thinProfile)
      response.headers.set("X-Robots-Tag", "noindex, follow");
    return response;
  }

  const match = COMPANY_PATH.exec(request.nextUrl.pathname);
  if (!match) return pass(request);
  const [, segment, suffix = ""] = match;

  const withSlug = ID_WITH_SLUG.exec(segment);
  if (withSlug) {
    const [, id, slug] = withSlug;
    const result = await lookupCanonicalSlug(id);

    if (result.status === "missing") return notFound(request);
    // A lookup failure must not turn a good page into a redirect loop or a
    // 404 -- serve it and let the route decide.
    if (result.status !== "found") return pass(request);
    // Stale or wrong slug for a real company -- send it to the canonical URL.
    // (No slug on record: nothing better to point at, serve it.)
    if (result.slug && result.slug !== slug)
      return canonicalRedirect(request, id, result.slug, suffix);

    return serve(request, suffix, result);
  }

  if (NUMERIC_ONLY.test(segment)) {
    const result = await lookupCanonicalSlug(segment);
    if (result.status === "missing") return notFound(request);
    if (result.status !== "found" || !result.slug) return pass(request);
    return canonicalRedirect(request, segment, result.slug, suffix);
  }

  // Leading digits followed by anything other than `-slug` (`123abc`,
  // `123_x`, `123.`, `123-`): the page would render company 123 at that URL
  // with a 200. Redirect to the canonical URL; an unknown id is a real 404
  // and a failed lookup passes through, as for the other shapes.
  const junk = LEADING_DIGITS.exec(segment);
  if (junk) {
    const [, id] = junk;
    const result = await lookupCanonicalSlug(id);
    if (result.status === "missing") return notFound(request);
    if (result.status !== "found") return pass(request);
    return canonicalRedirect(request, id, result.slug, suffix);
  }

  // Not a number at all: a ticker or a slug goes to its company's canonical
  // URL (lookupCompanyRef); anything else is the page handler's to answer
  // (its static siblings) or 404.
  if (STATIC_SEGMENTS.has(segment) || !COMPANY_REF.test(segment))
    return pass(request);
  const ref = await lookupCompanyRef(segment);
  if (ref.status !== "found") return pass(request);
  return canonicalRedirect(request, ref.id, ref.slug, suffix);
}
