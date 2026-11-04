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

const STUB = `
export const NextResponse = {
  next: () => ({ kind: "next" }),
  redirect: (url, status) => ({ kind: "redirect", url: String(url), status }),
  rewrite: (url) => ({ kind: "rewrite", url: String(url) }),
};
`;
const dataUrl = (js) =>
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`;

const source = readFileSync(new URL("../../proxy.ts", import.meta.url), "utf8");
const transpiled = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
    // So a comment quoting `from "..."` cannot confuse the import check.
    removeComments: true,
  },
}).outputText;

// Fail with a clear message, not a module-resolution error, if proxy.ts
// grows another import or stops importing next/server the way this expects.
const specifiers = [...transpiled.matchAll(/\bfrom\s+["']([^"']+)["']/g)].map(
  (m) => m[1],
);
assert.deepEqual(
  specifiers,
  ["next/server"],
  `proxy.ts imports changed (${specifiers.join(", ")}); update the stub in this test`,
);
const js = transpiled.replace(/(["'])next\/server\1/, `"${dataUrl(STUB)}"`);

/**
 * A fresh module per call. The slug, project and missing-id caches live in
 * module scope, so one shared instance would let an earlier test's lookup
 * answer a later test's request. A different trailing comment is a different
 * data: URL, which Node evaluates as a new module.
 */
let loads = 0;
async function loadProxy() {
  loads += 1;
  return import(dataUrl(`${js}\n// instance ${loads}\n`));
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

/** The slice of NextRequest proxy.ts reads: nextUrl, cloneable. */
function request(url) {
  const nextUrl = new URL(url);
  nextUrl.clone = () => new URL(nextUrl.href);
  return { nextUrl };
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

test("a segment that is not a number is left to the page, unlooked-up", async () => {
  for (const path of ["/companies/acme-gold", "/companies/commodity"]) {
    const { res, calls } = await run(path, {});
    assert.deepEqual(res, NEXT, path);
    assert.deepEqual(calls, [], path);
  }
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
