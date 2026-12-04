"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { changeClass, fmtPct, indexesAPI, type Benchmark } from "@/lib/indexes";
import { badgeSnippet } from "@/lib/indexEmbed";
import EmbedSnippet from "@/components/indexes/EmbedSnippet";

/**
 * "Against its index": the company's price return beside its JMI index
 * over one, three and six months and since the base date. Renders nothing
 * for a company in no index. Under the table, the member badge for the
 * company's own site (2026-12-04; app/embed/member).
 */
export default function CompanyBenchmark({
  companyId,
  companyName,
}: {
  companyId: number;
  companyName: string;
}) {
  const [data, setData] = useState<Benchmark | null>(null);

  useEffect(() => {
    let cancelled = false;
    indexesAPI
      .benchmark(companyId)
      .then((r) => {
        if (!cancelled) setData(r.benchmark);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [companyId]);

  if (!data || data.windows.length === 0) return null;

  return (
    <section id="benchmark" className="mt-8">
      <h2 className="mb-1 text-2xl font-bold text-gold-400">
        Against its index
      </h2>
      <p className="mb-4 text-sm text-slate-400">
        Price return beside the{" "}
        <Link
          href={`/indexes/${data.index_code}`}
          className="text-gold-400 hover:underline"
        >
          {data.index_name}
        </Link>
        {data.small_sample ? ` (${data.members} members, equal-weighted)` : ""},
        to {data.as_of}.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full overflow-hidden rounded-lg border border-slate-700 text-sm">
          <thead>
            <tr className="bg-slate-800/60 text-slate-400">
              <th className="px-4 py-2.5 text-left font-medium">Window</th>
              <th className="px-4 py-2.5 text-right font-medium">Company</th>
              <th className="px-4 py-2.5 text-right font-medium">Index</th>
              <th className="px-4 py-2.5 text-right font-medium">Difference</th>
            </tr>
          </thead>
          <tbody>
            {data.windows.map((w) => (
              <tr
                key={w.label}
                className="border-b border-slate-800 last:border-0"
              >
                <th
                  scope="row"
                  className="px-4 py-2.5 text-left font-medium text-slate-400"
                >
                  {w.label}{" "}
                  <span className="text-slate-500">from {w.from}</span>
                </th>
                <td
                  className={`px-4 py-2.5 text-right tabular-nums ${changeClass(w.company)}`}
                >
                  {fmtPct(w.company)}
                </td>
                <td
                  className={`px-4 py-2.5 text-right tabular-nums ${changeClass(w.index)}`}
                >
                  {fmtPct(w.index)}
                </td>
                <td
                  className={`px-4 py-2.5 text-right tabular-nums ${changeClass(w.company - w.index)}`}
                >
                  {fmtPct(w.company - w.index)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <EmbedSnippet
        kind="badge"
        target={String(companyId)}
        label={`Member badge for ${companyName}'s own site`}
        note={`${companyName} is in the ${data.index_name} by the index's published rules; nobody chooses or pays for membership, and it is not an endorsement. The badge links to the index and goes blank by itself if the company leaves it.`}
        image={`/embed/member/${companyId}`}
        width={240}
        height={80}
        snippet={badgeSnippet(
          companyId,
          companyName,
          data.index_code,
          data.index_name,
        )}
      />
    </section>
  );
}
