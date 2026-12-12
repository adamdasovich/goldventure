import { companyStaticParams } from "@/lib/companyStaticParams";
import { renderCompanyProfile, type ProfileProps } from "../renderProfile";

export async function generateStaticParams() {
  return companyStaticParams();
}

// Ids outside generateStaticParams render on demand and are then cached like
// the prerendered ones. This used to be `false`: with dynamic params enabled
// Next serves an ISR shell for an unknown id and answers HTTP 200, so
// /companies/<anything> read as a soft 404 over an unbounded URL space. But
// `false` also 404'd every company onboarded after the last build until the
// next deploy (NevGold, 2026-10-24). The soft-404 guard now lives in
// proxy.ts, which asks the API before the route runs and answers a real 404
// for an id that does not exist; only an existing company reaches this page.
export const dynamicParams = true;

export const revalidate = 3600;

/** The profile; arm A of its A/B test (../renderProfile.tsx). */
export default async function CompanyDetailPage(props: ProfileProps) {
  return renderCompanyProfile(props, "a");
}
