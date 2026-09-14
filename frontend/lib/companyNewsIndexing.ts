/**
 * Indexing bar for /companies/{id}-{slug}/news.
 *
 * Fewer stored releases than this and the page is a handful of links: it
 * stays reachable from the profile but is noindexed and left out of the
 * sitemap. Both places read this one constant so they cannot disagree
 * (submitted-plus-noindexed is a quality signal against the domain).
 */
export const MIN_INDEXABLE_NEWS = 5;

export function newsPageIndexable(
  newsCount: number | null | undefined,
): boolean {
  return (newsCount ?? 0) >= MIN_INDEXABLE_NEWS;
}
