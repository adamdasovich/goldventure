"use client";

import AskBox from "@/components/socrates/AskBox";
import { trackSocrates } from "@/lib/analytics";
import { askCompanyDock } from "@/lib/companyDock";
import { companyPrompts } from "@/lib/socrates";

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
    </section>
  );
}
