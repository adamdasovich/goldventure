"use client";

import Link from "next/link";
import { trackTool } from "@/lib/analytics";

/**
 * "Run on {company}": the investor tools that have something to say about
 * this company, opened with ?company_id= where the tool reads it so it
 * starts on the company.
 *
 * Shown by what the company has on file, so no link lands on an empty
 * result: financings bring the dilution and warrant tools, resource
 * estimates the resource tools, SEDI filings the insider views, processed
 * technical reports the due-diligence assistant. Peer comparison works for
 * any company.
 */

interface Props {
  companyId: number;
  companyName: string;
  /** The profile's canonical path, for the Insiders tab link. */
  profileHref: string;
  hasFinancings: boolean;
  hasResources: boolean;
  hasInsiderFilings: boolean;
  hasReports: boolean;
}

type ToolLink = { slug: string; label: string; href: string };

export default function CompanyToolsRow({
  companyId,
  companyName,
  profileHref,
  hasFinancings,
  hasResources,
  hasInsiderFilings,
  hasReports,
}: Props) {
  const q = `?company_id=${companyId}`;
  const tools: ToolLink[] = [
    {
      slug: "peer-comparison",
      label: "Peer Comparison",
      href: `/investor-tools/peer-comparison${q}`,
    },
  ];
  if (hasFinancings)
    tools.push(
      {
        slug: "dilution-tracker",
        label: "Dilution Tracker",
        href: `/investor-tools/dilution-tracker${q}`,
      },
      {
        slug: "warrant-radar",
        label: "Warrant Radar",
        href: `/investor-tools/warrant-radar${q}`,
      },
    );
  if (hasResources)
    tools.push(
      {
        slug: "resource-growth",
        label: "Resource Growth",
        href: `/investor-tools/resource-growth${q}`,
      },
      // Grade Ranker and the Insider Placement Tracker rank the whole
      // sector and read no company_id; they open on the full ranking.
      {
        slug: "grade-ranker",
        label: "Grade Ranker",
        href: "/investor-tools/grade-ranker",
      },
    );
  if (hasReports)
    tools.push({
      slug: "due-diligence",
      label: "Due Diligence",
      href: `/investor-tools/due-diligence${q}`,
    });
  if (hasInsiderFilings)
    tools.push(
      {
        slug: "insiders-tab",
        label: "Insider trades",
        href: `${profileHref}?tab=insiders`,
      },
      {
        slug: "insider-placements",
        label: "Insider Placement Tracker",
        href: "/investor-tools/insider-placements",
      },
    );

  const track = (slug: string) =>
    trackTool("chip", { tool: slug, company_id: companyId, from: "profile" });

  return (
    <section id="company-tools" aria-labelledby="company-tools-heading">
      <h2
        id="company-tools-heading"
        className="text-2xl font-bold text-gold-400 mb-4"
      >
        Run on {companyName}
      </h2>
      <ul className="flex flex-wrap gap-3">
        {tools.map((t) => (
          <li key={t.slug}>
            {t.slug === "insiders-tab" ? (
              // A full load, not a client navigation: the tabs read ?tab=
              // on mount, so a same-page Link would change the URL and
              // leave the Overview tab showing.
              <a
                href={t.href}
                onClick={() => track(t.slug)}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 hover:text-gold-300 transition-colors text-sm"
              >
                {t.label} →
              </a>
            ) : (
              <Link
                href={t.href}
                onClick={() => track(t.slug)}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 hover:text-gold-300 transition-colors text-sm"
              >
                {t.label} →
              </Link>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
