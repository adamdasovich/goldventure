"use client";

import Link from "next/link";
import { CompanyCard } from "@/components/dashboard/DailyBriefing";
import type { Briefing } from "@/components/dashboard/useBriefing";
import { fmtDayToronto } from "@/lib/format";

/**
 * A real briefing on /daily-briefing (2026-12-02): the dashboard's cards,
 * built by the server over a fixed list (the five largest JMI Gold
 * members, backend dashboard/sample-briefing/) and rendered into the page's
 * HTML. Until then the page described the briefing in prose and a visitor
 * saw none before building a watchlist.
 */
export default function SampleBriefing({ briefing }: { briefing: Briefing }) {
  const cards = briefing.companies ?? [];
  if (!cards.length) return null;
  const day = briefing.session_date ?? briefing.date;
  return (
    <section
      aria-labelledby="sample-briefing-title"
      className="mt-8 rounded-2xl border border-gold-500/30 bg-slate-900/60 p-5 sm:p-6"
    >
      <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
        A live example
      </p>
      <h2
        id="sample-briefing-title"
        className="mt-1 text-xl font-semibold text-white"
      >
        {briefing.watchlist_name}
        {day ? (
          <span className="text-sm font-normal text-slate-400">
            {" "}
            · prices at the close of {fmtDayToronto(day, "long")}
          </span>
        ) : null}
      </h2>
      {briefing.headline && (
        <p className="mt-2 text-sm leading-relaxed text-slate-300">
          {briefing.headline}
        </p>
      )}
      <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
        {cards.map((c) => (
          <CompanyCard
            key={c.company_id}
            company={c}
            askHint={false}
            windowDays={briefing.window_days}
            sessionDate={briefing.session_date}
          />
        ))}
      </div>
      <p className="mt-4 text-sm text-slate-400">
        Yours follows the companies you watch.{" "}
        <Link
          href="/companies"
          className="font-medium text-gold-400 hover:underline"
        >
          Pick them from the company database
        </Link>{" "}
        or sign in and choose by metal on your dashboard.
      </p>
    </section>
  );
}
