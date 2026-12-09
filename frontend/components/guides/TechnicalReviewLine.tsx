import { technicalReviewLine } from "@/lib/technicalReview";

/** "Technical review: a professional geologist (P.Geo.), {date}" in a
 *  guide's date row, for a guide in lib/technicalReview.ts; nothing for
 *  any other. */
export default function TechnicalReviewLine({ path }: { path: string }) {
  const line = technicalReviewLine(path);
  if (!line) return null;
  return <span data-testid="technical-review">{line}</span>;
}
