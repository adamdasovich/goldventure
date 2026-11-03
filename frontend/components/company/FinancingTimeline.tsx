/**
 * One financing round's history: announced, then every FinancingAmendment
 * (upsize, tranche, closing ...) in date order.
 *
 * Upsizes and closings rewrite the round's headline amount in place, so the
 * row alone shows only where a round ended up; the amendments are the only
 * record of how it got there (core/financing_lifecycle.py). Rendered only for
 * a round that has at least one: without them, announced and closed dates
 * are already on the row.
 *
 * No hooks, so it renders in the server-built profile summary and in the
 * client tabs alike.
 */

export interface TimelineAmendment {
  id: number;
  kind: string;
  kind_display?: string | null;
  previous_amount?: string | number | null;
  new_amount?: string | number | null;
  effective_date: string;
  press_release_url?: string | null;
}

export interface TimelineFinancing {
  announced_date?: string | null;
  closing_date?: string | null;
  is_closed?: boolean;
  amount_raised_usd?: string | number | null;
  original_amount?: string | number | null;
  amendments?: TimelineAmendment[] | null;
}

export function hasFinancingTimeline(f: TimelineFinancing): boolean {
  return (f.amendments?.length ?? 0) > 0;
}

function num(v?: string | number | null): number | null {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n === null || n === undefined || Number.isNaN(n) ? null : n;
}

function money(v: number | null, prefix: string): string | null {
  if (v === null || v <= 0) return null;
  if (v >= 1_000_000_000) return `${prefix}${(v / 1_000_000_000).toFixed(2)}B`;
  if (v >= 1_000_000) return `${prefix}${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${prefix}${(v / 1_000).toFixed(0)}K`;
  return `${prefix}${Math.round(v).toLocaleString("en-US")}`;
}

function fmtDate(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/** "C$2.00M → C$3.00M", or whichever side is known. */
function change(
  prev: number | null,
  next: number | null,
  prefix: string,
): string | null {
  const a = money(prev, prefix);
  const b = money(next, prefix);
  if (a && b && a !== b) return `${a} → ${b}`;
  return b || a;
}

type Step = {
  key: string;
  label: string;
  detail: string | null;
  date: string | null;
  href: string | null;
};

function amendmentStep(a: TimelineAmendment, prefix: string): Step {
  const prev = num(a.previous_amount);
  const next = num(a.new_amount);
  let label = a.kind_display || a.kind;
  let detail: string | null = null;
  switch (a.kind) {
    case "upsize":
      label = "Upsized";
      detail = change(prev, next, prefix);
      break;
    case "downsize":
      label = "Downsized";
      detail = change(prev, next, prefix);
      break;
    case "reprice":
      label = "Repriced";
      break;
    case "tranche": {
      // Both amounts are closed-to-date totals; the tranche is the step.
      label = "Tranche closed";
      const step = next !== null ? next - (prev ?? 0) : null;
      const stepText = money(step, prefix);
      const total = money(next, prefix);
      detail =
        stepText && total && stepText !== total
          ? `${stepText} (${total} closed to date)`
          : stepText || total;
      break;
    }
    case "close":
      label = "Closed";
      detail = change(prev, next, prefix);
      break;
    case "extend":
      label = "Closing extended";
      break;
    case "supersede":
      label = "Replaced by a later round";
      break;
  }
  const href =
    a.press_release_url && /^https?:\/\//i.test(a.press_release_url)
      ? a.press_release_url
      : null;
  return {
    key: `a${a.id}`,
    label,
    detail,
    date: a.effective_date,
    href,
  };
}

export default function FinancingTimeline({
  financing,
  prefix = "C$",
  className = "",
}: {
  financing: TimelineFinancing;
  /** Currency prefix for amounts, the listing currency ("C$" on TSX-V). */
  prefix?: string;
  className?: string;
}) {
  const amendments = (financing.amendments ?? [])
    .slice()
    .sort(
      (a, b) =>
        (a.effective_date || "").localeCompare(b.effective_date || "") ||
        a.id - b.id,
    );
  if (!amendments.length) return null;

  // What was first announced: original_amount once the lifecycle has
  // touched the round; on older rows, the amount the first upsize or closing
  // started from. A tranche's previous amount is a closed-to-date total.
  const firstHeadline = amendments.find((a) =>
    ["upsize", "downsize", "close"].includes(a.kind),
  );
  const announcedAmount =
    num(financing.original_amount) ??
    num(firstHeadline?.previous_amount) ??
    num(financing.amount_raised_usd);

  const steps: Step[] = [
    {
      key: "announced",
      label: "Announced",
      detail: money(announcedAmount, prefix),
      date: financing.announced_date ?? null,
      href: null,
    },
    ...amendments.map((a) => amendmentStep(a, prefix)),
  ];
  // A round closed before amendments were recorded has no 'close' row.
  if (
    financing.is_closed &&
    financing.closing_date &&
    !amendments.some((a) => a.kind === "close")
  ) {
    steps.push({
      key: "closed",
      label: "Closed",
      detail: money(num(financing.amount_raised_usd), prefix),
      date: financing.closing_date,
      href: null,
    });
  }

  return (
    <ol
      aria-label="Round history"
      className={`ml-1 border-l border-slate-700 space-y-2 ${className}`}
    >
      {steps.map((s) => (
        <li key={s.key} className="relative pl-4">
          <span
            aria-hidden="true"
            className="absolute -left-[4.5px] top-1.5 h-2 w-2 rounded-full bg-gold-400/80"
          />
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
            <span className="font-medium text-slate-200">{s.label}</span>
            {s.detail && (
              <span className="text-slate-300 tabular-nums">{s.detail}</span>
            )}
            {s.date && (
              <time dateTime={s.date} className="text-xs text-slate-500">
                {fmtDate(s.date)}
              </time>
            )}
            {s.href && (
              <a
                href={s.href}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs text-gold-400 hover:text-gold-300 hover:underline"
              >
                Release ↗
              </a>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}
