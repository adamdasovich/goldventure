import AnswerExcerpt from "@/components/socrates/AnswerExcerpt";
import { fetchPublicAnswer } from "@/lib/publicAnswers";

/**
 * A published Socrates answer on a guide's subject, for the guide's Ask
 * Socrates block (`answer` prop). Rendered on the server, so the question and
 * the opening of the answer are in the guide's HTML: guides bring most of the
 * site's search clicks, and 6 of 220 guide visitors pressed Ask in the 28
 * days to 2026-11-25. Nothing when the answer is no longer public.
 *
 * Which answer goes on which guide is chosen by slug in the guide itself,
 * from the answers the editor published (2026-11-27, item 14 of the
 * engagement plan).
 */
export default async function GuideAnswer({ slug }: { slug: string }) {
  const answer = await fetchPublicAnswer(slug);
  if (!answer) return null;
  // The "Ask your own" line lives here, not in the block, so a guide whose
  // answer was taken down shows the block as it was before.
  return (
    <div className="mb-5">
      <p className="mb-2 text-sm font-semibold text-slate-200">
        One he has answered:
      </p>
      <AnswerExcerpt answer={answer} via="guide_answer" />
      <p className="mt-5 text-sm font-semibold text-slate-200">Ask your own:</p>
    </div>
  );
}
