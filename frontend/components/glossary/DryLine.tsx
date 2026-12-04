/**
 * A glossary term's dry sentence (2026-12-04, the Socrates Personality
 * Layer doc, section 5): printed set apart from the definition, under a
 * small label, so a reader can tell the definition from the aside. Nothing
 * for a term without one (lib/glossaryTermExtras.ts `dryLine`).
 */
export default function DryLine({ text }: { text?: string }) {
  if (!text) return null;
  return (
    <p
      data-testid="glossary-dry-line"
      className="mt-3 border-l-2 border-gold-500/40 pl-3 text-sm italic leading-relaxed text-slate-400"
    >
      <span className="mr-2 text-xs font-semibold uppercase not-italic tracking-wider text-slate-500">
        Socrates adds
      </span>
      {text}
    </p>
  );
}
