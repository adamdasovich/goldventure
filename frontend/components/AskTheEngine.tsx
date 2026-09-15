"use client";

import { useAssistant } from "@/contexts/AssistantContext";

/**
 * Three preset questions that run the real assistant, so the platform page
 * shows the engine answering rather than describing it. Each button opens
 * the assistant drawer with the question already sent; the answer arrives
 * with the passages it was drawn from, which is the point being made.
 *
 * Questions are chosen to be answerable from data the library always has
 * (this week's releases, recent financings, a company with a deep archive)
 * rather than a fact that could go stale.
 */
const QUESTIONS = [
  "Which junior gold companies reported drill results this week, and what were the best intercepts?",
  "What private placements were announced in the last 30 days, and at what price per share?",
  "What has Canada Nickel announced in its last five press releases?",
];

export default function AskTheEngine() {
  const { open } = useAssistant();
  return (
    <div className="rounded-2xl border border-gold-500/30 bg-slate-800/40 p-5 sm:p-6">
      <p className="font-mono text-[11px] uppercase tracking-widest text-slate-500">
        See it work
      </p>
      <h3 className="mt-1 text-xl font-bold text-gold-400">
        Ask the engine a question
      </h3>
      <p className="mt-2 text-sm leading-relaxed text-slate-300">
        Every answer is built from the library and names the releases and
        reports it drew on. Try one of these, or ask your own. A free account
        is needed to ask; the assistant will prompt you.
      </p>
      <div className="mt-4 flex flex-col gap-2">
        {QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => open(q)}
            className="min-h-11 rounded-lg border border-slate-600 px-4 py-2.5 text-left text-sm text-slate-200 transition-colors hover:border-gold-500/50 hover:bg-gold-500/10"
          >
            {q}
          </button>
        ))}
      </div>
      <button
        type="button"
        onClick={() => open()}
        className="mt-3 min-h-11 text-sm font-medium text-gold-400 hover:text-gold-300"
      >
        Ask something else &rarr;
      </button>
    </div>
  );
}
