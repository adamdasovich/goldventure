import Link from "next/link";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { projectHref, type CompanyReport } from "@/lib/companyExtrasApi";

/**
 * "Reports on file": every technical report the GPU pipeline has processed
 * for the company (GET /api/companies/<id>/reports/), newest first.
 *
 * The header's "Technical Reports" link scrolls here (it replaced the link
 * to the latest scraped PDF on 2026-11-19). These are the reports Socrates
 * can search, which is why each row offers a question about it.
 */

function fmtDate(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export default function ReportsOnFile({
  reports,
  company,
}: {
  reports: CompanyReport[];
  company: { id: number; name: string; slug?: string | null };
}) {
  if (!reports.length) return null;
  return (
    <section
      id="reports-on-file"
      aria-labelledby="reports-on-file-heading"
      className="scroll-mt-20 lg:scroll-mt-28"
    >
      <h2
        id="reports-on-file-heading"
        className="text-2xl font-bold text-gold-400 mb-4"
      >
        Reports on file
      </h2>
      <p className="text-slate-400 text-sm mb-4">
        {reports.length} technical report{reports.length === 1 ? "" : "s"} for{" "}
        {company.name}, processed so Ask Socrates can search them. Links open
        the PDF on the company&rsquo;s site.
      </p>
      <ul className="divide-y divide-slate-800 border-y border-slate-800">
        {reports.map((r) => (
          <li
            key={r.id}
            className="py-3 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-6"
          >
            <div className="min-w-0">
              {/* A link only to an absolute URL, as on the project page: a
                  scraped site-relative path resolves to this site and 404s. */}
              {/^https?:\/\//i.test(r.url || "") ? (
                <a
                  href={r.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-slate-200 hover:text-gold-400 leading-snug break-words"
                >
                  {r.title}
                </a>
              ) : (
                <span className="text-slate-200 leading-snug break-words">
                  {r.title}
                </span>
              )}
              <div className="mt-1 flex flex-wrap gap-x-2 text-xs text-slate-500">
                <span>{r.document_type_label}</span>
                {r.document_date && (
                  <>
                    <span aria-hidden="true">·</span>
                    <time dateTime={r.document_date}>
                      {fmtDate(r.document_date)}
                    </time>
                  </>
                )}
                {r.project && (
                  <>
                    <span aria-hidden="true">·</span>
                    <Link
                      href={projectHref(company, r.project.id)}
                      className="text-gold-400/90 hover:text-gold-300 hover:underline"
                    >
                      {r.project.name}
                    </Link>
                  </>
                )}
              </div>
            </div>
            <AskSocratesLink
              question={`What does ${r.title} assume?`}
              companyId={company.id}
              companyName={company.name}
              via="report_row"
              className="self-start shrink-0"
            />
          </li>
        ))}
      </ul>
    </section>
  );
}
