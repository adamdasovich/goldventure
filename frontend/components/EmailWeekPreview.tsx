import type { EmailWeekPreview as Preview } from "@/lib/accountApi";

/**
 * The past seven days at the reader's own watched companies, shown beside
 * an email offer so the reader sees what the email would have said before
 * being asked (2026-12-08): the first-Watch prompt and Start here's email
 * step. Counts only, from core/snapshot_watchlist.preview.
 */
export default function EmailWeekPreview({
  preview,
  className = "",
}: {
  preview: Preview;
  className?: string;
}) {
  if (preview.watched < 1) return null;
  const days = preview.window_days || 7;
  const them =
    preview.watched === 1
      ? "your company"
      : `your ${preview.watched} companies`;
  const more = preview.active - preview.companies.length;
  return (
    <div
      className={`rounded-lg border border-slate-700/60 bg-slate-950/50 px-3 py-2 ${className}`}
      data-testid="email-week-preview"
    >
      <p className="text-[11px] font-semibold uppercase tracking-wide text-gold-400">
        The past {days} days at {them}
      </p>
      {preview.active === 0 ? (
        <p className="mt-1 text-xs leading-relaxed text-slate-300">
          Nothing was recorded at {preview.watched === 1 ? "it" : "them"}. A
          quiet week is one line in the email.
        </p>
      ) : (
        <ul className="mt-1 space-y-1">
          {preview.companies.map((c) => (
            <li key={c.company_id} className="text-xs leading-snug">
              <span className="font-semibold text-slate-100">{c.name}</span>
              {c.ticker && (
                <span className="ml-1 text-slate-500">{c.ticker}</span>
              )}
              <span className="block text-slate-400">{c.line}</span>
            </li>
          ))}
          {more > 0 && (
            <li className="text-xs text-slate-500">
              and {more} more {more === 1 ? "company" : "companies"}.
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
