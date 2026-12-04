import Link from "next/link";

/** GET indexes/<code>/movers/?span=day|week (backend index_calc.contributions). */
export interface IndexMover {
  company_id: number;
  name: string;
  ticker: string | null;
  path: string;
  /** Index points added (negative: taken away) over the span. */
  points: number;
  /** The member's own price change over the span, in percent. */
  ret_pct: number | null;
}

export interface IndexMoversData {
  code: string;
  name: string;
  span: "day" | "week";
  from?: string;
  to?: string;
  level_from?: number;
  level_to?: number;
  change_points?: number;
  explained_points?: number;
  up: IndexMover[];
  down: IndexMover[];
}

function signed(n: number, digits = 2): string {
  const s = Math.abs(n).toFixed(digits);
  return n > 0 ? `+${s}` : n < 0 ? `−${s}` : s;
}

function MoverList({
  title,
  rows,
  tone,
}: {
  title: string;
  rows: IndexMover[];
  tone: "up" | "down";
}) {
  return (
    <div className="min-w-0">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
        {title}
      </h3>
      {rows.length === 0 ? (
        <p className="text-sm text-slate-500">None.</p>
      ) : (
        <ul className="divide-y divide-slate-800">
          {rows.map((m) => (
            <li
              key={m.company_id}
              className="flex items-center justify-between gap-3 text-sm"
            >
              {/* The link is the row's height (44px on a phone, 36px from
                  md): a 20px line of text failed the mobile suite's 24px
                  floor on the first deploy. */}
              <Link
                href={m.path}
                className="flex min-h-11 min-w-0 items-center text-slate-200 hover:text-gold-400 md:min-h-9"
              >
                <span className="truncate">{m.name}</span>
                {m.ticker ? (
                  <span className="ml-1.5 shrink-0 text-xs text-slate-500">
                    {m.ticker}
                  </span>
                ) : null}
              </Link>
              <span className="shrink-0 text-right tabular-nums">
                <span
                  className={
                    tone === "up" ? "text-emerald-400" : "text-rose-400"
                  }
                >
                  {signed(m.points)} pts
                </span>
                {m.ret_pct !== null && (
                  <span className="ml-2 text-xs text-slate-500">
                    {signed(m.ret_pct, 1)}%
                  </span>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function SpanBlock({ data, label }: { data: IndexMoversData; label: string }) {
  if (!data.from || !data.to) return null;
  const gap =
    data.change_points !== undefined && data.explained_points !== undefined
      ? data.change_points - data.explained_points
      : 0;
  return (
    <div className="rounded-lg bg-slate-900/50 p-4">
      <p className="mb-3 text-sm text-slate-300">
        <span className="font-semibold text-white">{label}</span>{" "}
        <span className="text-slate-400">
          ({data.from} to {data.to}):
        </span>{" "}
        {data.level_from !== undefined && data.level_to !== undefined && (
          <>
            {data.level_from.toFixed(2)} to {data.level_to.toFixed(2)},{" "}
            <span className="tabular-nums">
              {signed(data.change_points ?? 0)} points
            </span>
            .
          </>
        )}
        {/* Under half a point is rounding and the approximation (spells
            carry today's share counts): on 2026-12-01's week, 0.10. */}
        {Math.abs(gap) >= 0.5 && (
          <span className="text-slate-500">
            {" "}
            About {signed(gap)} points of that are not in the members&apos;
            figures below: a divisor change (a review, a deletion or a
            correction) or a share count restated since.
          </span>
        )}
      </p>
      <div className="grid gap-6 sm:grid-cols-2">
        <MoverList title="Added the most" rows={data.up} tone="up" />
        <MoverList title="Took away the most" rows={data.down} tone="down" />
      </div>
    </div>
  );
}

/**
 * "What moved it" on /indexes/<code> (2026-12-02): the members that added
 * and took away the most index points over the latest day and the past
 * seven days. Server-rendered, so the figures are in the page's HTML for
 * readers, search and anyone quoting the index. Points are each member's
 * market-value change over the index divisor, summed day by day; spells
 * carry today's share counts, so a member restated since is approximate.
 */
export default function IndexMovers({
  day,
  week,
  cardHref,
}: {
  day: IndexMoversData | null;
  week: IndexMoversData | null;
  /** /indexes/<code>/moved, when the week has a card (2026-12-04). */
  cardHref?: string | null;
}) {
  const hasDay = day && day.from && (day.up.length || day.down.length);
  const hasWeek = week && week.from && (week.up.length || week.down.length);
  if (!hasDay && !hasWeek) return null;
  return (
    <section className="mt-10" aria-labelledby="index-movers-title">
      <h2
        id="index-movers-title"
        className="mb-1 text-2xl font-bold text-gold-400"
      >
        What moved it
      </h2>
      <p className="mb-4 text-sm text-slate-400">
        The members that added or took away the most index points, with their
        own price change. Points are approximate for a member whose share count
        was restated since.
      </p>
      <div className="flex flex-col gap-4">
        {hasDay && day && <SpanBlock data={day} label="Latest day" />}
        {hasWeek && week && <SpanBlock data={week} label="Past 7 days" />}
      </div>
      {hasWeek && cardHref && (
        <p className="mt-3 text-sm">
          <Link
            href={cardHref}
            className="inline-flex min-h-11 items-center text-gold-400 hover:underline md:min-h-9"
          >
            The past 7 days as a card to share
          </Link>
        </p>
      )}
    </section>
  );
}
