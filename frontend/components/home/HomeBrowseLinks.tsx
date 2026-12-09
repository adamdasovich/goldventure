import Link from "next/link";

/**
 * The homepage's links to the pages built for its searches (SEO plan,
 * 2026-12-09). The homepage's HTML linked /companies 3 times, /news 5, a
 * guide once and no commodity page, while the commodity pages hold the
 * volume ("canadian gold stocks" 5,580 searches a month) and ranked 23 to
 * 40. A server component, rendered into the page's first HTML: the counts
 * come from app/page.tsx, the same lists the commodity pages show.
 */

export type BrowseFacet = {
  slug: string;
  label: string;
  /** Companies on the commodity page; null when the API did not answer. */
  count: number | null;
};

/** The guides with the most Search Console clicks in the 90 days to
 *  2026-12-06 (resource categories 129, drill results 78, gold grade 56),
 *  and the NI 43-101 guide, the plan's P1 (840 searches a month in Canada,
 *  at 10.8 to 13.6). */
export const HOME_GUIDES = [
  {
    href: "/guides/inferred-vs-indicated-vs-measured-resources",
    label: "Inferred vs indicated vs measured resources",
  },
  {
    href: "/guides/how-to-interpret-mining-drill-results",
    label: "How to read mining drill results",
  },
  {
    href: "/guides/gold-grade-explained",
    label: "Gold grade explained: g/t, oz/t and ppm",
  },
  {
    href: "/guides/how-to-read-ni-43-101-report",
    label: "How to read an NI 43-101 report",
  },
];

/** "Junior gold stocks", "Junior rare earth stocks". */
export function facetLinkLabel(label: string): string {
  const metal = label.toLowerCase().replace(/^rare earths$/, "rare earth");
  return `Junior ${metal} stocks`;
}

const LINK =
  "inline-flex min-h-11 items-center text-sm text-slate-300 transition-colors hover:text-gold-400";

export default function HomeBrowseLinks({
  facets,
  companies,
}: {
  facets: BrowseFacet[];
  /** Companies on file (platform stats), for the /companies link. */
  companies: number;
}) {
  return (
    <section
      aria-labelledby="browse-heading"
      className="py-10 md:py-14 px-4 sm:px-6 lg:px-8"
    >
      <div className="max-w-5xl mx-auto">
        <h2
          id="browse-heading"
          className="text-xl font-semibold text-slate-100 mb-6"
        >
          Browse the research
        </h2>
        <div className="grid gap-8 sm:grid-cols-3">
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-gold-400 mb-2">
              Companies
            </h3>
            <ul>
              <li>
                <Link href="/companies" className={LINK}>
                  All junior mining companies ({companies})
                </Link>
              </li>
              {facets.map((f) => (
                <li key={f.slug}>
                  <Link
                    href={`/companies/commodity/${f.slug}`}
                    className={LINK}
                  >
                    {facetLinkLabel(f.label)}
                    {f.count !== null ? ` (${f.count})` : ""}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-gold-400 mb-2">
              News
            </h3>
            <ul>
              <li>
                <Link href="/news" className={LINK}>
                  Junior mining news: company press releases
                </Link>
              </li>
            </ul>
          </div>
          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-gold-400 mb-2">
              Guides
            </h3>
            <ul>
              {HOME_GUIDES.map((g) => (
                <li key={g.href}>
                  <Link href={g.href} className={LINK}>
                    {g.label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}
