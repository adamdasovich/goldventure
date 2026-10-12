import { fmtCap, type IndexComposition } from "@/lib/indexes";
import { exchangeLabel } from "@/lib/companySeo";
import { titleCase } from "@/lib/companyFormat";

function Bars({
  title,
  rows,
  label,
}: {
  title: string;
  rows: { key: string; members: number; weight: number }[];
  label: (key: string) => string;
}) {
  const max = Math.max(...rows.map((r) => r.weight), 0.0001);
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-slate-400">
        {title}
      </h3>
      <ul className="space-y-1.5">
        {rows.map((r) => (
          <li key={r.key} className="text-sm">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-slate-200">{label(r.key)}</span>
              <span className="tabular-nums text-slate-400">
                {(r.weight * 100).toFixed(1)}%{" "}
                <span className="text-slate-500">· {r.members}</span>
              </span>
            </div>
            <div className="mt-0.5 h-1.5 w-full rounded bg-slate-800">
              <div
                className="h-1.5 rounded bg-gold-500/80"
                style={{ width: `${Math.max((r.weight / max) * 100, 1)}%` }}
              />
            </div>
          </li>
        ))}
        {rows.length === 0 && <li className="text-sm text-slate-500">–</li>}
      </ul>
    </div>
  );
}

/**
 * How an index is made up: weight by commodity, by exchange and by size
 * band, with the concentration figures a user needs to judge it. Pure
 * render; the page fetches /indexes/<code>/composition/.
 */
export default function Composition({
  data,
  isMaster,
}: {
  data: IndexComposition;
  isMaster: boolean;
}) {
  const c = data.concentration;
  return (
    <div className="space-y-6">
      {c && (
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
            <dt className="text-xs uppercase tracking-wider text-slate-400">
              Largest weight
            </dt>
            <dd className="mt-1 text-slate-100">
              {(c.largest.weight * 100).toFixed(1)}%{" "}
              <span className="text-slate-400">{c.largest.name}</span>
            </dd>
          </div>
          <div className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
            <dt className="text-xs uppercase tracking-wider text-slate-400">
              Top 10 hold
            </dt>
            <dd className="mt-1 text-slate-100">
              {(c.top10 * 100).toFixed(1)}%
            </dd>
          </div>
          <div className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
            <dt className="text-xs uppercase tracking-wider text-slate-400">
              Effective holdings
            </dt>
            <dd className="mt-1 text-slate-100">
              {c.effective_n.toFixed(0)}{" "}
              <span className="text-slate-400">of {data.members}</span>
            </dd>
          </div>
          <div className="rounded-lg border border-slate-700/60 bg-slate-900/50 p-3">
            <dt className="text-xs uppercase tracking-wider text-slate-400">
              Median market cap
            </dt>
            <dd className="mt-1 text-slate-100">
              {fmtCap(c.median_cap)}{" "}
              <span className="text-slate-400">
                · {fmtCap(c.total_cap)} in all
              </span>
            </dd>
          </div>
        </dl>
      )}
      <div className="grid gap-6 md:grid-cols-3">
        {isMaster ? (
          <Bars
            title="By commodity"
            rows={data.by_commodity}
            label={(k) => (k === "unassigned" ? "Unassigned" : titleCase(k))}
          />
        ) : (
          <Bars
            title="By commodity assignment"
            rows={data.by_commodity}
            label={(k) => titleCase(k)}
          />
        )}
        <Bars
          title="By exchange"
          rows={data.by_exchange}
          label={(k) => exchangeLabel(k)}
        />
        <Bars title="By market cap" rows={data.by_cap_band} label={(k) => k} />
      </div>
      {c && c.capped > 0 && (
        <p className="text-xs text-slate-400">
          {c.capped} {c.capped === 1 ? "member sits" : "members sit"} at the
          weight cap; the excess is spread over the others in proportion to
          their market value.
        </p>
      )}
    </div>
  );
}
