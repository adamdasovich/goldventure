"use client";

import { AskQuestionLink } from "@/components/socrates/AskSocratesLink";
import type { StripCard } from "@/lib/catalystStrip";

/**
 * The catalyst strip (lib/catalystStrip.ts makes every word): arm B of the
 * profile's A/B test, between the price row and the tabs. Server-rendered
 * with the page, one fixed shape, so it moves nothing after load. Each card
 * is one target: a tab, a link or the Socrates question.
 */
export default function CatalystStrip({
  cards,
  companyId,
  companyName,
  onTab,
}: {
  cards: StripCard[];
  companyId: number;
  companyName: string;
  onTab: (tab: "insiders" | "financings") => void;
}) {
  const box =
    "flex h-full min-h-11 w-full flex-col items-start gap-0.5 rounded-lg border px-3 py-2.5 text-left transition-colors";
  const quiet = `${box} border-slate-700 bg-slate-800/60`;
  const active = `${box} bg-slate-800/60 hover:border-gold-500/60 hover:bg-slate-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-400`;

  const body = (c: StripCard, arrow = "→") => (
    <>
      <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
        {c.label}
      </span>
      <span className="text-sm font-semibold leading-snug text-white">
        {c.value}
      </span>
      {c.detail && (
        <span className="text-xs leading-snug text-slate-400">{c.detail}</span>
      )}
      {c.cta && (
        <span className="mt-auto pt-1 text-xs font-medium text-gold-400">
          {c.cta} {arrow}
        </span>
      )}
    </>
  );

  return (
    <section
      aria-label={`${companyName} at a glance`}
      data-testid="catalyst-strip"
      className="px-4 pt-5 sm:px-6 lg:px-8"
    >
      <ul className="mx-auto grid max-w-7xl list-none grid-cols-1 gap-2 pl-0 min-[420px]:grid-cols-2 lg:grid-cols-4">
        {cards.map((c) => (
          <li key={c.key} className="min-w-0" data-card={c.key}>
            {c.key === "socrates" && c.question ? (
              <AskQuestionLink
                question={c.question}
                companyId={companyId}
                companyName={companyName}
                via="profile_strip"
                className={`${active} border-gold-500/40`}
              >
                {body(c)}
              </AskQuestionLink>
            ) : c.tab ? (
              <button
                type="button"
                data-ab-goal=""
                onClick={() => onTab(c.tab!)}
                className={`${active} border-slate-700`}
              >
                {body(c)}
              </button>
            ) : c.href ? (
              <a
                href={c.href}
                {...(c.external
                  ? { target: "_blank", rel: "noopener noreferrer" }
                  : {})}
                className={`${active} border-slate-700`}
              >
                {body(c, c.external ? "↗" : "→")}
              </a>
            ) : (
              <div className={quiet}>{body(c)}</div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
