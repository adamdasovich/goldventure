"use client";

/**
 * The rows behind each figure of a published Phrase of the Week, one closed
 * section a figure (id "rows-<key>", what the figures link to). A section's
 * rows are fetched when it opens, or at once when the address names it: the
 * Snapshot's email and the post on X link a figure's anchor.
 */
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/lib/api";
import { trackPhraseRows } from "@/lib/analytics";
import { verdictLabel, type PhraseRow } from "@/lib/phraseWeek";

interface FigureRef {
  key: string;
  display: string;
  rows: number;
  /** What the figure's rows are, for the section's heading. */
  sentence: string;
}

export default function PhraseRows({
  week,
  figures,
}: {
  week: string;
  figures: FigureRef[];
}) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [rows, setRows] = useState<Record<string, PhraseRow[] | "error">>({});

  const load = useCallback(
    (key: string) => {
      if (rows[key] && rows[key] !== "error") return;
      apiFetch<{ rows: PhraseRow[] }>(
        `/phrase-of-the-week/${week}/rows/${encodeURIComponent(key)}/`,
        { anonymous: true },
      )
        .then((d) => setRows((r) => ({ ...r, [key]: d.rows })))
        .catch(() => setRows((r) => ({ ...r, [key]: "error" })));
    },
    [rows, week],
  );

  // A figure named by the address opens with the page.
  useEffect(() => {
    const m = /^#rows-(\w+)$/.exec(window.location.hash);
    if (!m || !figures.some((f) => f.key === m[1])) return;
    const key = m[1];
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the hash is read once, after mount
    setOpen((o) => ({ ...o, [key]: true }));
    load(key);
    document.getElementById(`rows-${key}`)?.scrollIntoView({ block: "start" });
    // Only on mount: later hash changes come through the figure links' clicks.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A figure link clicked on this page opens its section too.
  useEffect(() => {
    const onHash = () => {
      const m = /^#rows-(\w+)$/.exec(window.location.hash);
      if (!m) return;
      setOpen((o) => ({ ...o, [m[1]]: true }));
      load(m[1]);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [load]);

  return (
    <section className="mt-8" aria-labelledby="phrase-rows-heading">
      <h2
        id="phrase-rows-heading"
        className="font-display text-lg font-semibold text-gold-400"
      >
        The rows behind each figure
      </h2>
      <p className="mt-1 text-sm text-slate-400">
        Each figure is a saved query, run again when the entry was published.
        The rows are as they stood then.
      </p>
      <div className="mt-3 space-y-2">
        {figures.map((f) => {
          const isOpen = !!open[f.key];
          const list = rows[f.key];
          return (
            <details
              key={f.key}
              id={`rows-${f.key}`}
              open={isOpen}
              onToggle={(e) => {
                const now = (e.currentTarget as HTMLDetailsElement).open;
                setOpen((o) => ({ ...o, [f.key]: now }));
                if (now) {
                  load(f.key);
                  trackPhraseRows(f.key);
                }
              }}
              className="scroll-mt-24 rounded-xl border border-slate-700/60 bg-slate-900/60"
            >
              <summary className="flex min-h-11 cursor-pointer flex-wrap items-baseline gap-x-2 px-4 py-2 text-sm text-slate-200">
                <span className="font-semibold text-gold-300">{f.display}</span>
                <span className="text-slate-300">{f.sentence}</span>
                <span className="text-slate-500">
                  · {f.rows} {f.rows === 1 ? "row" : "rows"}
                </span>
              </summary>
              <div className="border-t border-slate-700/60 px-4 py-3">
                {list === undefined && isOpen && (
                  <p className="text-sm text-slate-400">Loading the rows…</p>
                )}
                {list === "error" && (
                  <p className="text-sm text-amber-300">
                    The rows did not load. Close and open the section to try
                    again.
                  </p>
                )}
                {Array.isArray(list) && (
                  <ul className="divide-y divide-slate-800">
                    {list.map((r) => (
                      <li key={`${r.kind}-${r.id}`} className="py-2 text-sm">
                        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                          <span className="font-mono text-xs text-slate-500">
                            {r.date}
                          </span>
                          <Link
                            href={`/companies/${r.company_id}`}
                            className="font-medium text-slate-200 hover:text-gold-300"
                          >
                            {r.company}
                          </Link>
                          {verdictLabel(r.verdict) && (
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[11px] uppercase tracking-wide text-slate-300">
                              {verdictLabel(r.verdict)}
                            </span>
                          )}
                        </div>
                        {(r.detail || r.sentence) && (
                          <p className="mt-0.5 text-slate-300">
                            {r.sentence ? `“${r.sentence}”` : r.detail}
                          </p>
                        )}
                        {r.title && r.url && (
                          <a
                            href={r.url}
                            target="_blank"
                            rel="noopener noreferrer nofollow"
                            className="mt-0.5 block break-words text-xs text-slate-400 underline underline-offset-2 hover:text-gold-300"
                          >
                            {r.title}
                          </a>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}
