"use client";

/**
 * Liquidity, risks, share data and outlook from the company's latest
 * processed MD&A (GET /api/companies/<id>/mda/), under the balance sheet on
 * the Financial Statements tab. Each section starts collapsed: the excerpts
 * run to 1,500 characters and four open at once push the filings list off
 * the screen.
 *
 * The text sits behind the same Prospector gate as the balance-sheet
 * figures (free in beta); below it the section names stay, so a reader can
 * see what is there.
 */

import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import { useCompanyTab } from "@/hooks/useCompanyTab";
import { companyExtrasPaths, type CompanyMda } from "@/lib/companyExtrasApi";

interface Props {
  companyId: string | number;
  companyName: string;
  /** False when the balance-sheet banner above already makes the offer. */
  showUnlockBanner: boolean;
}

function lowerFirst(s: string): string {
  return s.charAt(0).toLowerCase() + s.slice(1);
}

export default function MdaSections({
  companyId,
  companyName,
  showUnlockBanner,
}: Props) {
  const { data, loading, error } = useCompanyTab<CompanyMda>(
    companyExtrasPaths.mda(companyId),
    "The MD&A excerpts could not be loaded right now.",
  );

  if (loading) return null;
  if (error) return <p className="mb-8 text-sm text-slate-500">{error}</p>;
  if (!data?.document || !data.sections.length) return null;
  const doc = data.document;

  return (
    <>
      <section
        aria-labelledby="mda-excerpts-heading"
        className="mb-8 rounded-xl border border-slate-800 bg-slate-900/60 p-4"
      >
        <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2">
          <h3
            id="mda-excerpts-heading"
            className="text-sm font-semibold uppercase tracking-wide text-slate-400"
          >
            From the latest MD&amp;A
          </h3>
          {/^https?:\/\//i.test(doc.source_url || "") ? (
            <a
              href={doc.source_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 sm:min-h-0 items-center text-xs text-slate-500 hover:text-slate-300 underline underline-offset-2"
            >
              {doc.period_label}
            </a>
          ) : (
            <span className="text-xs text-slate-500">{doc.period_label}</span>
          )}
        </div>
        <div className="divide-y divide-slate-800">
          {data.sections.map((s) => (
            <details key={s.section_type} className="group">
              <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 text-sm font-medium text-slate-200 hover:text-gold-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 rounded [&::-webkit-details-marker]:hidden">
                <span>{s.label}</span>
                <svg
                  aria-hidden="true"
                  viewBox="0 0 20 20"
                  className="h-4 w-4 shrink-0 fill-current text-slate-500 transition-transform group-open:rotate-180"
                >
                  <path d="M5.3 7.3a1 1 0 0 1 1.4 0L10 10.6l3.3-3.3a1 1 0 1 1 1.4 1.4l-4 4a1 1 0 0 1-1.4 0l-4-4a1 1 0 0 1 0-1.4z" />
                </svg>
              </summary>
              <div className="pb-4">
                {s.text ? (
                  <p className="whitespace-pre-line break-words text-sm leading-relaxed text-slate-300">
                    {s.text}
                  </p>
                ) : (
                  <p className="text-sm text-slate-500">
                    The excerpt is part of Prospector.
                  </p>
                )}
                <AskSocratesLink
                  question={`What does ${companyName}'s latest MD&A say about ${lowerFirst(s.label)}?`}
                  companyId={Number(companyId) || null}
                  companyName={companyName}
                  via="profile_mda"
                  className="mt-3"
                />
              </div>
            </details>
          ))}
        </div>
        <p className="mt-3 text-xs text-slate-500">
          Read automatically from {doc.title}. Open the filing for the full text
          before relying on a passage.
        </p>
      </section>
      {data.is_locked && showUnlockBanner && (
        <InsiderUnlockBanner
          heading="The MD&A excerpts"
          plural
          body="Liquidity, risks, share data and outlook from the latest MD&A, for every company on the platform."
        />
      )}
    </>
  );
}
