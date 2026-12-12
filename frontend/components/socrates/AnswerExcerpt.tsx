"use client";

import Link from "next/link";
import { trackSocrates } from "@/lib/analytics";
import { fmtDayToronto } from "@/lib/format";

export interface AnswerExcerptData {
  slug: string;
  title: string;
  excerpt?: string;
  asked_at?: string;
  /** The first question as asked (the public list's, since 2026-12-11). */
  question?: string;
}

/**
 * One published answer shown beyond its own page: the question, the day it
 * was asked, the opening of the answer and a link to the rest (2026-11-27,
 * item 14 of the engagement plan). Used by the guides' Ask Socrates block,
 * the company profile and the /ask-socrates introduction. The answers are
 * the editor's own picks on /admin/socrates-answers; this only places them.
 *
 * Client only for the click event: the markup is rendered on the server, so
 * the text and the link are in the page's HTML.
 */
export default function AnswerExcerpt({
  answer,
  via,
  headingLevel = "h3",
}: {
  answer: AnswerExcerptData;
  /** Where it was shown, for the `answer_click` event. */
  via: string;
  headingLevel?: "h3" | "h4";
}) {
  const href = `/ask-socrates/q/${answer.slug}`;
  const asked = fmtDayToronto(answer.asked_at, "long");
  const click = () => trackSocrates("answer_click", { slug: answer.slug, via });
  const Heading = headingLevel;
  return (
    <article className="min-w-0 break-words rounded-lg border border-slate-700 bg-slate-900/60 p-4">
      <Heading className="text-base font-semibold leading-snug text-slate-100">
        <Link href={href} onClick={click} className="hover:text-gold-300">
          {answer.title}
        </Link>
      </Heading>
      {asked && (
        <p className="mt-1 text-xs text-slate-500">
          Asked {asked}. Figures are as of that day.
        </p>
      )}
      {answer.excerpt && (
        <p className="mt-2 text-sm leading-relaxed text-slate-300">
          {answer.excerpt}
        </p>
      )}
      <Link
        href={href}
        onClick={click}
        className="mt-2 inline-flex min-h-11 md:min-h-6 lg:min-h-0 items-center text-sm font-medium text-gold-400 hover:underline"
      >
        Read the full answer →
      </Link>
    </article>
  );
}
