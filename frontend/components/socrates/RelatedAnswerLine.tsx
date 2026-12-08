"use client";

import { useEffect } from "react";
import type { SocratesRelatedRow } from "@/lib/api";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

/**
 * "He has answered this: <title> (asked Nov 22)", one line under the
 * question box while its words match a published answer
 * (hooks/useRelatedAnswer.ts). A link and nothing more: it opens the
 * published page in a new tab, sends nothing and spends no question.
 *
 * One line at every width, in the type of the line under it: the pop-up and
 * a company's dock are short, and the box's block is taken out of the
 * answer's room. The title is what gives way (an ellipsis); the day does
 * not shrink.
 */

/* Shown once per answer and surface in a page load: the line comes and goes
   as the reader types, and each return is not another showing. */
const shown = new Set<string>();

/** "Nov 22" on Toronto's calendar, the platform's day (lib/format.ts
 *  fmtDayToronto says why); "" when the date cannot be read. */
function askedDay(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "America/Toronto",
  });
}

export default function RelatedAnswerLine({
  answer,
  surface,
}: {
  answer: SocratesRelatedRow;
  /** Where the conversation is (page, modal, dock), for analytics. */
  surface: string;
}) {
  useEffect(() => {
    const key = `${surface}:${answer.slug}`;
    if (shown.has(key)) return;
    shown.add(key);
    // The surface only: never the title or the words typed.
    trackSocrates("related_shown", { surface });
  }, [answer.slug, surface]);

  const asked = askedDay(answer.asked_at);
  return (
    <p
      data-testid="related-answer"
      className="mt-1.5 flex min-w-0 items-center gap-1 text-[11px] text-slate-500"
    >
      {/* The padding is taken back by the margin: a taller place to press,
          the same line. On a phone it reaches 44px (the suite's touch size)
          by growing downward only, over the plain-text quota line under it:
          upward it would lie over the bottom of the question box. */}
      <a
        href={`${ASK_SOCRATES_PATH}/q/${answer.slug}`}
        target="_blank"
        rel="noopener"
        title={answer.title}
        onClick={() => trackSocrates("related_click", { surface })}
        data-testid="related-answer-link"
        className="relative z-[1] -mt-1 -mb-6 min-w-0 truncate pt-1 pb-6 text-gold-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline sm:-mb-1 sm:pb-1"
      >
        He has answered this: {answer.title}
      </a>
      {asked && <span className="shrink-0">(asked {asked})</span>}
    </p>
  );
}
