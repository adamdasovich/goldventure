/**
 * Published Socrates answers, read on the server for the pages that place
 * them (2026-11-27, item 14 of the engagement plan): the guides, the company
 * profile and the /ask-socrates introduction.
 *
 * A failure is an empty result, never a broken page. The cache time is
 * how long an answer the editor took down can still be shown: Next 16 keeps
 * path invalidations in one pm2 instance's memory, so the answer page itself
 * relies on a 60 s ISR (app/ask-socrates/q/[slug]/page.tsx).
 */
import type { AnswerExcerptData } from "@/components/socrates/AnswerExcerpt";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** Five minutes: a guide or the /ask-socrates introduction stops showing an
 *  answer taken down within that time of the next visit. */
export const PLACED_ANSWER_REVALIDATE = 300;

interface PublicRow extends AnswerExcerptData {
  company_ids?: number[];
}

/** One published answer by its slug, or null when it is not public. */
export async function fetchPublicAnswer(
  slug: string,
  revalidate = PLACED_ANSWER_REVALIDATE,
): Promise<AnswerExcerptData | null> {
  try {
    const res = await fetch(
      `${API_BASE_URL}/socrates/public/${encodeURIComponent(slug)}/`,
      { next: { revalidate } },
    );
    if (!res.ok) return null;
    const d = (await res.json()) as PublicRow;
    return {
      slug: d.slug,
      title: d.title,
      excerpt: d.excerpt,
      asked_at: d.asked_at,
    };
  } catch {
    return null;
  }
}

/** Published answers, newest question first; with `companyId`, those about
 *  that company (its own, or the one its question names). */
export async function fetchPublicAnswers(
  companyId?: number,
  revalidate = PLACED_ANSWER_REVALIDATE,
): Promise<AnswerExcerptData[]> {
  try {
    const q = companyId ? `?company=${companyId}` : "";
    const res = await fetch(`${API_BASE_URL}/socrates/public/${q}`, {
      next: { revalidate },
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { results?: PublicRow[] };
    return (data.results ?? []).map((r) => ({
      slug: r.slug,
      title: r.title,
      excerpt: r.excerpt,
      asked_at: r.asked_at,
      question: r.question,
    }));
  } catch {
    return [];
  }
}
