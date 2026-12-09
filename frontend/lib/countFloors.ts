/**
 * Counts typed into prose: metadata, share text, FAQ answers and sentences
 * where a live figure cannot go. Rendered figures come from
 * lib/platformStats.ts (fetchPlatformStats); prose uses these floors, which
 * stay true as the database grows (SEO plan, 2026-12-09: "500+ companies"
 * was still in /investor-tools' share text and "60+ terms" on /about, three
 * other pages and a component, with 423 companies and 114 terms on file).
 *
 * Raise a floor only when the live figure has passed the next round number
 * for good. tests/unit/countFloors.test.mjs fails on a floor typed anywhere
 * else in the frontend. No imports: client components read it too.
 * On 2026-12-09: 423 companies, 25,000+ releases, 5,422 documents, 114
 * glossary terms.
 */
export const FLOORS = {
  companies: "400+",
  news_releases: "25,000+",
  documents: "5,000+",
  glossary_terms: "100+",
} as const;
