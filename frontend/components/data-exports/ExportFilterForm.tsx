"use client";

import { useMemo } from "react";

import CompanyMultiPicker from "@/components/ui/CompanyMultiPicker";
import type { PickableCompany } from "@/components/ui/CompanyPicker";
import type {
  ExportDefinition,
  ExportFilter,
  FilterValue,
  FilterValues,
} from "@/lib/dataExportsApi";
import { useCompanyList } from "@/lib/useCompanyList";

/**
 * The filters one export declares (core/data_exports/catalog.py), rendered
 * from the catalog. `view` (one row per ...) is drawn as a segmented choice
 * above the rest, since it changes the file's shape rather than narrowing it.
 *
 * Form controls are 16px on phones so iOS Safari does not zoom, and chips
 * keep the 44px phone touch target (tests/mobile/touch-targets.spec.ts).
 */

const INPUT =
  "w-full rounded-md border border-slate-600 bg-slate-800 px-3 py-2 text-base text-slate-100 focus:border-gold-500 focus:outline-none sm:text-sm";

interface Props {
  definition: ExportDefinition;
  values: FilterValues;
  onChange: (next: FilterValues) => void;
  disabled?: boolean;
}

export default function ExportFilterForm({
  definition,
  values,
  onChange,
  disabled,
}: Props) {
  const set = (name: string, value: FilterValue) =>
    onChange({ ...values, [name]: value });
  const view = definition.filters.find((f) => f.name === "view");
  const rest = definition.filters.filter((f) => f.name !== "view");

  return (
    <div className="space-y-5">
      {view && (
        <fieldset>
          <legend className="mb-2 text-sm font-medium text-slate-300">
            {view.label}
          </legend>
          <div className="flex flex-wrap gap-2">
            {view.options?.map((o) => {
              const on = values.view === o.value;
              return (
                <button
                  key={o.value}
                  type="button"
                  disabled={disabled}
                  aria-pressed={on}
                  onClick={() => set("view", o.value)}
                  className={`min-h-[44px] rounded-md border px-4 text-sm transition-colors sm:min-h-[36px] ${
                    on
                      ? "border-gold-500 bg-gold-500/15 text-gold-300"
                      : "border-slate-600 text-slate-300 hover:border-slate-400"
                  }`}
                >
                  {o.label}
                </button>
              );
            })}
          </div>
        </fieldset>
      )}

      <div className="grid gap-5 md:grid-cols-2">
        {rest.map((f) => (
          <FilterField
            key={f.name}
            filter={f}
            value={values[f.name] ?? null}
            onChange={(v) => set(f.name, v)}
            disabled={disabled}
          />
        ))}
      </div>
    </div>
  );
}

function FilterField({
  filter: f,
  value,
  onChange,
  disabled,
}: {
  filter: ExportFilter;
  value: FilterValue;
  onChange: (v: FilterValue) => void;
  disabled?: boolean;
}) {
  const id = `export-filter-${f.name}`;
  const help = f.help ? (
    <p className="mt-1 text-xs text-slate-500">{f.help}</p>
  ) : null;

  if (f.kind === "bool") {
    return (
      <div className="md:col-span-2">
        <label
          htmlFor={id}
          className="flex min-h-[44px] cursor-pointer items-center gap-3 text-sm text-slate-200 sm:min-h-0"
        >
          <input
            id={id}
            type="checkbox"
            className="h-5 w-5 accent-amber-500"
            checked={Boolean(value)}
            disabled={disabled}
            onChange={(e) => onChange(e.target.checked)}
          />
          {f.label}
        </label>
        {help}
      </div>
    );
  }

  if (f.kind === "multi") {
    const selected = Array.isArray(value) ? (value as string[]) : [];
    const toggle = (v: string) =>
      onChange(
        selected.includes(v)
          ? selected.filter((x) => x !== v)
          : [...selected, v],
      );
    return (
      <fieldset className="md:col-span-2">
        <legend className="mb-2 flex items-center gap-3 text-sm font-medium text-slate-300">
          {f.label}
          <span className="text-xs font-normal text-slate-500">
            {selected.length ? `${selected.length} selected` : "All"}
          </span>
          {selected.length > 0 && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => onChange([])}
              className="min-h-[44px] px-2 text-xs text-gold-400 hover:text-gold-300 sm:min-h-0"
            >
              Clear
            </button>
          )}
        </legend>
        <div className="flex flex-wrap gap-2">
          {f.options?.map((o) => {
            const on = selected.includes(o.value);
            return (
              <button
                key={o.value}
                type="button"
                disabled={disabled}
                aria-pressed={on}
                onClick={() => toggle(o.value)}
                className={`min-h-[44px] rounded-full border px-3 text-xs transition-colors sm:min-h-[30px] ${
                  on
                    ? "border-gold-500 bg-gold-500/15 text-gold-300"
                    : "border-slate-600 text-slate-400 hover:border-slate-400"
                }`}
              >
                {o.label}
              </button>
            );
          })}
        </div>
        {help}
      </fieldset>
    );
  }

  if (f.kind === "companies") {
    return (
      <div className="md:col-span-2">
        <CompaniesField
          label={f.label}
          ids={Array.isArray(value) ? (value as number[]).map(Number) : []}
          onChange={(ids) => onChange(ids)}
          disabled={disabled}
        />
        {help}
      </div>
    );
  }

  if (f.kind === "choice") {
    return (
      <div>
        <label
          htmlFor={id}
          className="mb-1 block text-sm font-medium text-slate-300"
        >
          {f.label}
        </label>
        <select
          id={id}
          className={INPUT}
          value={(value as string) ?? ""}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        >
          {f.options?.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        {help}
      </div>
    );
  }

  const type =
    f.kind === "date" ? "date" : f.kind === "number" ? "number" : "text";
  return (
    <div>
      <label
        htmlFor={id}
        className="mb-1 block text-sm font-medium text-slate-300"
      >
        {f.label}
      </label>
      <input
        id={id}
        type={type}
        inputMode={f.kind === "number" ? "decimal" : undefined}
        className={INPUT}
        value={(value as string) ?? ""}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value || null)}
      />
      {f.kind === "date" && f.default && (
        <p className="mt-1 text-xs text-slate-500">Clear it for no limit.</p>
      )}
      {help}
    </div>
  );
}

function CompaniesField({
  label,
  ids,
  onChange,
  disabled,
}: {
  label: string;
  ids: number[];
  onChange: (ids: number[]) => void;
  disabled?: boolean;
}) {
  const { companies, loading } = useCompanyList();
  const selected = useMemo<PickableCompany[]>(
    () => companies.filter((c) => ids.includes(c.id)),
    [companies, ids],
  );
  return (
    <CompanyMultiPicker
      companies={companies}
      selected={selected}
      onChange={(next) => onChange(next.map((c) => c.id))}
      label={loading ? `${label} (loading...)` : label}
      max={200}
      disabled={disabled || loading}
    />
  );
}
