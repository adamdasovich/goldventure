import type { MetadataRoute } from "next";
import { allSitemapEntries } from "@/lib/sitemapEntries";
import { SITEMAP_GROUPS, entriesOf } from "@/lib/sitemapGroups";

/**
 * The per-template sitemaps, /sitemaps/sitemap/<group>.xml (2026-12-11, SEO
 * audit B2), listed by the index at /sitemap.xml. They live under /sitemaps
 * so that Next's own sitemap route never claims /sitemap.xml, which the
 * index's route handler serves. The entries and their rules are
 * lib/sitemapEntries.ts; the groups, lib/sitemapGroups.ts.
 */
export const revalidate = 3600;

export async function generateSitemaps() {
  return SITEMAP_GROUPS.map((id) => ({ id }));
}

export default async function sitemap(props: {
  id: Promise<string>;
}): Promise<MetadataRoute.Sitemap> {
  const id = await props.id;
  return entriesOf(await allSitemapEntries(), id);
}
