// Run with `npm run test:unit`. proxy.ts is transpiled with the typescript
// package, as in boardChair.test.mjs, and imported from a data: URL.
//
// proxy.ts imports NextResponse from "next/server". A data: module cannot
// resolve a bare specifier, and the real module answers in Next's internal
// header protocol (x-middleware-rewrite and friends), so the import is
// pointed at a stub whose next / redirect / rewrite return plain records of
// the call. The test then asserts on the proxy's contract with Next (which
// call, with what URL and status), not on how Next encodes it. `fetch` is
// mocked per test; nothing leaves the process.
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const API = "http://api.test/api";
// Read once, when the module is evaluated.
process.env.API_BASE_URL = API;

// `next()` carries the response headers the proxy may set (X-Robots-Tag).
// They are a non-enumerable property, so a served page still deep-equals
// NEXT below and only the tests about the header look at it.
const STUB = `
export const NextResponse = {
  next: () => {
    const res = { kind: "next" };
    Object.defineProperty(res, "headers", { value: new Map() });
    return res;
  },
  redirect: (url, status) => ({ kind: "redirect", url: String(url), status }),
  rewrite: (url, init) => {
    const res = { kind: "rewrite", url: String(url) };
    Object.defineProperty(res, "headers", { value: new Map() });
    // The headers the rewritten request carries (init.request.headers).
    Object.defineProperty(res, "requestHeaders", {
      value: init?.request?.headers,
    });
    return res;
  },
};
`;
const dataUrl = (js) =>
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`;

const transpile = (path) =>
  ts.transpileModule(
    readFileSync(new URL(`../../${path}`, import.meta.url), "utf8"),
    {
      compilerOptions: {
        module: ts.ModuleKind.ESNext,
        target: ts.ScriptTarget.ES2022,
        // So a comment quoting `from "..."` cannot confuse the import check.
        removeComments: true,
      },
    },
  ).outputText;

const transpiled = transpile("proxy.ts");

// The A/B tests (lib/experiments.ts) start and end on set days, and the
// proxy asks the clock. So the module is loaded with its start dates moved:
// to 2999 for every test but the A/B ones (no test ever runs, whatever the
// day these are run), and to 2000 for those (the profile test is running).
const experimentsSource = transpile("lib/experiments.ts");
const START = /start: "\d{4}-\d{2}-\d{2}"/g;
assert.ok(
  experimentsSource.match(START)?.length >= 1,
  "lib/experiments.ts no longer has start dates this test can move",
);
const experiments = (start) =>
  dataUrl(experimentsSource.replace(START, `start: "${start}"`));

// What proxy.ts may import: next/server (the stub above), the two indexing
// bars and the experiments, which import nothing themselves.
const MODULES = {
  "next/server": dataUrl(STUB),
  "@/lib/companyNewsIndexing": dataUrl(transpile("lib/companyNewsIndexing.ts")),
  "@/lib/companyProfileIndexing": dataUrl(
    transpile("lib/companyProfileIndexing.ts"),
  ),
  "@/lib/experiments": experiments("2999-01-01"),
};

// Fail with a clear message, not a module-resolution error, if proxy.ts
// grows another import or stops importing these the way this expects.
const IMPORT = /\bfrom\s+(["'])([^"']+)\1/g;
const specifiers = [...transpiled.matchAll(IMPORT)].map((m) => m[2]);
assert.deepEqual(
  [...specifiers].sort(),
  Object.keys(MODULES).sort(),
  `proxy.ts imports changed (${specifiers.join(", ")}); update MODULES in this test`,
);
const jsWith = (modules) =>
  transpiled.replace(IMPORT, (_all, _quote, name) => `from "${modules[name]}"`);
const js = jsWith(MODULES);
const jsRunning = jsWith({
  ...MODULES,
  "@/lib/experiments": experiments("2000-01-01"),
});

/**
 * A fresh module per call. The slug, project and missing-id caches live in
 * module scope, so one shared instance would let an earlier test's lookup
 * answer a later test's request. A different trailing comment is a different
 * data: URL, which Node evaluates as a new module.
 */
let loads = 0;
async function loadProxy(source = js) {
  loads += 1;
  return import(dataUrl(`${source}\n// instance ${loads}\n`));
}

/**
 * Mock the API. `routes` maps a path under the API base (no slashes at the
 * ends) to a JSON body (200), a bare status number, or "throw" for a network
 * failure. An unlisted path fails the test: every lookup the proxy makes is
 * one the test meant it to make. It cannot fail from inside fetch, because
 * the proxy catches whatever fetch throws and reads it as "unavailable", so
 * strays are collected and the afterEach hook fails the test on them.
 */
let strays = [];
afterEach(() => {
  const found = strays;
  strays = [];
  assert.deepEqual(found, [], "API calls no route was given for");
});

function mockApi(routes) {
  const calls = [];
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    const key = url.startsWith(`${API}/`)
      ? url.slice(API.length + 1).replace(/\/$/, "")
      : null;
    if (key === null || !(key in routes)) {
      strays.push(url);
      throw new Error(`unexpected fetch: ${url}`);
    }
    const spec = routes[key];
    if (spec === "throw") throw new TypeError("fetch failed");
    if (typeof spec === "number") return new Response("{}", { status: spec });
    return new Response(JSON.stringify(spec), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  return calls;
}

/** The slice of NextRequest proxy.ts reads: nextUrl, cloneable, and headers. */
function request(url, headers = {}) {
  const nextUrl = new URL(url);
  nextUrl.clone = () => new URL(nextUrl.href);
  return { nextUrl, headers: new Headers(headers) };
}

const SITE = "https://juniorminingintelligence.com";
const run = async (path, routes, origin = SITE) => {
  const calls = mockApi(routes);
  const { proxy } = await loadProxy();
  return { res: await proxy(request(`${origin}${path}`)), calls };
};

const NEXT = { kind: "next" };
const redirect = (path) => ({
  kind: "redirect",
  url: `${SITE}${path}`,
  status: 308,
});
const NOT_FOUND = { kind: "rewrite", url: `${SITE}/company-not-found` };

const ACME = { "companies/123": { id: 123, slug: "acme-gold" } };

// ── {digits}{junk}: the page would render company 123 at that URL with 200 ──

test("{digits}{junk} redirects to the canonical URL", async () => {
  for (const seg of ["123abc", "123_x", "123.", "123-"]) {
    const { res, calls } = await run(`/companies/${seg}`, ACME);
    assert.deepEqual(res, redirect("/companies/123-acme-gold"), seg);
    assert.deepEqual(calls, [`${API}/companies/123/`], seg);
  }
});

test("{digits}{junk} keeps the /news suffix, the query and the hash", async () => {
  const { res } = await run("/companies/123abc/news?page=2#top", ACME);
  assert.deepEqual(res, redirect("/companies/123-acme-gold/news?page=2#top"));
});

test("{digits}{junk} for a company with no slug goes to the bare id", async () => {
  const { res } = await run("/companies/123abc", {
    "companies/123": { id: 123, slug: "" },
  });
  assert.deepEqual(res, redirect("/companies/123"));
});

test("{digits}{junk} for an unknown id is a 404, not a redirect", async () => {
  const { res } = await run("/companies/999abc", { "companies/999": 404 });
  assert.deepEqual(res, NOT_FOUND);
});

test("{digits}{junk} passes through when the lookup fails", async () => {
  for (const spec of [500, 503, "throw"]) {
    const { res } = await run("/companies/123abc", { "companies/123": spec });
    assert.deepEqual(res, NEXT, String(spec));
  }
});

// ── unknown id: a real 404 through the not-found rewrite ──────────────────

test("an unknown id is rewritten to the not-found page, every shape", async () => {
  for (const path of [
    "/companies/999",
    "/companies/999/",
    "/companies/999-some-slug",
    "/companies/999/news",
    "/companies/999-some-slug/news?x=1",
  ]) {
    const { res } = await run(path, { "companies/999": 404 });
    assert.deepEqual(res, NOT_FOUND, path);
  }
});

test("behind nginx the not-found rewrite targets the plain-HTTP port", async () => {
  // Next builds the request URL from the listen host and X-Forwarded-Proto;
  // an https://localhost destination is proxied externally and 500s.
  for (const host of ["localhost:3000", "127.0.0.1:3000"]) {
    const { res } = await run(
      "/companies/999",
      { "companies/999": 404 },
      `https://${host}`,
    );
    assert.deepEqual(
      res,
      { kind: "rewrite", url: `http://${host}/company-not-found` },
      host,
    );
  }
});

test("a missing id is cached: a second hit makes no second lookup", async () => {
  const calls = mockApi({ "companies/999": 404 });
  const { proxy } = await loadProxy();
  assert.deepEqual(await proxy(request(`${SITE}/companies/999`)), NOT_FOUND);
  assert.deepEqual(await proxy(request(`${SITE}/companies/999-x`)), NOT_FOUND);
  assert.equal(calls.length, 1);
});

// ── lookup unavailable: serve the page, never a redirect or a 404 ─────────

test("a failed lookup passes every shape through", async () => {
  for (const spec of [500, 502, 403, "throw"]) {
    for (const path of [
      "/companies/123",
      "/companies/123-acme-gold",
      "/companies/123-old-name/news",
    ]) {
      const { res } = await run(path, { "companies/123": spec });
      assert.deepEqual(res, NEXT, `${path} with ${spec}`);
    }
  }
});

test("a failed lookup is not cached: the next request asks again", async () => {
  const calls = mockApi({ "companies/123": 503 });
  const { proxy } = await loadProxy();
  assert.deepEqual(await proxy(request(`${SITE}/companies/123`)), NEXT);
  assert.deepEqual(await proxy(request(`${SITE}/companies/123`)), NEXT);
  assert.equal(calls.length, 2);
});

// ── the canonical shapes ──────────────────────────────────────────────────

test("the canonical URL is served as is", async () => {
  for (const path of [
    "/companies/123-acme-gold",
    "/companies/123-acme-gold/news",
  ]) {
    const { res } = await run(path, ACME);
    assert.deepEqual(res, NEXT, path);
  }
});

test("a stale slug and a bare id redirect to the canonical URL", async () => {
  for (const [path, to] of [
    ["/companies/123-old-name", "/companies/123-acme-gold"],
    ["/companies/123-old-name/news?q=1", "/companies/123-acme-gold/news?q=1"],
    ["/companies/123", "/companies/123-acme-gold"],
    ["/companies/123/news", "/companies/123-acme-gold/news"],
  ]) {
    const { res } = await run(path, ACME);
    assert.deepEqual(res, redirect(to), path);
  }
});

test("a company with no slug on record is served at any slug or the bare id", async () => {
  for (const path of ["/companies/123", "/companies/123-whatever"]) {
    const { res } = await run(path, { "companies/123": { id: 123 } });
    assert.deepEqual(res, NEXT, path);
  }
});

test("a found slug is cached: a second hit makes no second lookup", async () => {
  const calls = mockApi(ACME);
  const { proxy } = await loadProxy();
  await proxy(request(`${SITE}/companies/123`));
  assert.deepEqual(
    await proxy(request(`${SITE}/companies/123abc`)),
    redirect("/companies/123-acme-gold"),
  );
  assert.equal(calls.length, 1);
});

// ── noindex by header, decided per request ────────────────────────────────

const robots = (res) => res.headers.get("X-Robots-Tag");
const company = (fields) => ({
  "companies/123": { id: 123, slug: "acme-gold", ...fields },
});
const FULL = { description: "A gold explorer.", projects: [{ id: 1 }] };

test("a news archive under five releases is served with a noindex header", async () => {
  for (const [count, expected] of [
    [0, "noindex, follow"],
    [4, "noindex, follow"],
    [5, undefined],
    [60, undefined],
  ]) {
    const { res } = await run(
      "/companies/123-acme-gold/news",
      company({ ...FULL, news_count: count }),
    );
    assert.deepEqual(res, NEXT, String(count));
    assert.equal(robots(res), expected, `news_count ${count}`);
  }
});

test("an archive whose count the API did not give stays indexable", async () => {
  const { res } = await run("/companies/123-acme-gold/news", company(FULL));
  assert.equal(robots(res), undefined);
});

test("a profile with no description or no projects is served with a noindex header", async () => {
  for (const [fields, expected] of [
    [FULL, undefined],
    [{ description: "A gold explorer.", project_count: 2 }, undefined],
    [{ description: "", projects: [{ id: 1 }] }, "noindex, follow"],
    [{ description: null, projects: [{ id: 1 }] }, "noindex, follow"],
    [{ description: "A gold explorer.", projects: [] }, "noindex, follow"],
    [{ description: "A gold explorer." }, "noindex, follow"],
    // The array is what the detail endpoint sends; it wins over the scalar.
    [
      { description: "A gold explorer.", projects: [], project_count: 3 },
      "noindex, follow",
    ],
  ]) {
    const { res } = await run("/companies/123-acme-gold", company(fields));
    assert.deepEqual(res, NEXT, JSON.stringify(fields));
    assert.equal(robots(res), expected, JSON.stringify(fields));
  }
});

test("the two bars are separate: each page answers for itself", async () => {
  // A thin profile with a real archive, and a full profile with a thin one.
  const thinProfile = company({ description: "", news_count: 40 });
  const thinArchive = company({ ...FULL, news_count: 2 });
  for (const [path, routes, expected] of [
    ["/companies/123-acme-gold", thinProfile, "noindex, follow"],
    ["/companies/123-acme-gold/news", thinProfile, undefined],
    ["/companies/123-acme-gold", thinArchive, undefined],
    ["/companies/123-acme-gold/news", thinArchive, "noindex, follow"],
  ]) {
    const { res } = await run(path, routes);
    assert.equal(robots(res), expected, path);
  }
});

test("an event page takes its profile's noindex, and is otherwise left alone", async () => {
  for (const [path, routes, expected] of [
    [
      "/companies/123-acme-gold/events/9",
      company({ description: "" }),
      "noindex, follow",
    ],
    [
      "/companies/123/events/9",
      company({ description: "" }),
      "noindex, follow",
    ],
    ["/companies/123-stale-slug/events/9", company(FULL), undefined],
    ["/companies/123-acme-gold/events/9", { "companies/123": 404 }, undefined],
    ["/companies/123-acme-gold/events/9", { "companies/123": 503 }, undefined],
  ]) {
    const { res } = await run(path, routes);
    // Never a redirect or a 404 rewrite: the event route decides those.
    assert.deepEqual(res, NEXT, path);
    assert.equal(robots(res), expected, `${path} ${JSON.stringify(routes)}`);
  }
});

test("a failed lookup never adds the header", async () => {
  for (const path of [
    "/companies/123-acme-gold",
    "/companies/123-acme-gold/news",
  ]) {
    const { res } = await run(path, { "companies/123": 503 });
    assert.deepEqual(res, NEXT, path);
    assert.equal(robots(res), undefined, path);
  }
});

test("a page under either bar is looked up again after five minutes, a full one after an hour", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: 1_800_000_000_000 });
  const minutes = (n) => t.mock.timers.tick(n * 60 * 1000);

  for (const [label, first, path] of [
    ["thin profile", { description: "" }, "/companies/123-acme-gold"],
    [
      "thin archive",
      { ...FULL, news_count: 4 },
      "/companies/123-acme-gold/news",
    ],
  ]) {
    const routes = company(first);
    const calls = mockApi(routes);
    const { proxy } = await loadProxy();
    const hit = async () => robots(await proxy(request(`${SITE}${path}`)));

    assert.equal(await hit(), "noindex, follow", label);
    // The company is filled in; the cached answer holds for five minutes.
    routes["companies/123"] = {
      id: 123,
      slug: "acme-gold",
      ...FULL,
      news_count: 9,
    };
    minutes(4);
    assert.equal(await hit(), "noindex, follow", `${label}, cached`);
    assert.equal(calls.length, 1, label);
    minutes(2);
    assert.equal(await hit(), undefined, `${label}, after the second lookup`);
    assert.equal(calls.length, 2, label);
    // Now over both bars: held for the hour.
    minutes(55);
    assert.equal(await hit(), undefined, label);
    assert.equal(calls.length, 2, label);
    minutes(10);
    await hit();
    assert.equal(calls.length, 3, label);
  }
});

// ── a ticker or a slug instead of the id (2026-12-11) ─────────────────────
// /companies/atx, /companies/ATX and /companies/atex-resources were 404s;
// the API names the one visible company (companies/resolve/<ref>/).

const ACME_REF = { id: 123, slug: "acme-gold" };

test("a ticker in any case or a slug redirects to the canonical URL", async () => {
  for (const ref of ["acg", "ACG", "acme-gold"]) {
    const { res, calls } = await run(`/companies/${ref}`, {
      [`companies/resolve/${ref}`]: ACME_REF,
    });
    assert.deepEqual(res, redirect("/companies/123-acme-gold"), ref);
    assert.equal(calls.length, 1, ref);
  }
});

test("a ticker keeps the /news suffix, the query and the hash", async () => {
  const { res } = await run("/companies/ACG/news?page=2#top", {
    "companies/resolve/ACG": ACME_REF,
  });
  assert.deepEqual(res, redirect("/companies/123-acme-gold/news?page=2#top"));
});

test("a word the API does not know is left to the page, and remembered", async () => {
  const calls = mockApi({ "companies/resolve/null": 404 });
  const { proxy } = await loadProxy();
  assert.deepEqual(await proxy(request(`${SITE}/companies/null`)), NEXT);
  // One key for every case: a ticker matches in any case.
  assert.deepEqual(await proxy(request(`${SITE}/companies/NULL`)), NEXT);
  assert.equal(calls.length, 1);
});

test("a ref lookup that fails passes through and is asked again", async () => {
  for (const spec of [500, 403, "throw"]) {
    const calls = mockApi({ "companies/resolve/acg": spec });
    const { proxy } = await loadProxy();
    assert.deepEqual(await proxy(request(`${SITE}/companies/acg`)), NEXT);
    assert.deepEqual(await proxy(request(`${SITE}/companies/acg`)), NEXT);
    assert.equal(calls.length, 2, String(spec));
  }
});

test("the route's own siblings and malformed words are never looked up", async () => {
  for (const path of [
    "/companies/commodity",
    "/companies/new",
    "/companies/a_b",
    "/companies/-acg",
    "/companies/%20acg",
  ]) {
    const { res, calls } = await run(path, {});
    assert.deepEqual(res, NEXT, path);
    assert.deepEqual(calls, [], path);
  }
});

// ── a published answer's outdated address (2026-12-11) ───────────────────

const answerRedirect = (slug) => redirect(`/ask-socrates/q/${slug}`);

test("an outdated answer address redirects to the current slug", async () => {
  for (const ref of ["old-words-181", "181", "Current-Words-181"]) {
    const { res } = await run(`/ask-socrates/q/${ref}`, {
      [`socrates/public-slug/${ref}`]: { slug: "current-words-181" },
    });
    assert.deepEqual(res, answerRedirect("current-words-181"), ref);
  }
});

test("an answer at its current slug, unknown, or with a failed lookup is served", async () => {
  for (const spec of [{ slug: "current-words-181" }, 404, 500, "throw"]) {
    const { res } = await run("/ask-socrates/q/current-words-181", {
      "socrates/public-slug/current-words-181": spec,
    });
    assert.deepEqual(res, NEXT, JSON.stringify(spec));
  }
});

test("an answer lookup is cached for a minute", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: 1_800_000_000_000 });
  const calls = mockApi({
    "socrates/public-slug/old-181": { slug: "new-181" },
  });
  const { proxy } = await loadProxy();
  const hit = () => proxy(request(`${SITE}/ask-socrates/q/old-181`));
  assert.deepEqual(await hit(), answerRedirect("new-181"));
  t.mock.timers.tick(50 * 1000);
  assert.deepEqual(await hit(), answerRedirect("new-181"));
  assert.equal(calls.length, 1);
  t.mock.timers.tick(20 * 1000);
  await hit();
  assert.equal(calls.length, 2);
});

test("an answer segment with characters no slug has is not looked up", async () => {
  const { res, calls } = await run("/ask-socrates/q/a_b.c", {});
  assert.deepEqual(res, NEXT);
  assert.deepEqual(calls, []);
});

// ── project pages ─────────────────────────────────────────────────────────

const OWNED = { ...ACME, "project-owner/45": { company_id: 123 } };

test("a project page at the canonical company URL is served", async () => {
  const { res, calls } = await run(
    "/companies/123-acme-gold/projects/45",
    OWNED,
  );
  assert.deepEqual(res, NEXT);
  assert.deepEqual(calls.sort(), [
    `${API}/companies/123/`,
    `${API}/project-owner/45/`,
  ]);
});

test("a project page under a stale company segment redirects, project kept", async () => {
  for (const seg of ["123", "123-old-name", "123abc"]) {
    const { res } = await run(`/companies/${seg}/projects/45?tab=1`, OWNED);
    assert.deepEqual(
      res,
      redirect("/companies/123-acme-gold/projects/45?tab=1"),
      seg,
    );
  }
});

test("a project that is unknown, or filed under another company, is a 404", async () => {
  for (const owner of [404, { company_id: 77 }]) {
    const { res } = await run("/companies/123-acme-gold/projects/45", {
      ...ACME,
      "project-owner/45": owner,
    });
    assert.deepEqual(res, NOT_FOUND, JSON.stringify(owner));
  }
  const { res } = await run("/companies/999-x/projects/45", {
    "companies/999": 404,
    "project-owner/45": { company_id: 999 },
  });
  assert.deepEqual(res, NOT_FOUND, "unknown company");
});

test("a project segment that is not a bare id is a 404 with no lookup", async () => {
  for (const seg of ["45abc", "45-slug", "abc"]) {
    const { res, calls } = await run(
      `/companies/123-acme-gold/projects/${seg}`,
      {},
    );
    assert.deepEqual(res, NOT_FOUND, seg);
    assert.deepEqual(calls, [], seg);
  }
});

test("a project page passes through when either lookup fails", async () => {
  for (const routes of [
    { ...ACME, "project-owner/45": 500 },
    { ...ACME, "project-owner/45": { company_id: null } },
    { "companies/123": "throw", "project-owner/45": { company_id: 123 } },
  ]) {
    const { res } = await run("/companies/123-acme-gold/projects/45", routes);
    assert.deepEqual(res, NEXT, JSON.stringify(routes));
  }
});

test("a project page under a non-numeric company segment is left to the page", async () => {
  const { res, calls } = await run("/companies/acme/projects/45", {});
  assert.deepEqual(res, NEXT);
  assert.deepEqual(calls, []);
});

// ── a trailing slash nginx dropped (X-Trailing-Slash: 1) ──────────────────
// nginx takes the slash off a company address before Next sees it, so that
// Next's own trailing-slash 308 (which runs before proxy.ts) is not a first
// hop. Without the header every path above behaves as tested there.

const runSlashDropped = async (path, routes) => {
  const calls = mockApi(routes);
  const { proxy } = await loadProxy();
  const req = request(`${SITE}${path}`, { "x-trailing-slash": "1" });
  return { res: await proxy(req), calls };
};

test("a slash nginx dropped: an outdated segment reaches the canonical URL in one redirect", async () => {
  for (const [path, to, routes] of [
    ["/companies/123-old-name", "/companies/123-acme-gold", ACME],
    ["/companies/123", "/companies/123-acme-gold", ACME],
    ["/companies/123abc/news?q=1", "/companies/123-acme-gold/news?q=1", ACME],
    [
      "/companies/123-old-name/projects/45",
      "/companies/123-acme-gold/projects/45",
      OWNED,
    ],
  ]) {
    const { res } = await runSlashDropped(path, routes);
    assert.deepEqual(res, redirect(to), path);
  }
});

test("a slash nginx dropped: an address the page would answer redirects to itself without the slash", async () => {
  for (const [path, routes, label] of [
    ["/companies/123-acme-gold", ACME, "canonical"],
    ["/companies/123-acme-gold/news?q=1", ACME, "canonical archive"],
    ["/companies/123-acme-gold/projects/45", OWNED, "canonical project"],
    ["/companies/123-acme-gold", company({}), "thin profile"],
    ["/companies/123-whatever", { "companies/123": { id: 123 } }, "no slug"],
    ["/companies/123-acme-gold", { "companies/123": "throw" }, "lookup fails"],
    [
      "/companies/acme-gold",
      { "companies/resolve/acme-gold": 404 },
      "not a number, no company by that ticker or slug",
    ],
  ]) {
    const { res } = await runSlashDropped(path, routes);
    assert.deepEqual(res, redirect(path), label);
  }
});

test("a slash nginx dropped: an unknown id is still a 404", async () => {
  for (const path of ["/companies/999", "/companies/999-x/news"]) {
    const { res } = await runSlashDropped(path, { "companies/999": 404 });
    assert.deepEqual(res, NOT_FOUND, path);
  }
});

// ── The profile's A/B test (lib/experiments.ts, prof1) ─────────────────────

const runAb = async (path, headers, routes = ACME, origin = SITE) => {
  mockApi(routes);
  const { proxy } = await loadProxy(jsRunning);
  return proxy(request(`${origin}${path}`, headers));
};

test("A/B: arm B's cookie rewrites the profile to its B route, address kept", async () => {
  const res = await runAb("/companies/123-acme-gold", {
    cookie: "jmi_ab_prof1=b",
  });
  assert.deepEqual(res, {
    kind: "rewrite",
    url: `${SITE}/companies/123-acme-gold/ab-b`,
  });
  assert.equal(res.headers.get("Set-Cookie"), undefined, "no new cookie");
});

test("A/B: arm A's cookie serves the page as it is", async () => {
  const res = await runAb("/companies/123-acme-gold", {
    cookie: "other=1; jmi_ab_prof1=a",
  });
  assert.deepEqual(res, NEXT);
  assert.equal(res.headers.get("Set-Cookie"), undefined);
});

test("A/B: a new visitor is assigned and told by cookie; the _ga id decides", async () => {
  const seen = new Set();
  for (const ga of [
    "GA1.1.1.1",
    "GA1.1.2.2",
    "GA1.1.3.3",
    "GA1.1.4.4",
    "GA1.1.5.5",
    "GA1.1.6.6",
  ]) {
    const first = await runAb("/companies/123-acme-gold", {
      cookie: `_ga=${ga}`,
    });
    const again = await runAb("/companies/123-acme-gold", {
      cookie: `_ga=${ga}`,
    });
    assert.equal(first.kind, again.kind, "the same _ga, the same arm");
    const arm = first.kind === "rewrite" ? "b" : "a";
    seen.add(arm);
    const cookie = first.headers.get("Set-Cookie");
    assert.match(
      cookie,
      new RegExp(
        `^jmi_ab_prof1=${arm}; Path=/; Max-Age=7776000; SameSite=Lax; Secure$`,
      ),
    );
  }
  assert.deepEqual([...seen].sort(), ["a", "b"], "six ids fall in both arms");
});

test("A/B: behind nginx arm B's rewrite targets the plain-HTTP port", async () => {
  const res = await runAb(
    "/companies/123-acme-gold",
    { cookie: "jmi_ab_prof1=b" },
    ACME,
    "https://localhost:3000",
  );
  assert.equal(res.url, "http://localhost:3000/companies/123-acme-gold/ab-b");
});

test("A/B: the news archive, a redirect and a 404 are never assigned", async () => {
  const news = await runAb("/companies/123-acme-gold/news", {});
  assert.deepEqual(news, NEXT);
  assert.equal(news.headers.get("Set-Cookie"), undefined);
  const stale = await runAb("/companies/123-old-name", {
    cookie: "jmi_ab_prof1=b",
  });
  assert.deepEqual(stale, redirect("/companies/123-acme-gold"));
  const gone = await runAb(
    "/companies/999-nothing",
    { cookie: "jmi_ab_prof1=b" },
    {
      "companies/999": 404,
    },
  );
  assert.deepEqual(gone, NOT_FOUND);
});

test("A/B: arm B keeps a thin profile's noindex header", async () => {
  const res = await runAb(
    "/companies/123-acme-gold",
    { cookie: "jmi_ab_prof1=b" },
    {
      "companies/123": {
        id: 123,
        slug: "acme-gold",
        description: "",
        project_count: 0,
      },
    },
  );
  assert.equal(res.kind, "rewrite");
  assert.equal(res.headers.get("X-Robots-Tag"), "noindex, follow");
});

test("A/B: arm B's rewrite is marked, and the marked request passes the guard", async () => {
  process.env.REVALIDATE_SECRET = "s3cret";
  try {
    const res = await runAb("/companies/123-acme-gold", {
      cookie: "jmi_ab_prof1=b",
    });
    assert.equal(res.kind, "rewrite");
    const mark = res.requestHeaders.get("x-jmi-ab-internal");
    assert.equal(mark, "prof1:s3cret");
    assert.equal(
      res.requestHeaders.get("cookie"),
      "jmi_ab_prof1=b",
      "the visitor's own headers go with it",
    );
    // Next hands the rewritten request to the proxy again (production,
    // 2026-12-11): with the mark it is served, with no lookup.
    const again = await runAb(
      "/companies/123-acme-gold/ab-b",
      { cookie: "jmi_ab_prof1=b", "x-jmi-ab-internal": mark },
      {},
    );
    assert.deepEqual(again, NEXT);
    // A guessed or stale mark is not enough.
    for (const forged of ["prof1:local", "prof1:", "1"]) {
      const res2 = await runAb(
        "/companies/123-acme-gold/ab-b",
        { "x-jmi-ab-internal": forged },
        {},
      );
      assert.deepEqual(res2, NOT_FOUND, forged);
    }
  } finally {
    delete process.env.REVALIDATE_SECRET;
  }
});

test("A/B: the B route's own address is a 404, with no lookup", async () => {
  for (const path of [
    "/companies/123-acme-gold/ab-b",
    "/companies/123/ab-b/",
  ]) {
    const res = await runAb(path, { cookie: "jmi_ab_prof1=b" }, {});
    assert.deepEqual(res, NOT_FOUND, path);
  }
});

test("A/B: before a test starts nobody is assigned; a cookie set by hand is honoured", async () => {
  mockApi(ACME);
  const { proxy } = await loadProxy();
  const fresh = await proxy(
    request(`${SITE}/companies/123-acme-gold`, { cookie: "_ga=GA1.1.1.1" }),
  );
  assert.deepEqual(fresh, NEXT);
  assert.equal(fresh.headers.get("Set-Cookie"), undefined);
  mockApi(ACME);
  const preview = await proxy(
    request(`${SITE}/companies/123-acme-gold`, { cookie: "jmi_ab_prof1=b" }),
  );
  assert.equal(preview.kind, "rewrite");
});
