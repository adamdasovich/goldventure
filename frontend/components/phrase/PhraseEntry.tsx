/**
 * One Phrase of the Week entry, as published: the template's sentences with
 * each figure a link to its rows, the editor's fictional example under its
 * label, the closing line and any corrections. Server-safe (no hooks).
 *
 * `rowsHref` makes a figure's link: the entry page uses "#rows-<key>", the
 * Weekly Snapshot the entry page's address with that anchor.
 */
import type { PhraseEntryData } from "@/lib/phraseWeek";

export default function PhraseEntry({
  entry,
  rowsHref,
  tone = "dark",
  headingLevel = 2,
}: {
  entry: PhraseEntryData;
  rowsHref: (figure: string) => string;
  tone?: "dark" | "light";
  headingLevel?: 1 | 2;
}) {
  const dark = tone === "dark";
  const Heading = headingLevel === 1 ? "h1" : "h2";
  return (
    <article
      data-testid="phrase-entry"
      className={
        dark
          ? "rounded-2xl border border-gold-500/30 bg-slate-900/60 p-5 sm:p-6"
          : "rounded border border-amber-200 bg-white p-5"
      }
    >
      <Heading
        className={
          dark
            ? "font-display text-2xl font-semibold text-gold-400 sm:text-3xl"
            : "font-display text-xl font-bold text-slate-900"
        }
      >
        {entry.title}
      </Heading>
      <div
        className={`mt-3 space-y-3 text-base leading-relaxed ${dark ? "text-slate-200" : "text-slate-700"}`}
      >
        {entry.paragraphs.map((p, i) => (
          <p key={i}>
            {p.map((s, j) =>
              s.figure ? (
                <a
                  key={j}
                  href={rowsHref(s.figure)}
                  data-figure={s.figure}
                  className={`font-semibold underline decoration-dotted underline-offset-4 ${
                    dark
                      ? "text-gold-300 hover:text-gold-200"
                      : "text-amber-800 hover:text-amber-900"
                  }`}
                  title="The rows behind this figure"
                >
                  {s.text}
                </a>
              ) : (
                <span key={j}>{s.text}</span>
              ),
            )}
          </p>
        ))}
        {entry.example && (
          <p>
            <em className={dark ? "text-slate-400" : "text-slate-500"}>
              {entry.example_label}
            </em>{" "}
            {entry.example}
          </p>
        )}
        {entry.closing && <p>{entry.closing}</p>}
      </div>
      {entry.corrections.length > 0 && (
        <div
          className={`mt-4 border-t pt-3 text-sm ${dark ? "border-slate-700 text-slate-400" : "border-slate-200 text-slate-600"}`}
        >
          {entry.corrections.map((c, i) => (
            <p key={i}>
              <span className="font-semibold">Correction, {c.date}:</span>{" "}
              {c.text}
            </p>
          ))}
        </div>
      )}
    </article>
  );
}
