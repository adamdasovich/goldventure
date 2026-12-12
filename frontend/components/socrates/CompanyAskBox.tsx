"use client";

import { Scale } from "lucide-react";
import AskBox from "@/components/socrates/AskBox";
import { trackSocrates } from "@/lib/analytics";
import { askCompanyDock, prefillCompanyDock } from "@/lib/companyDock";
import { THESIS_BUTTON, companyPrompts, thesisPrefill } from "@/lib/socrates";

interface CompanyAskBoxProps {
  companyId: number;
  companyName: string;
}

/**
 * "Ask Socrates about {company}" at the top of a profile's Overview tab: a
 * question box and four of the dock's own questions as chips. A typed
 * question or a chip opens the dock and sends it under the company.
 *
 * The floating button was the profile's only way in besides the header: in
 * the 28 days to 2026-11-25, 190 visitors saw a profile (81% of the views
 * on a desktop) and 5 to 7 pressed Ask. The button says he exists; the
 * chips say what he can be asked about this company.
 */
export default function CompanyAskBox({
  companyId,
  companyName,
}: CompanyAskBoxProps) {
  return (
    <section
      aria-labelledby="company-ask-heading"
      className="mb-8 rounded-xl border border-gold-500/30 bg-slate-800/40 p-4 sm:p-5"
    >
      <h2
        id="company-ask-heading"
        className="mb-3 text-base font-semibold text-gold-300"
      >
        Ask Socrates about {companyName}
      </h2>
      <AskBox
        id="company-ask-box"
        via="profile_ask_box"
        hint="A question about its projects, financings, insiders or news…"
        hintShort="Ask about this company…"
        chips={companyPrompts(companyName).slice(0, 4)}
        chipMode="send"
        context={{ company_id: companyId }}
        onAsk={(question) => {
          // The dock opens without its button being pressed: this is the
          // launcher's event.
          trackSocrates("open", {
            surface: "dock",
            via: "profile_ask_box",
            company_id: companyId,
          });
          askCompanyDock(question);
        }}
        className="max-w-3xl"
      />
      {/* Cross-Examine My Thesis (2026-12-05): the reader writes why they
          are looking at the company and Socrates answers with what the
          filings add to those reasons. The dock opens with the sentence
          begun; it spends one of the day's questions only when sent. */}
      <div className="mt-3 flex max-w-3xl flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-400">
        <span>Your reasons, against the filings:</span>
        <button
          type="button"
          data-testid="thesis-button"
          data-ab-goal=""
          onClick={() => {
            trackSocrates("thesis_open", {
              surface: "dock",
              via: "profile_thesis",
              company_id: companyId,
            });
            prefillCompanyDock(thesisPrefill(companyName));
          }}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-gold-500/40 px-3 py-1.5 font-medium text-gold-300 transition-colors hover:border-gold-400 hover:bg-gold-500/10 hover:text-gold-200"
        >
          <Scale className="h-4 w-4" aria-hidden="true" />
          {THESIS_BUTTON}
        </button>
      </div>
    </section>
  );
}
