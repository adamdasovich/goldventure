"use client";

import { useEffect } from "react";
import type { SocratesCompanyMatch, SocratesMatchedCompany } from "@/lib/api";
import { companyHref } from "@/lib/companyUrl";
import { tickerLine } from "@/lib/companySeo";
import { trackSocrates } from "@/lib/analytics";

/**
 * Under the question box while it holds a company's name or ticker and
 * nothing has been sent (hooks/useCompanyMatch.ts; 2026-12-08, Reader Needs
 * proposal 1): the companies on file it names, each a link to the profile,
 * or "No company by that name is covered on this site." with the closest
 * name on file. Links open in a new tab, as "He has answered this" does: the
 * pop-up does not close on its own, and the conversation stays where it is.
 * Nothing is sent and no question is spent.
 *
 * One row: on a phone the links scroll sideways rather than wrap, so the box
 * loses one line (each link is 44px tall there, the site's touch size).
 */

export const NOT_COVERED_LINE =
  "No company by that name is covered on this site.";

/* Shown once per kind and surface in a page load: the line comes and goes
   as the reader types, and each return is not another showing. */
const shown = new Set<string>();

function label(c: SocratesMatchedCompany): string {
  const listing = tickerLine({
    name: c.name,
    ticker_symbol: c.ticker,
    exchange: c.exchange,
  });
  return listing ? `${c.name} (${listing})` : c.name;
}

const LINK =
  "inline-flex min-h-11 shrink-0 items-center rounded-full border border-gold-500/30 px-2.5 text-gold-300 transition-colors hover:border-gold-500/60 hover:text-gold-200 sm:min-h-0 sm:py-0.5";

export default function CompanyMatchLine({
  match,
  surface,
}: {
  match: SocratesCompanyMatch;
  /** Where the conversation is (page, modal, dock), for analytics. */
  surface: string;
}) {
  const kind = match.matches.length ? "match" : "not_covered";
  useEffect(() => {
    const key = `${surface}:${kind}`;
    if (shown.has(key)) return;
    shown.add(key);
    // The surface only: never the words typed or a company's name.
    trackSocrates(
      kind === "match" ? "company_match_shown" : "not_covered_shown",
      { surface },
    );
  }, [kind, surface]);

  if (match.matches.length) {
    return (
      <div
        data-testid="company-match"
        className="mt-1.5 flex min-w-0 items-center gap-1.5 overflow-x-auto text-[11px] text-slate-500"
      >
        <span className="shrink-0">On file:</span>
        {match.matches.map((c) => (
          <a
            key={c.id}
            href={companyHref(c)}
            target="_blank"
            rel="noopener"
            title="Open the profile in a new tab"
            onClick={() => trackSocrates("company_match_click", { surface })}
            className={LINK}
          >
            {label(c)}
          </a>
        ))}
      </div>
    );
  }

  return (
    <p
      data-testid="company-not-covered"
      className="mt-1.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-[11px] text-slate-500"
    >
      <span>{NOT_COVERED_LINE}</span>
      {match.closest && (
        <span className="inline-flex min-w-0 items-center gap-1.5">
          Closest name on file:
          <a
            href={companyHref(match.closest)}
            target="_blank"
            rel="noopener"
            title="Open the profile in a new tab"
            onClick={() =>
              trackSocrates("company_match_click", {
                surface,
                kind: "closest",
              })
            }
            className={LINK}
          >
            {label(match.closest)}
          </a>
        </span>
      )}
    </p>
  );
}
