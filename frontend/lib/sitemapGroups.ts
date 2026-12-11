/**
 * The sitemap, one file per page template (2026-12-11, SEO audit B2).
 *
 * /sitemap.xml is an index (app/sitemap.xml/route.ts) of one child per group
 * below, served by app/sitemaps/sitemap.ts at /sitemaps/sitemap/<group>.xml.
 * Search Console and Bing then report submitted and indexed pages per
 * template, which is how the SEO plan is measured. Every address goes to
 * exactly one group (`sitemapGroup`, "pages" taking what no other does), so
 * the children together hold what the single sitemap held.
 *
 * Imports nothing: tests/unit/sitemapGroups.test.mjs loads it from a data URL.
 * The backend reads the index through core/sitemap_read.py (the link check,
 * IndexNow, import_guides).
 */

export const SITEMAP_GROUPS = [
  "pages",
  "companies",
  "company-news",
  "projects",
  "commodities",
  "insiders",
  "answers",
  "guides",
  "glossary",
  "reports",
  "services",
  "indexes",
] as const;

export type SitemapGroup = (typeof SITEMAP_GROUPS)[number];

/** The group a path belongs to. */
export function sitemapGroup(pathname: string): SitemapGroup {
  const p = pathname.replace(/\/+$/, "") || "/";
  if (/^\/companies\/commodity(\/|$)/.test(p)) return "commodities";
  if (/^\/companies\/[^/]+\/news$/.test(p)) return "company-news";
  if (/^\/companies\/[^/]+\/projects(\/|$)/.test(p)) return "projects";
  if (/^\/companies\/[^/]+(\/|$)/.test(p)) return "companies";
  if (/^\/insiders(\/|$)/.test(p)) return "insiders";
  if (/^\/ask-socrates\/(q\/|answers$)/.test(p)) return "answers";
  if (/^\/guides(\/|$)/.test(p)) return "guides";
  if (/^\/glossary(\/|$)/.test(p)) return "glossary";
  if (/^\/reports(\/|$)/.test(p)) return "reports";
  if (/^\/services(\/|$)/.test(p)) return "services";
  if (/^\/indexes(\/|$)/.test(p)) return "indexes";
  return "pages";
}

export function childSitemapPath(group: SitemapGroup): string {
  return `/sitemaps/sitemap/${group}.xml`;
}

interface Entry {
  url: string;
  lastModified?: string | Date;
}

function pathOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

/** The entries of one group. */
export function entriesOf<T extends Entry>(entries: T[], group: string): T[] {
  return entries.filter((e) => sitemapGroup(pathOf(e.url)) === group);
}

/** Each group that has entries, with its newest lastmod ("" when none of
 *  its entries carries one), in SITEMAP_GROUPS order. */
export function groupsWithEntries(
  entries: Entry[],
): { group: SitemapGroup; lastmod: string }[] {
  const newest = new Map<SitemapGroup, string>();
  for (const e of entries) {
    const group = sitemapGroup(pathOf(e.url));
    let mod = "";
    if (e.lastModified) {
      const d = new Date(e.lastModified);
      if (!Number.isNaN(d.getTime())) mod = d.toISOString();
    }
    const had = newest.get(group);
    if (had === undefined || mod > had) newest.set(group, mod);
  }
  return SITEMAP_GROUPS.filter((g) => newest.has(g)).map((g) => ({
    group: g,
    lastmod: newest.get(g) ?? "",
  }));
}

/** The sitemap index document. */
export function sitemapIndexXml(
  base: string,
  groups: { group: SitemapGroup; lastmod: string }[],
): string {
  const rows = groups.map(
    ({ group, lastmod }) =>
      `<sitemap><loc>${base}${childSitemapPath(group)}</loc>` +
      (lastmod ? `<lastmod>${lastmod}</lastmod>` : "") +
      `</sitemap>`,
  );
  return (
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    rows.join("\n") +
    "\n</sitemapindex>\n"
  );
}
