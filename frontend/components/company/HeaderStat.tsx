import type { ReactNode } from "react";

/**
 * One entry in the company header's stat strip: a small uppercase label over
 * a tabular value, optional one-line note beneath. Replaced the five glass
 * cards (2026-09-30), which spent ~110px of height on five numbers.
 *
 * The strip is a grid on small screens and a divided flex row from lg up;
 * the horizontal padding and left border only apply in the row layout.
 */
export default function HeaderStat({
  label,
  value,
  sub,
  tone = "text-white",
  loading = false,
  onClick,
  title,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  /** Text colour class for the value; "N/A" and loading states override it. */
  tone?: string;
  loading?: boolean;
  /** When set, the whole entry is a button (the Insiders entry opens its tab). */
  onClick?: () => void;
  title?: string;
}) {
  const empty = value === null || value === undefined || value === "";
  const body = (
    <>
      <dt className="text-[11px] font-medium uppercase tracking-wider text-slate-500 mb-0.5 whitespace-nowrap">
        {label}
      </dt>
      <dd
        className={`text-lg font-semibold leading-tight tabular-nums ${
          loading
            ? "text-slate-500 animate-pulse"
            : empty
              ? "text-slate-500"
              : tone
        }`}
      >
        {loading ? "---" : empty ? "N/A" : value}
      </dd>
      {sub && !loading && (
        <dd className="text-xs text-slate-500 mt-0.5 leading-snug">{sub}</dd>
      )}
    </>
  );

  const cell =
    "min-w-0 lg:px-5 lg:first:pl-0 lg:border-l lg:border-slate-800 lg:first:border-l-0";
  if (onClick) {
    return (
      <div className={cell}>
        <button
          type="button"
          onClick={onClick}
          title={title}
          className="block w-full text-left rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 group"
        >
          <div className="group-hover:[&>dt]:text-gold-400 transition-colors">
            {body}
          </div>
        </button>
      </div>
    );
  }
  return <div className={cell}>{body}</div>;
}
