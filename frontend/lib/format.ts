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

/**
 * "Nov 22, 2026" ("November 22, 2026" with `month: "long"`) for a timestamp,
 * on Toronto's calendar, the platform's day (see todayToronto): the same on
 * the UTC server and in every reader's browser. Formatted in the server's
 * zone, a Server Component printed a question asked at 9:30 PM Eastern as
 * the next day, while the list beside it, formatted in the browser, said the
 * day it was asked.
 */
export function fmtDayToronto(
  iso?: string | null,
  month: "short" | "long" = "short",
): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month,
    day: "numeric",
    timeZone: "America/Toronto",
  });
}

/** A DRF decimal (string) or number as a number; null when absent or NaN. */
export function num(v?: string | number | null): number | null {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n === null || n === undefined || Number.isNaN(n) ? null : n;
}

/** "512 B", "48 KB", "3.2 MB". */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** "840 ms", "2.4 s"; "–" when missing. */
export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;
}

/** "Nov 4, 3:12 PM" in the reader's time zone, with seconds when asked. */
export function formatWhen(iso: string, withSeconds = false): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...(withSeconds ? { second: "2-digit" } : {}),
  });
}

/** "40 s ago", "12 min ago", "3 h ago", "2 d ago" against `now` (ms), which
 *  the caller passes so a render stays pure. */
export function ago(iso: string | null, now: number): string {
  if (!iso) return "–";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** Today in Toronto as YYYY-MM-DD, the platform's calendar (the server is
 *  UTC, a day ahead from 8 PM Eastern). For server pages: a client render
 *  must not read the clock. */
export function todayToronto(now: Date = new Date()): string {
  return now.toLocaleDateString("en-CA", { timeZone: "America/Toronto" });
}
