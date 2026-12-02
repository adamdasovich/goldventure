/**
 * A briefing card's "why it mattered" line (2026-12-02): the window's move
 * set beside what was published in it, from the card's own data, no model
 * call. It never says one caused the other: "a window that includes" the
 * release. A move with nothing on file in the window is said so, which is
 * what a move on nothing looks like (the /daily-briefing page's own words).
 *
 * Imports nothing at run time, so tests/unit/briefingWhy.test.mjs can load
 * it as capCopy.test.mjs loads lib/capCopy.ts.
 */

/** The parts of a briefing card (components/dashboard/useBriefing
 *  CompanyBlock) this reads. */
export interface WhyCard {
  price: { change_pct: number | null } | null;
  news: { type: string; date: string; is_material: boolean }[];
  financings: unknown[];
  documents: unknown[];
  insider?: { items: unknown[] } | null;
}

/** A move this large over the window gets the line. */
export const WHY_MOVE_PCT = 5;

export function whyLine(company: WhyCard, windowDays: number): string | null {
  const change = company.price?.change_pct;
  if (change == null || Math.abs(change) < WHY_MOVE_PCT) return null;
  const dir = change > 0 ? "Up" : "Down";
  const size = `${Math.abs(change).toFixed(1)}%`;
  const lead =
    company.news.find((n) => n.is_material) ?? company.news[0] ?? null;
  if (lead) {
    const kind = (lead.type || "news").toLowerCase();
    // Noon UTC: a bare YYYY-MM-DD is UTC midnight, the day before in Toronto.
    const when = new Date(
      `${lead.date.slice(0, 10)}T12:00:00Z`,
    ).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    });
    return `${dir} ${size} over ${windowDays} days, a window that includes its ${kind} release of ${when}.`;
  }
  if (company.financings.length > 0) {
    return `${dir} ${size} over ${windowDays} days, with a financing announced in the window.`;
  }
  if (!company.documents.length && !(company.insider?.items.length ?? 0)) {
    return `${dir} ${size} over ${windowDays} days with no release, financing or filing on file in that time.`;
  }
  return null;
}
