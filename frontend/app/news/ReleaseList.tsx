import Link from "next/link";
import WatchButton from "@/components/WatchButton";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import AssayBar from "@/components/news/AssayBar";
import { companyHref } from "@/lib/companyUrl";
import { tickerLine } from "@/lib/companySeo";
import type { FeedRelease } from "@/lib/newsFeed";
import { isHttpUrl } from "@/lib/newsReleases";

/**
 * The day-grouped release list shared by /news and /news/{commodity}, plus
 * the display helpers both pages use for their intro copy. Server component:
 * every headline and company link is in the HTML.
 */

export const TYPE_LABELS: Record<string, string> = {
  drill_results: "Drill results",
  financing: "Financing",
  resource_update: "Resource update",
  study_results: "Study results",
  corporate: "Corporate",
  acquisition: "Acquisition",
  management: "Management",
  other: "News",
};

// Named in the intro sentence in this order; "other" is never named.
const TYPE_PHRASES: [string, string][] = [
  ["drill_results", "drill result"],
  ["resource_update", "resource update"],
  ["study_results", "study result"],
  ["financing", "financing"],
  ["acquisition", "acquisition"],
  ["management", "management change"],
  ["corporate", "corporate update"],
];

export function fmtDate(iso?: string | null, opts?: { weekday?: boolean }) {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    ...(opts?.weekday ? { weekday: "long" } : {}),
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function typeCounts(releases: FeedRelease[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const r of releases) {
    const t = TYPE_LABELS[r.release_type] ? r.release_type : "other";
    counts[t] = (counts[t] || 0) + 1;
  }
  return counts;
}

/** "42 drill results, 12 financings and 9 corporate updates" */
export function typeSentence(releases: FeedRelease[]): string {
  const counts = typeCounts(releases);
  const parts = TYPE_PHRASES.filter(([t]) => counts[t]).map(([t, word]) => {
    const n = counts[t];
    return `${n} ${word}${n === 1 ? "" : "s"}`;
  });
  if (parts.length === 0) return "";
  if (parts.length === 1) return parts[0];
  return `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
}

export function groupByDay(releases: FeedRelease[]): [string, FeedRelease[]][] {
  const byDay = new Map<string, FeedRelease[]>();
  for (const r of releases) {
    const key = r.release_date || "undated";
    const bucket = byDay.get(key);
    if (bucket) bucket.push(r);
    else byDay.set(key, [r]);
  }
  return Array.from(byDay.entries());
}

export default function ReleaseList({ releases }: { releases: FeedRelease[] }) {
  const days = groupByDay(releases);
  if (days.length === 0) {
    return (
      <p className="text-slate-400">
        No press releases in this window yet. The feed is refreshed every
        morning from each company&rsquo;s website.
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-10">
      {days.map(([day, rows]) => (
        <section key={day} aria-labelledby={`d-${day}`}>
          <h2
            id={`d-${day}`}
            className="text-xl font-bold text-gold-400 mb-4 flex items-baseline gap-3"
          >
            {day === "undated" ? "Undated" : fmtDate(day, { weekday: true })}
            <span className="text-sm font-normal text-slate-500">
              {rows.length} release{rows.length === 1 ? "" : "s"}
            </span>
          </h2>
          <ol className="flex flex-col divide-y divide-slate-800 border-y border-slate-800">
            {rows.map((r) => {
              const ticker = tickerLine(r.company);
              const profile = companyHref(r.company);
              return (
                <li key={r.id} className="py-4">
                  <div className="text-sm text-slate-400 mb-1 flex flex-wrap items-center gap-x-2">
                    {/* Client islands in a server list: the star and the
                        Socrates chip hydrate, the headlines stay in the HTML.
                        The margins keep the 36px star from heightening the
                        line. */}
                    <WatchButton
                      companyId={r.company.id}
                      companyName={r.company.name}
                      surface="news"
                      variant="star"
                      className="-my-2 -ml-2 -mr-1"
                    />
                    <Link
                      href={profile}
                      className="text-slate-300 hover:text-gold-400 font-medium"
                    >
                      {r.company.name}
                    </Link>
                    {ticker && (
                      <span className="font-mono text-xs text-slate-500">
                        {ticker}
                      </span>
                    )}
                    <span
                      className={`text-[11px] uppercase tracking-wide px-2 py-0.5 rounded border ${
                        r.is_material || r.release_type === "financing"
                          ? "border-gold-500/40 text-gold-300"
                          : "border-slate-700 text-slate-400"
                      }`}
                    >
                      {TYPE_LABELS[r.release_type] || TYPE_LABELS.other}
                    </span>
                  </div>
                  <h3 className="text-slate-200 leading-snug font-medium">
                    {isHttpUrl(r.url) ? (
                      <a
                        href={r.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="hover:text-gold-400"
                      >
                        {r.title}
                      </a>
                    ) : (
                      r.title
                    )}
                  </h3>
                  {r.summary ? (
                    <p className="text-slate-300 text-sm mt-1 leading-relaxed">
                      {r.summary}
                    </p>
                  ) : r.excerpt ? (
                    <p className="text-slate-400 text-sm mt-1 leading-relaxed">
                      {r.excerpt}
                    </p>
                  ) : null}
                  <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
                    {/* The question lands on /ask-socrates with no row
                        beside it, so it names the release it means. */}
                    <AskSocratesLink
                      question={`What does this release add to what ${r.company.name} said before? The release: "${r.title}"${r.release_date ? ` (${fmtDate(r.release_date)})` : ""}.`}
                      companyId={r.company.id}
                      companyName={r.company.name}
                      via="news_row"
                    />
                    <AssayBar
                      releaseId={r.id}
                      title={r.title}
                      assay={r.assay}
                      surface="news"
                    />
                    <Link
                      href={`${profile}/news`}
                      className="text-slate-500 hover:text-gold-400"
                    >
                      All {r.company.name} releases &rarr;
                    </Link>
                  </div>
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </div>
  );
}
