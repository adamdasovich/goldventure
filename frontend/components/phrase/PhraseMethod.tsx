/**
 * How the column works, under every Phrase of the Week page: the doc's
 * editorial rules (section 7) as the reader needs them.
 */
export default function PhraseMethod() {
  return (
    <section className="mt-10 rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
      <h2 className="font-display text-lg font-semibold text-gold-400">
        How the column works
      </h2>
      <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-slate-300">
        <li>
          It names a practice, never a company or a person. A practice qualifies
          only when it appears in at least three releases from at least three
          companies in the past 7 days.
        </li>
        <li>
          Every figure is a saved query, run again before the entry is
          published, and each one links to the rows behind it.
        </li>
        <li>
          The example is fictional and labelled as such. Who pays for a
          placement on the site plays no part in what is chosen.
        </li>
        <li>
          The editor reads and publishes each entry; nothing is published
          automatically. It goes out with the Friday Weekly Snapshot.
        </li>
        <li>
          Corrections are printed under the entry, with the date. To report one,
          write to{" "}
          <a
            href="mailto:info@juniorminingintelligence.com?subject=Phrase%20of%20the%20Week"
            className="text-gold-300 underline underline-offset-2"
          >
            info@juniorminingintelligence.com
          </a>
          .
        </li>
      </ul>
    </section>
  );
}
