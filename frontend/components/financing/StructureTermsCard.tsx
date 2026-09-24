"use client";

import { Badge } from "@/components/ui/Badge";
import {
  KIND_INFO,
  WARRANT_RATIOS,
  calcSecurities,
  formatCurrency,
  moneyLabel,
  type FinancingStructureRecord,
  type StructureTerms,
} from "@/lib/financing";

export const inputCls =
  "w-full bg-slate-800 border border-slate-700 rounded-lg px-4 py-2 text-white placeholder-slate-500 focus:ring-2 focus:border-transparent";

interface Props {
  terms: StructureTerms;
  onChange: (next: StructureTerms) => void;
  ringCls: string;
  /** Close mode: the same structure as announced, for the comparison line. */
  announced?: FinancingStructureRecord | null;
  /** Upsize mode: only the amount may change. */
  amountOnly?: boolean;
}

export function StructureTermsCard({
  terms,
  onChange,
  ringCls,
  announced,
  amountOnly,
}: Props) {
  const info = KIND_INFO[terms.kind];
  const set = (patch: Partial<StructureTerms>) =>
    onChange({ ...terms, ...patch });
  const recalc = (next: StructureTerms) =>
    onChange({
      ...next,
      securities_count:
        calcSecurities(next.amount, next.price) || next.securities_count,
    });
  const unitWord = info.units ? "Unit" : "Share";
  const cls = `${inputCls} ${ringCls}`;

  const diff =
    announced && announced.amount
      ? Number(terms.amount.replace(/,/g, "") || 0) - Number(announced.amount)
      : 0;

  return (
    <div className="p-4 bg-slate-800/50 rounded-lg border border-slate-700 space-y-4">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <div className="flex items-center gap-2">
          <Badge variant={info.flowThrough ? "success" : "copper"}>
            {info.label}
          </Badge>
          {info.units && (
            <span className="text-xs text-slate-400">share + warrant(s)</span>
          )}
        </div>
        {announced && (
          <span className="text-xs text-slate-400">
            Announced: {moneyLabel(announced.amount)}
            {announced.price ? ` @ $${announced.price}` : ""}
            {diff !== 0 && (
              <span
                className={
                  diff > 0 ? "text-emerald-400 ml-2" : "text-amber-400 ml-2"
                }
              >
                {diff > 0 ? "+" : ""}
                {diff.toLocaleString(undefined, { maximumFractionDigits: 2 })}
              </span>
            )}
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">
            Amount (CAD) <span className="text-red-400">*</span>
          </label>
          <div className="relative">
            <span className="absolute left-3 top-2.5 text-slate-400">$</span>
            <input
              type="text"
              inputMode="decimal"
              value={terms.amount}
              onChange={(e) => set({ amount: formatCurrency(e.target.value) })}
              onBlur={() => recalc(terms)}
              placeholder="1,000,000"
              className={`${cls} pl-7`}
            />
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">
            Price per {unitWord}
          </label>
          <div className="relative">
            <span className="absolute left-3 top-2.5 text-slate-400">$</span>
            <input
              type="text"
              inputMode="decimal"
              value={terms.price}
              disabled={amountOnly}
              onChange={(e) =>
                set({ price: e.target.value.replace(/[^0-9.]/g, "") })
              }
              onBlur={() => recalc(terms)}
              placeholder="0.50"
              className={`${cls} pl-7 disabled:opacity-60`}
            />
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium text-slate-300 mb-2">
            {unitWord}s issued
          </label>
          <input
            type="text"
            inputMode="numeric"
            value={terms.securities_count}
            disabled={amountOnly}
            onChange={(e) =>
              set({ securities_count: formatCurrency(e.target.value) })
            }
            placeholder="Auto-calculated"
            className={`${cls} disabled:opacity-60`}
          />
          <p className="text-xs text-slate-500 mt-1">
            Amount ÷ price, or enter manually
          </p>
        </div>
      </div>

      {info.units && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-2 border-t border-slate-700/60">
          <div>
            <label className="block text-sm font-medium text-slate-300 mb-2">
              Warrants per unit
            </label>
            <select
              value={terms.warrants_per_unit}
              disabled={amountOnly}
              onChange={(e) => set({ warrants_per_unit: e.target.value })}
              className={`${cls} disabled:opacity-60`}
            >
              {/* No default: a unit's warrant ratio is a term the release
                  states, and a wrong one double-counts overhang. */}
              <option value="">Choose…</option>
              {WARRANT_RATIOS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-300 mb-2">
              Warrant exercise price <span className="text-red-400">*</span>
            </label>
            <div className="relative">
              <span className="absolute left-3 top-2.5 text-slate-400">$</span>
              <input
                type="text"
                inputMode="decimal"
                value={terms.warrant_strike_price}
                disabled={amountOnly}
                onChange={(e) =>
                  set({
                    warrant_strike_price: e.target.value.replace(
                      /[^0-9.]/g,
                      "",
                    ),
                  })
                }
                placeholder="0.75"
                className={`${cls} pl-7 disabled:opacity-60`}
              />
            </div>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-300 mb-2">
              Warrant expiry
            </label>
            <input
              type="date"
              value={terms.warrant_expiry_date}
              disabled={amountOnly}
              onChange={(e) => set({ warrant_expiry_date: e.target.value })}
              className={`${cls} disabled:opacity-60`}
            />
          </div>
        </div>
      )}
    </div>
  );
}
