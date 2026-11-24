import Link from "next/link";
import type { SocratesPublicRow } from "@/lib/api";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { fmtDayToronto } from "@/lib/format";

/**
 * The published answers as links. No hooks, so the page renders it on the
 * server as the list's Suspense fallback: AnswersList reads the ?company=
 * filter with useSearchParams, which leaves the static HTML to the
 * fallback, and until 2026-11-23 that was null, so crawlers and readers
 * without JavaScript got no link to any answer (the sitemap listed them).
 * AnswersList draws the same rows in the browser, with the filter.
 */
export default function AnswerRowList({
  rows,
  onPick,
}: {
  rows: SocratesPublicRow[];
  onPick?: (row: SocratesPublicRow) => void;
}) {
  return (
    <ul className="divide-y divide-slate-800 overflow-hidden rounded-xl border border-slate-700/60 bg-slate-900/50">
      {rows.map((r) => (
        <li key={r.slug}>
          <Link
            href={`${ASK_SOCRATES_PATH}/q/${r.slug}`}
            onClick={onPick ? () => onPick(r) : undefined}
            className="flex flex-col gap-1 px-4 py-3.5 transition-colors hover:bg-slate-800/60 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4"
          >
            <span className="min-w-0 text-[15px] text-slate-100">
              {r.title}
            </span>
            {/* When it was asked, not when it was published: the figures in
                an answer are as of the day it was given, and an answer can
                be published weeks later. Toronto's day, as the answer's own
                page prints it, so the server's render and the browser's
                agree. */}
            <span className="shrink-0 text-xs text-slate-500">
              {r.company ? `${r.company.name} · ` : ""}
              {r.asked_at
                ? `Asked ${fmtDayToronto(r.asked_at)}`
                : fmtDayToronto(r.published_at)}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
