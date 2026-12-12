import { renderCompanyProfile, type ProfileProps } from "../../renderProfile";

/**
 * Arm B of the profile's A/B test (lib/experiments.ts, prof1): the profile
 * with the catalyst strip. Reached only through proxy.ts, which rewrites a
 * visitor in arm B from /companies/<id>-<slug> to here; the proxy answers
 * this route's own address with a 404, so it is never a second URL for a
 * profile. Metadata, canonical and JSON-LD come from the layouts above, the
 * same as arm A's.
 *
 * No page is prerendered: each is rendered on its first request and then
 * cached for the hour, as arm A's are.
 */
export async function generateStaticParams() {
  return [];
}

export const dynamicParams = true;

export const revalidate = 3600;

export default async function CompanyDetailPageB(props: ProfileProps) {
  return renderCompanyProfile(props, "b");
}
