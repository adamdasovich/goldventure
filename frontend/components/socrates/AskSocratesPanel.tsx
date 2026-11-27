"use client";

import { useAssistant } from "@/contexts/AssistantContext";
import { trackSocrates } from "@/lib/analytics";

/**
 * Three preset questions that run Socrates, so the platform page shows him
 * answering rather than describing him. Each button opens the Ask Socrates
 * modal with the question already sent; the answer arrives with the
 * passages it was drawn from, which is the point being made.
 *
 * Questions are chosen to be answerable from data the library always has
 * (the past 7 days' releases, recent financings, a company with a deep
 * archive) rather than a fact that could go stale. "The past 7 days", not
 * "this week": asked on a Monday, "this week" has no releases in it yet.
 */
const QUESTIONS = [
  "Which junior gold companies reported drill results in the past 7 days, and what were the best intercepts?",
  "What private placements were announced in the last 30 days, and at what price per share?",
  "What has Canada Nickel announced in its last five press releases?",
];

export default function AskSocratesPanel() {
  const { open, warm } = useAssistant();
  return (
    <div
      className="rounded-2xl border border-gold-500/30 bg-slate-800/40 p-5 sm:p-6"
      /* Before a preset is pressed: what the account card shows
         (lib/accountCardData). */
      onPointerEnter={warm}
      onTouchStart={warm}
      onFocus={warm}
    >
      <p className="font-mono text-[11px] uppercase tracking-widest text-slate-500">
        See it work
      </p>
      <h3 className="mt-1 text-xl font-bold text-gold-400">
        Ask Socrates a question
      </h3>
      <p className="mt-2 text-sm leading-relaxed text-slate-300">
        Every answer is built from the library and names the releases and
        reports it drew on. Try one of these, or ask your own. A free account is
        needed to ask; Socrates will prompt you.
      </p>
      <div className="mt-4 flex flex-col gap-2">
        {QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => {
              // Until 2026-11-03 a preset fired no event of its own, so GA4
              // could not tell it from a question typed in the modal.
              trackSocrates("preset", { via: "platform" });
              open(q, "platform_preset");
            }}
            className="min-h-11 rounded-lg border border-slate-600 px-4 py-2.5 text-left text-sm text-slate-200 transition-colors hover:border-gold-500/50 hover:bg-gold-500/10"
          >
            {q}
          </button>
        ))}
      </div>
      <button
        type="button"
        onClick={() => open(undefined, "platform_panel")}
        className="mt-3 min-h-11 text-sm font-medium text-gold-400 hover:text-gold-300"
      >
        Ask something else &rarr;
      </button>
    </div>
  );
}
