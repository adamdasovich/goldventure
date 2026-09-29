import { Metadata } from "next";

/**
 * Keeps the per-company financing page out of the index.
 *
 * It is a client component: the server HTML carries 8 words, the rest loads
 * after hydration. /open-financings links one per company (362 on
 * 2026-09-29), all indexable and all inheriting the profile's title, which
 * is how a shell ends up reported as a soft 404. The profile already carries
 * the financings; this page is where a signed-in investor acts on one.
 *
 * `canonical: null` drops the profile canonical inherited from the company
 * layout -- noindex alongside a canonical to another page is a conflicting
 * signal, and the profile is the page that must stay indexed.
 */
export const metadata: Metadata = {
  robots: { index: false, follow: true },
  alternates: { canonical: null },
};

export default function CompanyFinancingLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
