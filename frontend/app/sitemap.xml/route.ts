import { allSitemapEntries } from "@/lib/sitemapEntries";
import { groupsWithEntries, sitemapIndexXml } from "@/lib/sitemapGroups";

/**
 * /sitemap.xml: the index of the per-template sitemaps (2026-12-11, SEO
 * audit B2; lib/sitemapGroups.ts). robots.txt names this address, as it did
 * the single sitemap. Each child is listed with its newest lastmod; a group
 * with no entries is left out. Regenerated hourly, as the children are.
 */
export const revalidate = 3600;

const BASE_URL = "https://juniorminingintelligence.com";

export async function GET() {
  const entries = await allSitemapEntries();
  return new Response(sitemapIndexXml(BASE_URL, groupsWithEntries(entries)), {
    headers: { "Content-Type": "application/xml; charset=utf-8" },
  });
}
