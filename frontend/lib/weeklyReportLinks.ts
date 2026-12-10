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
