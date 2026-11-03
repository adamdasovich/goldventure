"use client";

import { useEffect, useMemo } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import type { SocratesPublicRow } from "@/lib/api";
import { ASK_SOCRATES_PATH, SOCRATES_ANSWERS_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

function fmtDate(iso: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

/**
 * The published answers, filterable by company. The filter is read from
 * the URL on the client so the page itself stays on ISR; the company dock
 * links here with ?company=<id>.
 */
export default function AnswersList({ rows }: { rows: SocratesPublicRow[] }) {
  const params = useSearchParams();
  const router = useRouter();
  const companyParam = params.get("company");
  const companyId = companyParam ? parseInt(companyParam, 10) : null;

  useEffect(() => {
    trackSocrates("answers_open", {
      surface: "library",
      ...(companyId ? { company_id: companyId } : {}),
    });
  }, [companyId]);

  /* The companies that have answers, most answered first, for the chips. */
  const companies = useMemo(() => {
    const counts = new Map<number, { id: number; name: string; n: number }>();
    for (const r of rows) {
      if (!r.company) continue;
      const c = counts.get(r.company.id) ?? {
        id: r.company.id,
        name: r.company.name,
        n: 0,
      };
      c.n += 1;
      counts.set(r.company.id, c);
    }
    return [...counts.values()].sort(
      (a, b) => b.n - a.n || a.name.localeCompare(b.name),
    );
  }, [rows]);

  const shown = companyId
    ? rows.filter((r) => r.company?.id === companyId)
    : rows;
  const activeName = companies.find((c) => c.id === companyId)?.name;

  if (rows.length === 0) {
    return (
      <div className="rounded-xl border border-slate-700/60 bg-slate-900/50 p-6 text-center">
        <p className="text-sm text-slate-300">No answers are published yet.</p>
        <Link
          href={ASK_SOCRATES_PATH}
          className="mt-2 inline-block text-sm text-gold-400 hover:text-gold-300"
        >
          Ask the first question →
        </Link>
      </div>
    );
  }

  return (
    <div>
      {companies.length > 1 && (
        <div
          className="mb-5 flex flex-wrap gap-2"
          aria-label="Filter by company"
        >
          <button
            type="button"
            onClick={() => router.replace(SOCRATES_ANSWERS_PATH)}
            aria-pressed={!companyId}
            className={`inline-flex min-h-9 items-center rounded-full border px-3 py-1 text-xs transition-colors ${
              !companyId
                ? "border-gold-500/60 bg-gold-500/10 text-gold-200"
                : "border-slate-700 text-slate-400 hover:border-gold-500/40 hover:text-gold-300"
            }`}
          >
            All ({rows.length})
          </button>
          {companies.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() =>
                router.replace(`${SOCRATES_ANSWERS_PATH}?company=${c.id}`)
              }
              aria-pressed={companyId === c.id}
              className={`inline-flex min-h-9 items-center rounded-full border px-3 py-1 text-xs transition-colors ${
                companyId === c.id
                  ? "border-gold-500/60 bg-gold-500/10 text-gold-200"
                  : "border-slate-700 text-slate-400 hover:border-gold-500/40 hover:text-gold-300"
              }`}
            >
              {c.name} ({c.n})
            </button>
          ))}
        </div>
      )}

      {companyId && shown.length === 0 ? (
        <p className="rounded-xl border border-slate-700/60 bg-slate-900/50 p-5 text-sm text-slate-300">
          No published answers about {activeName ?? "this company"} yet.{" "}
          <Link
            href={`${ASK_SOCRATES_PATH}?company=${companyId}`}
            className="text-gold-400 hover:text-gold-300"
          >
            Ask about it →
          </Link>
        </p>
      ) : (
        <ul className="divide-y divide-slate-800 overflow-hidden rounded-xl border border-slate-700/60 bg-slate-900/50">
          {shown.map((r) => (
            <li key={r.slug}>
              <Link
                href={`${ASK_SOCRATES_PATH}/q/${r.slug}`}
                onClick={() =>
                  trackSocrates("answer_click", {
                    slug: r.slug,
                    ...(r.company ? { company_id: r.company.id } : {}),
                  })
                }
                className="flex flex-col gap-1 px-4 py-3.5 transition-colors hover:bg-slate-800/60 sm:flex-row sm:items-baseline sm:justify-between sm:gap-4"
              >
                <span className="min-w-0 text-[15px] text-slate-100">
                  {r.title}
                </span>
                <span className="shrink-0 text-xs text-slate-500">
                  {r.company ? `${r.company.name} · ` : ""}
                  {fmtDate(r.published_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
