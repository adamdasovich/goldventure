"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import AnswerExcerpt, {
  type AnswerExcerptData,
} from "@/components/socrates/AnswerExcerpt";
import { socratesAPI } from "@/lib/api";

const SHOWN = 3;

/**
 * "Answers about {company}" on the profile's Overview tab (2026-11-27, item
 * 14 of the engagement plan): published answers about this company, its own
 * or the one its question names. Before, the count showed only inside the
 * pop-up's panel.
 *
 * `initial` comes from the server, so crawlers get the links; the list is
 * asked for again here because the profile is cached for an hour, and an
 * answer the editor took down must leave at once (the answers library does
 * the same, app/ask-socrates/answers).
 */
export default function CompanyAnswers({
  companyId,
  companyName,
  initial,
}: {
  companyId: number;
  companyName: string;
  initial: AnswerExcerptData[];
}) {
  const [answers, setAnswers] = useState<AnswerExcerptData[]>(initial);

  useEffect(() => {
    let live = true;
    socratesAPI
      .publicList(companyId)
      .then((r) => {
        if (!live) return;
        setAnswers(
          (r.results ?? []).map((row) => ({
            slug: row.slug,
            title: row.title,
            excerpt: row.excerpt,
            asked_at: row.asked_at,
          })),
        );
      })
      .catch(() => {
        // Keep what the server sent.
      });
    return () => {
      live = false;
    };
  }, [companyId]);

  if (answers.length === 0) return null;
  return (
    <section aria-labelledby="company-answers-heading" className="mb-8">
      <h2
        id="company-answers-heading"
        className="mb-3 text-2xl font-bold text-gold-400"
      >
        Answers about {companyName}
      </h2>
      <div className="space-y-3">
        {answers.slice(0, SHOWN).map((a) => (
          <AnswerExcerpt key={a.slug} answer={a} via="profile_answers" />
        ))}
      </div>
      {answers.length > SHOWN && (
        <Link
          href={`/ask-socrates/answers?company=${companyId}`}
          className="mt-3 inline-block text-sm text-gold-400 hover:underline"
        >
          All {answers.length} answers about {companyName} →
        </Link>
      )}
    </section>
  );
}
