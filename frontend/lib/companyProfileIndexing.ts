/**
 * Indexing bar for the company profile, /companies/{id}-{slug}.
 *
 * A profile with no description or no projects reads as a soft 404 to
 * Google: it stays reachable but is noindexed. The rule is applied by
 * proxy.ts as a per-request X-Robots-Tag header, never as a meta tag in the
 * page (ISR would cache it past the day the profile is filled in).
 *
 * The DETAIL endpoint serializes `projects` (an array); only the LIST
 * endpoint carries `project_count`. Reading `project_count` alone once made
 * every profile thin, so the array is counted first.
 */
export function profileIndexable(company: {
  description?: unknown;
  projects?: unknown;
  project_count?: unknown;
}): boolean {
  const projectCount = Array.isArray(company.projects)
    ? company.projects.length
    : typeof company.project_count === "number"
      ? company.project_count
      : 0;
  return Boolean(company.description) && projectCount > 0;
}
