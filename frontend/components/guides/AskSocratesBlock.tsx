"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useAssistant } from "@/contexts/AssistantContext";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import GuideFeedSlot from "@/components/ab/GuideFeedSlot";

export interface GuidePrompt {
  /** What the chip says. */
  label: string;
  /** The question Socrates is sent. Written for the consolidated tools:
   *  one company's dossier, the screener, a named person, a release. */
  prompt: string;
}

interface AskSocratesBlockProps {
  /** The guide's slug, for the GA4 event. */
  guide: string;
  prompts: GuidePrompt[];
  heading?: string;
  /** One sentence bridging the guide's idea to the questions. */
  intro?: string;
  /** The compact form repeats the chips at the end of a guide. */
  compact?: boolean;
  /** A published answer on the guide's subject, shown above the chips in
   *  the full form (a `GuideAnswer`, rendered on the server: this block is a
   *  client component). Since 2026-11-27, item 14 of the engagement plan. */
  answer?: ReactNode;
  /** The guide's record as three rows with a question each (a
   *  `GuideFeed`, rendered on the server): arm B of the guides' A/B test
   *  (lib/experiments.ts, guide1), shown by GuideFeedSlot to arm B only. A
   *  guide that passes one takes part in the test. Full form only. */
  feed?: ReactNode;
}

/**
 * The bridge from a guide to Ask Socrates.
 *
 * The guides are where search sends readers (88 of the site's 329 organic
 * clicks in the 36 days to 2026-10-15), and not one of them mentioned
 * Socrates: the reader's only exits were links to other guides, and most
 * left. Each chip opens the site-wide modal with a question already sent,
 * so the first thing a reader sees is Socrates reading, not an empty box.
 * A reader without an account meets the sign-in card after their question
 * is on screen, which is the gate registration needs.
 *
 * Client component because it opens the modal; the link to the full page
 * is a real anchor so the HTML still carries it.
 */
export function AskSocratesBlock({
  guide,
  prompts,
  heading,
  intro,
  compact = false,
  answer,
  feed,
}: AskSocratesBlockProps) {
  const { open, warm } = useAssistant();

  const ask = (p: GuidePrompt) => {
    trackSocrates("guide_prompt", { guide, label: p.label });
    open(p.prompt, "guide_chip");
  };

  // The block's two plain links to the full page sent no event until
  // 2026-11-26, so a guide reader who took one was invisible in GA4.
  const openPage = () =>
    trackSocrates("open", { surface: "guide", via: "guide_link", guide });

  if (compact) {
    return (
      <aside
        aria-label="Ask Socrates"
        className="my-10 rounded-lg border border-slate-700 bg-slate-800/40 p-5"
        onPointerEnter={warm}
        onTouchStart={warm}
        onFocus={warm}
      >
        <p className="mb-3 text-sm text-slate-300">
          <span className="font-semibold text-gold-400">
            {heading ?? "Still have a question?"}
          </span>{" "}
          Put it to Socrates. He reads the filings and releases of every company
          here, and cites what he finds.
        </p>
        <div className="flex flex-wrap gap-2">
          {prompts.map((p) => (
            <button
              key={p.label}
              type="button"
              data-ab-goal=""
              onClick={() => ask(p)}
              className="inline-flex min-h-11 items-center rounded-full border border-slate-600 px-4 py-2 text-sm text-slate-200 transition-colors hover:border-gold-500/60 hover:text-gold-300"
            >
              {p.label}
            </button>
          ))}
          <Link
            href={ASK_SOCRATES_PATH}
            onClick={openPage}
            className="inline-flex min-h-11 items-center px-2 text-sm text-slate-400 transition-colors hover:text-gold-300"
          >
            Ask your own &rarr;
          </Link>
        </div>
      </aside>
    );
  }

  return (
    <aside
      aria-labelledby="ask-socrates-heading"
      className="my-12 rounded-lg border border-gold-500/30 border-l-4 border-l-gold-500 bg-slate-800/60 p-6 sm:p-7"
      /* Before a chip is pressed: what the account card shows
         (lib/accountCardData). */
      onPointerEnter={warm}
      onTouchStart={warm}
      onFocus={warm}
    >
      <p className="mb-2 text-xs font-semibold uppercase tracking-widest text-gold-400/80">
        Try it on a real company
      </p>
      <h2
        id="ask-socrates-heading"
        className="mb-3 text-xl font-bold text-gold-400 sm:text-2xl"
      >
        {heading ?? "Ask Socrates about this"}
      </h2>
      <p className="mb-5 max-w-2xl leading-relaxed text-slate-300">
        {intro ??
          "Ask Socrates is the site's research assistant. Ask about any junior miner and he answers from the releases, filings and insider reports, with his sources listed. Pick a question or write your own."}
      </p>
      {answer}
      {feed && <GuideFeedSlot>{feed}</GuideFeedSlot>}
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap">
        {prompts.map((p, i) => (
          <button
            key={p.label}
            type="button"
            data-ab-goal=""
            onClick={() => ask(p)}
            className={
              i === 0
                ? "inline-flex min-h-11 items-center justify-center rounded-lg bg-gold-500 px-5 py-3 text-left font-semibold text-slate-900 transition-colors hover:bg-gold-400 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-400!"
                : "inline-flex min-h-11 items-center justify-center rounded-lg border border-slate-600 px-5 py-3 text-left font-semibold text-slate-200 transition-colors hover:border-gold-500/60 hover:text-gold-300 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-gold-400!"
            }
          >
            {p.label}
          </button>
        ))}
      </div>
      <p className="mt-4 text-sm text-slate-400">
        Free account, three questions a day. An answer usually takes 10 to 40
        seconds: he reads before he speaks.{" "}
        <Link
          href={ASK_SOCRATES_PATH}
          onClick={openPage}
          className="text-gold-400 hover:underline"
        >
          Open Ask Socrates
        </Link>
      </p>
    </aside>
  );
}

export default AskSocratesBlock;
