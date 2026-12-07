"use client";

import React from "react";
import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import {
  interestsPath,
  spaced,
  weekLabel,
  type InterestCompany,
  type Interests,
} from "@/lib/readerQuestionsApi";
import { LoadError, Panel, SameQuestions, Segmented, plural } from "./shared";
import { useAdminGet } from "./useAdminGet";

export const INTEREST_WINDOWS = [
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "365", label: "365 days" },
  { value: "all", label: "All" },
];

interface Props {
  days: string;
  onDays: (days: string) => void;
  /** The page's Reload button. */
  tick: number;
  /** The Questions tab, on this company and this window. */
  onCompanyQuestions: (company: InterestCompany, days: string) => void;
}

/** Questions a week for twelve weeks, oldest first: plain bars, no library. */
function WeekBars({ weeks }: { weeks: Interests["weeks"] }) {
  const most = Math.max(1, ...weeks.map((w) => w.questions));
  return (
    // Twelve bars need about 34rem; on a phone the box scrolls, not the page.
    <div className="overflow-x-auto pb-1">
      <ol className="flex min-w-[34rem] items-end gap-2">
        {weeks.map((w) => (
          <li
            key={w.week}
            className="flex min-w-0 flex-1 flex-col items-center gap-1"
            title={`Week of ${weekLabel(w.week)}: ${plural(w.questions, "question")} from ${plural(w.readers, "reader")}, ${w.typed} typed`}
          >
            <span className="text-xs tabular-nums text-slate-200">
              {w.questions}
            </span>
            <span className="sr-only">questions in the week of</span>
            <span
              className="flex h-28 w-full items-end border-b border-slate-600"
              aria-hidden="true"
            >
              <span
                className="w-full rounded-t bg-gold-500/70"
                style={{
                  height: w.questions
                    ? `${Math.max(3, (100 * w.questions) / most)}%`
                    : 0,
                }}
              />
            </span>
            <span className="whitespace-nowrap text-[11px] text-slate-400">
              {weekLabel(w.week)}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

/**
 * Tab 2: what readers ask about. Companies, the kinds of tool the answers
 * drew on, metals, roles, and the questions more than one reader asked.
 */
export function InterestsTab({
  days,
  onDays,
  tick,
  onCompanyQuestions,
}: Props) {
  const { data, error, loading, reload } = useAdminGet<Interests>(
    interestsPath(days),
    tick,
  );

  return (
    <div className="space-y-6">
      <Segmented
        label="Window"
        value={days}
        options={INTEREST_WINDOWS}
        onChange={onDays}
      />

      {error && <LoadError error={error} onReload={reload} />}
      {loading && <p className="text-sm text-slate-400">Loading…</p>}

      {data && (
        <div className="space-y-6" aria-busy={loading}>
          <p className="break-words text-sm text-slate-300">
            {plural(data.questions, "question")} from {data.readers} of{" "}
            {plural(data.reader_accounts, "reader account")} ·{" "}
            {data.origin.typed ?? 0} typed · {data.about_a_company} about a
            company on file · {data.name_only} only a company&apos;s name or
            ticker · {plural(data.came_back, "reader")} asked on more than one
            day
          </p>

          <Panel
            title="Questions by week"
            hint="Twelve weeks, each starting on its Monday; the newest is the week still running. Only questions inside the window above are counted, so a 30-day window leaves the older weeks empty."
          >
            <WeekBars weeks={data.weeks} />
          </Panel>

          <Panel
            title="Companies readers ask about"
            hint="A question counts for a company when its dialogue is about that company or its words name it. The count under Questions opens them."
          >
            {data.companies.length === 0 ? (
              <p className="text-sm text-slate-400">
                No question in this window names a company on file.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[30rem] text-sm">
                  <thead>
                    <tr className="text-left text-xs uppercase text-slate-400">
                      <th className="py-1 pr-2 font-medium">Company</th>
                      <th className="py-1 pr-2 text-right font-medium">
                        Readers
                      </th>
                      <th className="py-1 pr-2 text-right font-medium">
                        Questions
                      </th>
                      <th className="py-1 pr-2 text-right font-medium">
                        Typed
                      </th>
                      <th className="py-1 text-right font-medium">Watchers</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.companies.map((c) => (
                      <tr key={c.id} className="border-t border-slate-700/60">
                        <td className="py-1 pr-2">
                          <Link
                            href={companyHref(c)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-gold-400 hover:text-gold-300"
                          >
                            {c.name}
                          </Link>
                          {c.ticker && (
                            <span className="ml-2 font-mono text-xs text-slate-500">
                              {c.ticker}
                            </span>
                          )}
                        </td>
                        <td className="py-1 pr-2 text-right tabular-nums">
                          {c.readers}
                        </td>
                        <td className="py-1 pr-2 text-right">
                          <button
                            type="button"
                            onClick={() => onCompanyQuestions(c, days)}
                            title={`Show the questions about ${c.name}`}
                            className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-end tabular-nums text-gold-400 underline underline-offset-2 hover:text-gold-300 sm:min-h-0 sm:min-w-0"
                          >
                            {c.questions}
                          </button>
                        </td>
                        <td className="py-1 pr-2 text-right tabular-nums">
                          {c.typed}
                        </td>
                        <td className="py-1 text-right tabular-nums">
                          {c.watchers}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <Panel
            title="What the answers drew on"
            hint="The kinds of tool the answers called, as a share of the questions. One answer can draw on several."
          >
            {data.topics.length === 0 ? (
              <p className="text-sm text-slate-400">No answer yet.</p>
            ) : (
              <ul className="space-y-2">
                {data.topics.map((t) => (
                  <li key={t.topic}>
                    <div className="flex items-baseline justify-between gap-3 text-sm">
                      <span className="min-w-0 break-words text-slate-200">
                        {t.topic}
                      </span>
                      <span className="shrink-0 tabular-nums text-slate-400">
                        {t.answers} · {t.share}%
                      </span>
                    </div>
                    <div
                      className="mt-1 h-1 rounded bg-slate-700/60"
                      aria-hidden="true"
                    >
                      <div
                        className="h-1 rounded bg-gold-500/70"
                        style={{
                          width: `${Math.max(0, Math.min(100, t.share))}%`,
                        }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <div className="grid gap-6 md:grid-cols-2">
            <Panel title="Metals named">
              {data.metals.length === 0 ? (
                <p className="text-sm text-slate-400">
                  No question names a metal.
                </p>
              ) : (
                <ul className="space-y-1 text-sm">
                  {data.metals.map((m) => (
                    <li
                      key={m.metal}
                      className="flex items-baseline justify-between gap-3"
                    >
                      <span className="min-w-0 break-words capitalize text-slate-200">
                        {m.metal}
                      </span>
                      <span className="shrink-0 tabular-nums text-slate-400">
                        {plural(m.questions, "question")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>

            <Panel title="By role">
              {data.roles.length === 0 ? (
                <p className="text-sm text-slate-400">No reader yet.</p>
              ) : (
                <ul className="space-y-1 text-sm">
                  {data.roles.map((r) => (
                    <li
                      key={r.role}
                      className="flex items-baseline justify-between gap-3"
                    >
                      <span className="min-w-0 break-words text-slate-200">
                        {spaced(r.role)}
                      </span>
                      <span className="shrink-0 tabular-nums text-slate-400">
                        {plural(r.readers, "reader")} ·{" "}
                        {plural(r.questions, "question")}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>

          <SameQuestions groups={data.groups} />
        </div>
      )}
    </div>
  );
}
