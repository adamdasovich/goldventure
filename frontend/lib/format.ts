/**
 * "Mar 4, 2026" from an ISO date or timestamp, or "" when missing or
 * unparseable. A bare YYYY-MM-DD is read as UTC midnight and printed in UTC,
 * so a filing dated the 4th never shows as the 3rd west of Greenwich.
 */
export function fmtDate(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** A DRF decimal (string) or number as a number; null when absent or NaN. */
export function num(v?: string | number | null): number | null {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n === null || n === undefined || Number.isNaN(n) ? null : n;
}
