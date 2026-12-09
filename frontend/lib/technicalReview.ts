/**
 * Guides a professional geologist has reviewed, by path, with the date of
 * the review (SEO plan, 2026-12-09). The geologist is not named and the
 * guides carry no `reviewedBy` markup: the owner's decisions of that day.
 * Only guides actually reviewed, with the real date; the owner gave the
 * four below, reviewed 2026-12-09. A new review is a new date here, and
 * the line on the guide (components/guides/TechnicalReviewLine.tsx)
 * follows. No imports: tests/unit/technicalReview.test.mjs loads it as is.
 */
export const TECHNICAL_REVIEWS: Record<string, string> = {
  "/guides/how-to-read-ni-43-101-report": "2026-12-09",
  "/guides/inferred-vs-indicated-vs-measured-resources": "2026-12-09",
  "/guides/how-to-interpret-mining-drill-results": "2026-12-09",
  "/guides/gold-grade-explained": "2026-12-09",
};

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** "2026-12-09" as "December 9, 2026", the guides' own date style. */
export function longDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

/** The line a reviewed guide prints, or null for one not reviewed. */
export function technicalReviewLine(path: string): string | null {
  const date = TECHNICAL_REVIEWS[path];
  return date
    ? `Technical review: a professional geologist (P.Geo.), ${longDate(date)}`
    : null;
}
