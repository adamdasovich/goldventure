"use client";

import { useEffect, useMemo, useState } from "react";
import {
  socratesAPI,
  type SocratesAgoraRow,
  type SocratesQuestionOfTheDay,
} from "@/lib/api";
import { APHORISMS, EXAMPLE_PROMPTS, pickOne } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

interface SocratesEmptyStateProps {
  onAsk: (question: string) => void;
  /** The full page shows the question of the day and the Agora; the modal
   *  and the dock keep to the chips. */
  full?: boolean;
  /** Company scope, if any: the chips become company questions. */
  companyName?: string | null;
}

function companyPrompts(name: string) {
  return [
    {
      label: "Full dossier",
      prompt: `Give me the dossier on ${name}: projects, resource, cash, financings, insider trades and latest news.`,
    },
    {
      label: "Latest releases",
      prompt: `What has ${name} announced in its last five press releases?`,
    },
    {
      label: "How it is funded",
      prompt: `How has ${name} been funding itself, and on what terms?`,
    },
    {
      label: "Insider buying",
      prompt: `Have ${name}'s insiders been buying or selling?`,
    },
    {
      label: "Resource over time",
      prompt: `Has ${name}'s resource grown over time, and in which category?`,
    },
    {
      label: "Technical report",
      prompt: `What does ${name}'s most recent technical report assume?`,
    },
    {
      label: "Against its index",
      prompt: `How has ${name} done against its JMI index?`,
    },
  ];
}

function ago(iso: string) {
  const d = new Date(iso);
  const mins = Math.max(1, Math.round((Date.now() - d.getTime()) / 60_000));
  if (mins < 60) return `${mins}m ago`;
  const h = Math.round(mins / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

/**
 * The page before the first question: an aphorism, the question Socrates
 * poses today, example chips, and the Agora (what others asked, anonymised).
 */
export default function SocratesEmptyState({
  onAsk,
  full = false,
  companyName,
}: SocratesEmptyStateProps) {
  // Picked once per mount; the dependency-free memo is the point.
  const aphorism = useMemo(() => pickOne(APHORISMS), []);
  const [qotd, setQotd] = useState<SocratesQuestionOfTheDay | null>(null);
  const [agora, setAgora] = useState<SocratesAgoraRow[]>([]);

  useEffect(() => {
    if (!full) return;
    let cancelled = false;
    socratesAPI
      .questionOfTheDay()
      .then((q) => {
        if (!cancelled && q?.question) setQotd(q);
      })
      .catch(() => {});
    socratesAPI
      .agora()
      .then((r) => {
        if (!cancelled) setAgora(r.results ?? []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [full]);

  const chips = companyName ? companyPrompts(companyName) : EXAMPLE_PROMPTS;

  return (
    <div className="flex min-h-full flex-col items-center justify-center gap-6 py-6 text-center">
      <p className="max-w-md font-display text-lg italic leading-snug text-gold-300/90 text-balance">
        &ldquo;{aphorism}&rdquo;
      </p>

      {full && qotd?.question && (
        <button
          type="button"
          onClick={() => {
            trackSocrates("qotd", { company: qotd.company?.name });
            onAsk(qotd.question!);
          }}
          className="group w-full max-w-xl rounded-2xl border border-gold-500/40 bg-gold-500/5 px-5 py-4 text-left transition-colors hover:bg-gold-500/10"
        >
          <span className="block font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Socrates asks today
          </span>
          <span className="mt-1 block text-base font-medium text-slate-100 group-hover:text-white">
            {qotd.question}
          </span>
          {qotd.release && (
            <span className="mt-1.5 block truncate text-xs text-slate-500">
              Prompted by: {qotd.release.title}
              {qotd.release.date ? ` · ${qotd.release.date}` : ""}
            </span>
          )}
          <span className="mt-2 block text-xs text-gold-400">
            Click to see what he found →
          </span>
        </button>
      )}

      <div className="w-full max-w-2xl">
        <p className="mb-2 text-xs uppercase tracking-[0.14em] text-slate-500">
          {companyName ? `Ask about ${companyName}` : "Or try one of these"}
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          {chips.map((c) => (
            <button
              key={c.label}
              type="button"
              title={c.prompt}
              onClick={() => onAsk(c.prompt)}
              className="inline-flex min-h-11 items-center rounded-full border border-slate-700/50 bg-slate-800/60 px-4 py-2.5 text-sm text-slate-300 transition-all hover:border-gold-500/30 hover:bg-gold-500/10 hover:text-gold-400"
            >
              {c.label}
            </button>
          ))}
        </div>
      </div>

      {full && agora.length > 0 && (
        <div className="w-full max-w-2xl text-left">
          <p className="mb-2 text-center text-xs uppercase tracking-[0.14em] text-slate-500">
            The Agora · what others asked
          </p>
          <ul className="divide-y divide-slate-800/80 rounded-xl border border-slate-800">
            {agora.slice(0, 8).map((row, i) => (
              <li key={`${row.asked_at}-${i}`}>
                <button
                  type="button"
                  onClick={() => {
                    trackSocrates("agora_pick");
                    onAsk(row.question);
                  }}
                  className="flex w-full items-baseline justify-between gap-3 px-3 py-2 text-left text-sm text-slate-300 transition-colors hover:bg-slate-800/60 hover:text-gold-300"
                >
                  <span className="min-w-0 flex-1 truncate">
                    {row.question}
                  </span>
                  <span className="shrink-0 text-[11px] text-slate-600">
                    {row.company ? `${row.company} · ` : ""}
                    {ago(row.asked_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-1.5 text-center text-[11px] text-slate-600">
            Questions only, never who asked. Any dialogue can be kept out of the
            Agora from its menu.
          </p>
        </div>
      )}
    </div>
  );
}
