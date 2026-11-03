"use client";

import Link from "next/link";
import {
  AVAILABLE_COUNT,
  QUESTION_MAP,
  toolBySlug,
} from "@/app/investor-tools/tools";

/*
 * The two parts of the desktop Tools menu that read the investor-tools
 * registry: the tool count and the "Start from a question" column.
 * SiteHeader loads this module only when the menu is first opened
 * (next/dynamic), so the registry (~22 KB of descriptions, icons and
 * Socrates prompts) is no longer in the bundle of every page.
 */

/** Where the investor tools page lists every question with its tool. */
export const ALL_QUESTIONS_HREF = "/investor-tools#questions";

/* The first four of the investor tools' search-intent questions, each
   linked to the tool that answers it, for a reader who knows what they
   want to know but not which screener does it. Taken from QUESTION_MAP
   rather than typed here, so its order and wording stay the tools page's. */
const MENU_QUESTIONS = QUESTION_MAP.slice(0, 4).map((q) => ({
  question: q.question,
  href: toolBySlug(q.slugs[0])?.href ?? ALL_QUESTIONS_HREF,
}));

/** "21 screeners & analyzers", from the registry. */
export function ToolCountDesc() {
  return <>{`${AVAILABLE_COUNT} screeners & analyzers`}</>;
}

export function MenuQuestions({
  onPick,
}: {
  /** A question link was followed: (href). */
  onPick: (href: string) => void;
}) {
  return (
    <>
      {MENU_QUESTIONS.map((q) => (
        <Link
          key={q.question}
          href={q.href}
          onClick={() => onPick(q.href)}
          className="block rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-gold-500/10 hover:text-gold-300 transition-colors"
        >
          {q.question}
        </Link>
      ))}
    </>
  );
}
