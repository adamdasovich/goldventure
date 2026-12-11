/**
 * The Release and the Record as a page element: the header (Socrates' label,
 * the company, the release and its date), the quotes on the left and the
 * figures on the right with their sources, the fixed footer. No verdict, no
 * score. Server-safe (no hooks).
 */
import Link from "next/link";
import {
  factHref,
  fmtRecordDate,
  shownQuote,
  type RecordCard,
} from "@/lib/releaseRecord";

export default function ReleaseRecordCard({
  card,
  corrections = [],
}: {
  card: RecordCard;
  corrections?: { date: string; text: string }[];
}) {
  return (
    <article
      data-testid="release-record"
      className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5 sm:p-6"
    >
      <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
        {card.label}
      </p>
      <h2 className="mt-1 text-lg font-semibold leading-snug text-slate-100">
        <Link
          href={`/companies/${card.company.id}`}
          className="text-gold-300 hover:text-gold-200"
        >
          {card.company.name}
        </Link>
        {card.company.ticker && (
          <span className="ml-2 inline-block whitespace-nowrap text-sm font-normal text-slate-400">
            {card.company.exchange}: {card.company.ticker}
          </span>
        )}
      </h2>
      <p className="mt-1 text-sm text-slate-300">
        Release of {fmtRecordDate(card.release.date)}:{" "}
        {card.release.url ? (
          <a
            href={card.release.url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="underline underline-offset-2 hover:text-gold-300"
          >
            {card.release.title}
          </a>
        ) : (
          card.release.title
        )}
      </p>

      <div className="mt-4 hidden grid-cols-2 gap-6 border-b border-slate-700 pb-2 font-mono text-[11px] uppercase tracking-widest text-slate-500 sm:grid">
        <span>The release says</span>
        <span>The record shows</span>
      </div>
      <div className="divide-y divide-slate-800">
        {card.pairs.map((p, i) => (
          <div key={i} className="grid gap-3 py-4 sm:grid-cols-2 sm:gap-6">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-widest text-slate-500 sm:hidden">
                The release says
              </p>
              <blockquote className="mt-1 text-base leading-relaxed text-slate-100 sm:mt-0">
                &ldquo;{shownQuote(p)}&rdquo;
              </blockquote>
              <p className="mt-1 text-xs text-slate-500">From its {p.where}</p>
            </div>
            <div>
              <p className="font-mono text-[10px] uppercase tracking-widest text-slate-500 sm:hidden">
                The record shows
              </p>
              <ul className="mt-1 space-y-2 sm:mt-0">
                {p.facts.map((f, j) => {
                  const href = factHref(f);
                  return (
                    <li
                      key={j}
                      className="text-sm leading-relaxed text-slate-200"
                    >
                      {f.text}{" "}
                      {href ? (
                        <a
                          href={href}
                          {...(href.startsWith("/")
                            ? {}
                            : {
                                target: "_blank",
                                rel: "noopener noreferrer nofollow",
                              })}
                          className="text-xs text-slate-400 underline underline-offset-2 hover:text-gold-300"
                        >
                          ({f.source})
                        </a>
                      ) : (
                        <span className="text-xs text-slate-400">
                          ({f.source})
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        ))}
      </div>
      <p className="mt-2 border-t border-slate-700 pt-3 text-xs text-slate-400">
        {card.footer}
      </p>
      {corrections.length > 0 && (
        <div className="mt-3 text-sm text-slate-400">
          {corrections.map((c, i) => (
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
