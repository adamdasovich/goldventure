import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { fmtRecordDate, RECORD_NAME } from "@/lib/releaseRecord";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

export const revalidate = 60;

export const metadata: Metadata = {
  title: {
    absolute: `${RECORD_NAME}: Junior Mining Releases Beside the Record`,
  },
  description:
    "Junior mining news releases, their claims quoted word for word beside the figures on file, each with its source. Published one at a time by the editor.",
  alternates: { canonical: `${BASE}/release-record` },
};

interface Row {
  release_id: number;
  company: string;
  title: string;
  date: string;
  published_at: string | null;
}

export default async function ReleaseRecordIndexPage() {
  let rows: Row[] = [];
  try {
    const res = await fetch(`${API_BASE_URL}/release-record/`, {
      next: { revalidate: 60 },
    });
    if (res.ok) rows = ((await res.json()) as { results: Row[] }).results;
  } catch {
    rows = [];
  }
  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <h1 className="font-display text-3xl font-semibold italic tracking-tight text-gold-400">
          {RECORD_NAME}
        </h1>
        <p className="mt-2 text-sm text-slate-400">
          Each card quotes a release&apos;s claims word for word and sets the
          figures on file beside them. The editor publishes them one at a time.
        </p>
        {rows.length === 0 ? (
          <div className="mt-6 rounded-2xl border border-dashed border-gold-500/30 px-6 py-10 text-center text-slate-400">
            No card is published yet.
          </div>
        ) : (
          <ul className="mt-6 divide-y divide-slate-800 rounded-2xl border border-slate-700/60 bg-slate-900/60">
            {rows.map((r) => (
              <li key={r.release_id}>
                <Link
                  href={`/release-record/${r.release_id}`}
                  className="block min-h-11 px-4 py-2 text-sm hover:bg-slate-800/60"
                >
                  <span className="font-medium text-slate-200">
                    {r.company}
                  </span>{" "}
                  <span className="font-mono text-xs text-slate-500">
                    {fmtRecordDate(r.date)}
                  </span>
                  <span className="mt-0.5 block text-slate-400">{r.title}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </main>
    </div>
  );
}
