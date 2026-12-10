import Link from "next/link";
import { isHttpUrl } from "@/lib/newsReleases";
import type { DrillResults } from "@/lib/companyExtrasApi";

/**
 * "Drill results on file" (2026-12-10, the SEO plan's "[company] drill
 * results" row: a profile section, not a new URL). The company's releases of
 * the past four years that report drill results, each with the interval of
 * the highest grade times width it states (GET
 * /api/companies/<id>/drill-results/, core/drill_results.py).
 *
 * Every word is the API's; this only draws it. Nothing is drawn without rows.
 * Server-rendered with the rest of CompanyProfileContent, so the intervals
 * are in the HTML a crawler reads.
 */
export default function DrillResultsOnFile({
  data,
}: {
  data: DrillResults | null;
}) {
  if (!data || !data.rows.length) return null;
  const guide = data.guide;
  return (
    <section
      id="drill-results"
      aria-labelledby="drill-results-heading"
      className="scroll-mt-20 lg:scroll-mt-28"
    >
      <h2
        id="drill-results-heading"
        className="text-2xl font-bold text-gold-400 mb-4"
      >
        {data.heading}
      </h2>
      {data.lead && <p className="text-slate-400 text-sm mb-4">{data.lead}</p>}
      <ul className="divide-y divide-slate-800 border-y border-slate-800">
        {data.rows.map((r) => (
          <li
            key={r.release_id}
            className="py-3 flex flex-col gap-1 sm:flex-row sm:items-start sm:justify-between sm:gap-6"
          >
            <div className="min-w-0">
              {isHttpUrl(r.url) ? (
                <a
                  href={r.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex min-h-11 md:min-h-6 lg:min-h-0 items-center text-slate-200 hover:text-gold-400 leading-snug"
                >
                  {r.title}
                </a>
              ) : (
                <span className="text-slate-200 leading-snug">{r.title}</span>
              )}
              <div className="text-slate-500 text-xs mt-0.5">{r.date_text}</div>
            </div>
            <div className="text-slate-100 font-medium tabular-nums shrink-0 sm:text-right sm:whitespace-nowrap">
              {r.interval}
            </div>
          </li>
        ))}
      </ul>
      {(data.note || guide) && (
        <p className="text-slate-400 text-sm mt-3">
          {data.note}
          {guide && (
            <>
              {data.note ? " " : ""}
              {guide.before}
              <Link href={guide.href} className="text-gold-400 hover:underline">
                {guide.text}
              </Link>
              {guide.after}
            </>
          )}
        </p>
      )}
    </section>
  );
}
