import { TERM_EXTRAS, hasTermPage } from "@/lib/glossaryTermExtras";

/**
 * The glossary's expanded term text as JSON, for the backend.
 *
 * TERM_EXTRAS stays the one place this text is written. Socrates reads the
 * glossary from the database, so `manage.py import_guides` fetches this file
 * after every deploy (and nightly) and copies each entry onto the matching
 * GlossaryTerm by anchor. `hasPage` is hasTermPage(): whether the term has a
 * page of its own at /glossary/<anchor>, so the assistant links the right one.
 *
 * Built once per deploy; the content is the same text the term pages show.
 */
export const dynamic = "force-static";

export function GET() {
  const terms = Object.fromEntries(
    Object.entries(TERM_EXTRAS).map(([anchor, extra]) => [
      anchor,
      { ...extra, hasPage: hasTermPage(anchor) },
    ]),
  );
  return Response.json({ terms });
}
