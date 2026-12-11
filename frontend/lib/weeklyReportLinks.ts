/**
 * A week's report as the API serves it, as paths on this site.
 *
 * The API answers `pdf_url` and `html_url` built from the host of the
 * request that asked. The report pages are rendered on the server, which
 * asks the API at its loopback address, so until 2026-12-09 every "PDF"
 * link in their HTML read `http://localhost:8000/api/reports/weekly/.../pdf/`
 * (31 links on /reports/weekly and one on each report's page; no request
 * for a PDF had reached nginx in the 14 days of logs). A path on this site
 * needs no host: nginx sends `/api/` to the API.
 *
 * Imports nothing: its unit test loads it from a data URL.
 */

export function weeklyPdfPath(weekEnding: string): string {
  return `/api/reports/weekly/${weekEnding}/pdf/`;
}

export function weeklyPrintPath(weekEnding: string): string {
  return `/api/reports/weekly/${weekEnding}/`;
}

/* ------------------------------------------------------------------ */
/* Citing a week (2026-12-11): the report page's "Use these figures"   */
/* block, from an outside SEO audit's proposal. The JMI levels and the */
/* figures the report computes are CC BY 4.0 (/terms, "Reusing the     */
/* data"); the link is the attribution.                                */
/* ------------------------------------------------------------------ */

const SITE = "https://juniorminingintelligence.com";

/** The week's page, the address a citation names. */
export function weeklyReportUrl(weekEnding: string): string {
  return `${SITE}/reports/weekly/${weekEnding}`;
}

/** One line to paste under a quoted figure; `label` is the week's end as
 *  the page prints it ("December 4, 2026"). Same shape as the index pages'
 *  and the monthly report's "Cite as". */
export function weeklyCiteLine(weekEnding: string, label: string): string {
  return `Junior Mining Intelligence, "Weekly Snapshot, week ending ${label}", ${weeklyReportUrl(weekEnding)} (CC BY 4.0).`;
}

/** The same as an HTML link, tagged as the embeds are (utm_source=embed),
 *  so a visit from a site that pasted it is counted as such. */
export function weeklyLinkSnippet(weekEnding: string, label: string): string {
  const href = `${weeklyReportUrl(weekEnding)}?utm_source=embed&amp;utm_medium=referral&amp;utm_campaign=weekly_cite`;
  const text = `Junior Mining Intelligence, Weekly Snapshot, week ending ${label}`
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  return `<a href="${href}" target="_blank" rel="noopener">${text}</a>`;
}
