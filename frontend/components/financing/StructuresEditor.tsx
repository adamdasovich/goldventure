"use client";

/**
 * Edit a round's offering structures.
 *
 * The wizard builds structures when a round is first recorded, but it is
 * create-only, so the edit forms on /open-financings and /closed-financings
 * could previously write the flat per-share columns and nothing else. The
 * server has always accepted a `structures` array on its update endpoint;
 * this is the control that sends one.
 *
 * The structures must add up to the round's amount, which is what the server
 * validates, so the total is shown against it here rather than left to a
 * rejected save.
 */

import { useMemo } from "react";

import {
  KIND_INFO,
  STRUCTURE_KINDS,
  emptyTerms,
  parseAmount,
  sumAmounts,
  type StructureKind,
  type StructureTerms,
} from "@/lib/financing";
import { StructureTermsCard } from "./StructureTermsCard";

interface Props {
  terms: StructureTerms[];
  onChange: (next: StructureTerms[]) => void;
  /** The round's amount as typed in the form, to reconcile against. */
  amount: string;
  ringCls?: string;
  disabled?: boolean;
}

export function StructuresEditor({
  terms,
  onChange,
  amount,
  ringCls = "focus:ring-gold-500",
  disabled,
}: Props) {
  const total = useMemo(() => sumAmounts(terms), [terms]);
  const target = parseAmount(amount) || 0;
  // A rounding unit either way: the server compares the same way.
  const balanced = terms.length === 0 || Math.abs(total - target) < 1;

  const replace = (i: number, next: StructureTerms) =>
    onChange(terms.map((t, j) => (j === i ? next : t)));
  const remove = (i: number) => onChange(terms.filter((_, j) => j !== i));
  const add = (kind: StructureKind) => onChange([...terms, emptyTerms(kind)]);

  return (
    <div className="mt-6">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-200">
          Offering structures
        </h3>
        {terms.length > 0 && (
          <p
            className={`text-xs ${balanced ? "text-slate-400" : "text-amber-300"}`}
          >
            {balanced
              ? `Structures total $${total.toLocaleString("en-US")}.`
              : `Structures total $${total.toLocaleString("en-US")} against an amount of $${target.toLocaleString("en-US")}. The save will be refused until they agree.`}
          </p>
        )}
      </div>

      {terms.length === 0 ? (
        <p className="mb-3 text-xs text-slate-400">
          This round has no structures recorded. Add one to describe how the
          offering was sold, or leave it and only the flat columns are written.
        </p>
      ) : (
        <div className="space-y-3">
          {terms.map((t, i) => (
            <div
              key={`${t.kind}-${i}`}
              className="rounded-lg border border-slate-700/60 p-3"
            >
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-medium text-slate-300">
                  {KIND_INFO[t.kind].label}
                </span>
                <button
                  type="button"
                  onClick={() => remove(i)}
                  disabled={disabled || terms.length === 1}
                  title={
                    terms.length === 1
                      ? "A round keeps at least one structure. Sending none leaves the stored ones in place, so removing the last would look saved and change nothing."
                      : undefined
                  }
                  className="text-xs text-slate-400 hover:text-red-300 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-slate-400"
                >
                  Remove
                </button>
              </div>
              <StructureTermsCard
                terms={t}
                onChange={(next) => replace(i, next)}
                ringCls={ringCls}
              />
            </div>
          ))}
        </div>
      )}

      <div className="mt-3 flex flex-wrap gap-2">
        {STRUCTURE_KINDS.filter(
          (k) => !terms.some((t) => t.kind === k.value),
        ).map((k) => (
          <button
            key={k.value}
            type="button"
            onClick={() => add(k.value)}
            disabled={disabled}
            className="rounded-lg border border-slate-600 px-3 py-1 text-xs text-slate-300 hover:border-gold-500 hover:text-gold-300 disabled:opacity-50"
          >
            + {k.label}
          </button>
        ))}
      </div>
    </div>
  );
}
