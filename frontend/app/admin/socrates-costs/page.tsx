"use client";

/**
 * Admin: what Ask Socrates costs, and the controls on its web tools.
 * Every answer writes a cost row from the API's own usage
 * (core/socrates_costs.py); this page shows today, the week and the month,
 * a month-end projection, the most expensive answers, Anthropic's own bill
 * for comparison (core/anthropic_usage.py), and the controls the next
 * question obeys. Reads /api/admin/socrates-costs/.
 */

import React, { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import StatTile from "@/components/ui/StatTile";
import { authorizedFetch } from "@/lib/api";

interface SpendWindow {
  answers: number;
  cost: number;
  web_answers: number;
  web_cost: number;
  search_cost: number;
  searches: number;
  fetches: number;
}
interface Average {
  answers: number;
  avg_cost: number;
  avg_prompt_tokens: number;
  avg_output_tokens: number;
  cache_read_share: number | null;
}
interface DayRow {
  date: string;
  answers: number;
  cost: number;
  web_answers: number;
  web_cost: number;
  searches: number;
}
interface ExpensiveRow {
  id: number;
  when: string;
  question: string;
  user: string;
  tier: string;
  source: string;
  cost: number;
  searches: number;
  fetches: number;
  calls: number;
  outcome: string;
  priced: boolean;
  tools: string[];
}
interface Governor {
  level: "full" | "reduced" | "off";
  reason: string;
  day_spent: number;
  month_spent: number;
  day_pct: number | null;
  month_pct: number | null;
}
interface Summary {
  generated_at: string;
  today: SpendWindow;
  last_7_days: SpendWindow;
  month_to_date: SpendWindow;
  projected_month: { cost: number; web_cost: number } | null;
  with_web: Average;
  without_web: Average;
  /** Absent from a server older than 2026-11-27. */
  preset_checks?: { month_to_date: SpendWindow; last_30_days: SpendWindow };
  by_day: DayRow[];
  most_expensive: ExpensiveRow[];
  unpriced_answers: number;
  governor: Governor;
  master_switch: boolean;
}
interface Settings {
  web_access: string;
  web_access_choices: { value: string; label: string }[];
  max_searches: number;
  max_fetches: number;
  reduced_searches: number;
  reduced_fetches: number;
  daily_budget_usd: number;
  monthly_budget_usd: number;
  step_down_pct: number;
  updated_at: string | null;
  updated_by: string | null;
}
interface Anthropic {
  available: boolean;
  reason?: string;
  error?: string;
  model?: string;
  data_refreshed_at?: string | null;
  org_30d?: number;
  org_month?: number;
  org_month_label?: string;
  by_model?: { model: string; cost: number }[];
  compared?: {
    date: string;
    anthropic: number;
    anthropic_web_search: number;
    ledger: number;
  }[];
  compared_days?: number;
  anthropic_socrates?: number;
  ledger_socrates?: number;
  difference_pct?: number | null;
}
interface Payload {
  summary: Summary;
  settings: Settings;
  anthropic: Anthropic;
}

type Form = Omit<Settings, "web_access_choices" | "updated_at" | "updated_by">;

const usd = (n: number | null | undefined, digits = 2) =>
  n === null || n === undefined ? "–" : `$${n.toFixed(digits)}`;

const LEVEL_STYLE: Record<Governor["level"], string> = {
  full: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  reduced: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  off: "border-red-500/40 bg-red-500/10 text-red-300",
};
const LEVEL_LABEL: Record<Governor["level"], string> = {
  full: "Web tools on, full allowance",
  reduced: "Web tools on, reduced allowance",
  off: "Web tools off",
};

function BudgetBar({
  label,
  spent,
  budget,
  pct,
  stepDown,
}: {
  label: string;
  spent: number;
  budget: number;
  pct: number | null;
  stepDown: number;
}) {
  const shown = Math.min(100, pct ?? 0);
  const tone =
    (pct ?? 0) >= 100
      ? "bg-red-400"
      : (pct ?? 0) >= stepDown
        ? "bg-amber-400"
        : "bg-emerald-400";
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between text-sm">
        <span className="text-slate-300">{label}</span>
        <span className="tabular-nums text-slate-300">
          {usd(spent)} of {usd(budget)}
          {pct !== null ? ` · ${pct}%` : ""}
        </span>
      </div>
      <div className="relative h-2.5 rounded bg-slate-700">
        <div
          className={`h-2.5 rounded ${tone}`}
          style={{ width: `${shown}%` }}
          aria-hidden="true"
        />
        <div
          className="absolute top-[-3px] h-4 w-px bg-slate-300"
          style={{ left: `${stepDown}%` }}
          title={`Step-down at ${stepDown}%`}
          aria-hidden="true"
        />
      </div>
    </div>
  );
}

export default function SocratesCostsAdminPage() {
  const { user } = useAuth();
  const [data, setData] = useState<Payload | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const apply = (payload: Payload) => {
    setData(payload);
    const s = payload.settings;
    setForm({
      web_access: s.web_access,
      max_searches: s.max_searches,
      max_fetches: s.max_fetches,
      reduced_searches: s.reduced_searches,
      reduced_fetches: s.reduced_fetches,
      daily_budget_usd: s.daily_budget_usd,
      monthly_budget_usd: s.monthly_budget_usd,
      step_down_pct: s.step_down_pct,
    });
  };

  const fetchData = useCallback(
    (refresh = false) =>
      authorizedFetch(`/admin/socrates-costs/${refresh ? "?refresh=1" : ""}`)
        .then(async (res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          apply(await res.json());
        })
        .catch((err) => {
          setError(err instanceof Error ? err.message : "Failed to load");
        })
        .finally(() => setLoading(false)),
    [],
  );

  const load = (refresh = false) => {
    setLoading(true);
    setError(null);
    return fetchData(refresh);
  };

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setSaveMsg(null);
    setFieldErrors({});
    try {
      const res = await authorizedFetch("/admin/socrates-costs/settings/", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(form),
      });
      const body = await res.json();
      if (!res.ok) {
        setFieldErrors(body.errors ?? {});
        setSaveMsg("Not saved: fix the fields marked below.");
        return;
      }
      setData((prev) =>
        prev
          ? { ...prev, settings: body.settings, summary: body.summary }
          : prev,
      );
      setSaveMsg("Saved. The next question uses these settings.");
    } catch (err) {
      setSaveMsg(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );
  }

  const s = data?.summary;
  const a = data?.anthropic;
  const set = (key: keyof Form, value: string | number) =>
    setForm((f) => (f ? { ...f, [key]: value } : f));
  const numberInput = (
    key: keyof Form,
    label: string,
    opts: { step?: string; min?: number; max?: number; prefix?: string },
  ) => (
    <label className="block text-sm">
      <span className="mb-1 block text-slate-300">{label}</span>
      <span className="flex items-center gap-1">
        {opts.prefix && <span className="text-slate-400">{opts.prefix}</span>}
        <input
          type="number"
          inputMode="decimal"
          step={opts.step ?? "1"}
          min={opts.min}
          max={opts.max}
          value={form ? String(form[key]) : ""}
          onChange={(e) => set(key, Number(e.target.value))}
          className="w-28 rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-slate-100 focus:border-gold-500 focus:outline-none"
        />
      </span>
      {fieldErrors[key] && (
        <span className="mt-1 block text-xs text-red-400">
          {fieldErrors[key]}
        </span>
      )}
    </label>
  );

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Ask Socrates costs</h1>
          <p className="text-sm text-slate-400">
            Every answer is priced from the API&apos;s own usage: fresh input,
            cache writes and reads, output, and web searches. USD, Toronto days.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => load(false)}
            disabled={loading}
          >
            Reload
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => load(true)}
            disabled={loading}
          >
            Re-read Anthropic&apos;s bill
          </Button>
        </div>
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
      {loading && !data && <p className="text-sm text-slate-400">Loading…</p>}

      {s && data && form && (
        <>
          <section
            className={`rounded-lg border p-4 ${LEVEL_STYLE[s.master_switch ? s.governor.level : "off"]}`}
          >
            <div className="font-semibold">
              {s.master_switch
                ? LEVEL_LABEL[s.governor.level]
                : "Web tools off at the master switch"}
            </div>
            <p className="mt-1 text-sm">
              {s.master_switch
                ? s.governor.reason ||
                  `Each answer may use ${data.settings.max_searches} searches and ${data.settings.max_fetches} fetches.`
                : "SOCRATES_WEB_TOOLS is not set to 1 in the server .env, so no answer gets the web tools whatever the settings below say."}
            </p>
            <div className="mt-4 grid gap-4 md:grid-cols-2">
              <BudgetBar
                label="Web spend today"
                spent={s.governor.day_spent}
                budget={data.settings.daily_budget_usd}
                pct={s.governor.day_pct}
                stepDown={data.settings.step_down_pct}
              />
              <BudgetBar
                label="Web spend this month"
                spent={s.governor.month_spent}
                budget={data.settings.monthly_budget_usd}
                pct={s.governor.month_pct}
                stepDown={data.settings.step_down_pct}
              />
            </div>
          </section>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <StatTile
              variant="compact"
              label="Today"
              value={usd(s.today.cost)}
              sub={`${s.today.answers} answers · web ${usd(s.today.web_cost)}`}
            />
            <StatTile
              variant="compact"
              label="Last 7 days"
              value={usd(s.last_7_days.cost)}
              sub={`${s.last_7_days.answers} answers · web ${usd(s.last_7_days.web_cost)}`}
            />
            <StatTile
              variant="compact"
              label="This month"
              value={usd(s.month_to_date.cost)}
              sub={`web ${usd(s.month_to_date.web_cost)} · ${s.month_to_date.searches} searches`}
            />
            <StatTile
              variant="compact"
              label="Month-end at this pace"
              value={
                s.projected_month ? usd(s.projected_month.cost) : "after day 1"
              }
              sub={
                s.projected_month
                  ? `web ${usd(s.projected_month.web_cost)}`
                  : undefined
              }
            />
            <StatTile
              variant="compact"
              label="Avg answer with the web"
              value={usd(s.with_web.avg_cost, 3)}
              sub={`${s.with_web.answers} answers, 30 days`}
            />
            <StatTile
              variant="compact"
              label="Avg answer without"
              value={usd(s.without_web.avg_cost, 3)}
              sub={`${s.without_web.answers} answers, 30 days`}
            />
            <StatTile
              variant="compact"
              label="Prompt tokens from cache"
              value={
                s.without_web.cache_read_share === null
                  ? "–"
                  : `${s.without_web.cache_read_share}%`
              }
              sub="without the web, 30 days"
            />
            <StatTile
              variant="compact"
              label="Avg prompt, web answer"
              value={s.with_web.avg_prompt_tokens.toLocaleString("en-US")}
              sub={`${s.with_web.avg_output_tokens.toLocaleString("en-US")} output tokens`}
            />
          </div>
          {/* A preset check (manage.py check_socrates_presets): the owner
              asking every chip on the site. In the totals above; kept out of
              the web budget and the averages. Absent until one has run. */}
          {(s.preset_checks?.month_to_date.answers ?? 0) > 0 && (
            <p className="text-sm text-slate-400">
              Preset checks this month:{" "}
              <span className="text-slate-200">
                {usd(s.preset_checks!.month_to_date.cost)}
              </span>{" "}
              over {s.preset_checks!.month_to_date.answers} answers (
              {s.preset_checks!.month_to_date.web_answers} with the web). In the
              totals above; not counted toward the web budget or the per-answer
              averages.
            </p>
          )}
          {s.unpriced_answers > 0 && (
            <p className="text-sm text-amber-400">
              {s.unpriced_answers} answer(s) in the last 30 days ran on a model
              missing from the price table (core/socrates_costs.py PRICES) and
              count as $0.
            </p>
          )}

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-1 font-semibold">Controls</h2>
            <p className="mb-4 text-xs text-slate-400">
              The next question uses what is saved here; no restart. Budgets
              cover the whole cost of the answers that used the web. From the
              step-down share of either budget, answers get the reduced
              allowance; at 100% the web tools are off until midnight (daily) or
              the 1st (monthly). Each crossing emails the superusers once.
            </p>
            <div className="grid gap-5 md:grid-cols-2 lg:grid-cols-4">
              <label className="block text-sm">
                <span className="mb-1 block text-slate-300">
                  Who gets the web tools
                </span>
                <select
                  className="w-full rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-slate-100 focus:border-gold-500 focus:outline-none"
                  value={form.web_access}
                  onChange={(e) => set("web_access", e.target.value)}
                >
                  {data.settings.web_access_choices.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </select>
                {fieldErrors.web_access && (
                  <span className="mt-1 block text-xs text-red-400">
                    {fieldErrors.web_access}
                  </span>
                )}
              </label>
              <div className="space-y-3">
                {numberInput("max_searches", "Searches per answer", {
                  min: 0,
                  max: 5,
                })}
                {numberInput("max_fetches", "Page reads per answer", {
                  min: 0,
                  max: 5,
                })}
              </div>
              <div className="space-y-3">
                {numberInput("reduced_searches", "Searches when reduced", {
                  min: 0,
                  max: 5,
                })}
                {numberInput("reduced_fetches", "Page reads when reduced", {
                  min: 0,
                  max: 5,
                })}
              </div>
              <div className="space-y-3">
                {numberInput("daily_budget_usd", "Daily web budget", {
                  step: "0.50",
                  min: 0.1,
                  max: 100,
                  prefix: "$",
                })}
                {numberInput("monthly_budget_usd", "Monthly web budget", {
                  step: "5",
                  min: 1,
                  max: 1000,
                  prefix: "$",
                })}
                {numberInput("step_down_pct", "Step down at (% of budget)", {
                  min: 50,
                  max: 99,
                })}
              </div>
            </div>
            <div className="mt-5 flex flex-wrap items-center gap-3">
              <Button size="sm" onClick={save} disabled={saving}>
                {saving ? "Saving…" : "Save"}
              </Button>
              {saveMsg && (
                <span className="text-sm text-slate-300">{saveMsg}</span>
              )}
              {data.settings.updated_by && data.settings.updated_at && (
                <span className="text-xs text-slate-500">
                  Last changed by {data.settings.updated_by},{" "}
                  {data.settings.updated_at.slice(0, 16).replace("T", " ")}
                </span>
              )}
            </div>
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-1 font-semibold">Anthropic&apos;s own bill</h2>
            {!a?.available ? (
              <p className="text-sm text-slate-400">
                Not checked: {a?.reason || a?.error || "unavailable"}. An Admin
                API key, or a personal key not scoped to a workspace, in
                ANTHROPIC_ADMIN_API_KEY in the server .env turns this on.
              </p>
            ) : (
              <>
                <p className="mb-3 text-xs text-slate-400">
                  From Anthropic&apos;s cost report, complete UTC days only
                  (data as of{" "}
                  {a.data_refreshed_at
                    ? a.data_refreshed_at.slice(0, 16).replace("T", " ")
                    : "–"}{" "}
                  UTC). {a.model} is used by Socrates alone, so its rows are
                  Socrates&apos; bill.
                </p>
                <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
                  <StatTile
                    variant="compact"
                    label={`Socrates, ${a.compared_days ?? 0} days (Anthropic)`}
                    value={usd(a.anthropic_socrates)}
                  />
                  <StatTile
                    variant="compact"
                    label="Same days, our ledger"
                    value={usd(a.ledger_socrates)}
                    sub={
                      a.difference_pct === null ||
                      a.difference_pct === undefined
                        ? undefined
                        : `${a.difference_pct > 0 ? "+" : ""}${a.difference_pct}% vs Anthropic`
                    }
                  />
                  <StatTile
                    variant="compact"
                    label="Whole account, 30 days"
                    value={usd(a.org_30d)}
                  />
                  <StatTile
                    variant="compact"
                    label={`Whole account, ${a.org_month_label ?? "month"}`}
                    value={usd(a.org_month)}
                  />
                </div>
                {(a.compared ?? []).length === 0 ? (
                  <p className="text-sm text-slate-400">
                    No complete UTC day with ledger rows to compare yet; the
                    ledger&apos;s first day is partial and is skipped.
                  </p>
                ) : (
                  <table className="mb-4 w-full max-w-xl text-sm">
                    <thead>
                      <tr className="text-left text-xs uppercase text-slate-400">
                        <th className="py-1 pr-2">UTC day</th>
                        <th className="py-1 pr-2 text-right">Anthropic</th>
                        <th className="py-1 pr-2 text-right">of it search</th>
                        <th className="py-1 text-right">Ledger</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(a.compared ?? []).map((c) => (
                        <tr
                          key={c.date}
                          className="border-t border-slate-700/60"
                        >
                          <td className="py-1 pr-2 tabular-nums">{c.date}</td>
                          <td className="py-1 pr-2 text-right tabular-nums">
                            {usd(c.anthropic)}
                          </td>
                          <td className="py-1 pr-2 text-right tabular-nums">
                            {usd(c.anthropic_web_search)}
                          </td>
                          <td className="py-1 text-right tabular-nums">
                            {usd(c.ledger)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <h3 className="mb-1 text-sm font-semibold">
                  Whole account by model, 30 days
                </h3>
                <ul className="space-y-0.5 text-sm">
                  {(a.by_model ?? []).map((m) => (
                    <li key={m.model} className="flex max-w-md justify-between">
                      <span className="font-mono text-xs">{m.model}</span>
                      <span className="tabular-nums">{usd(m.cost)}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-2 font-semibold">Last 14 days</h2>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[480px] text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase text-slate-400">
                    <th className="py-1 pr-2">Day</th>
                    <th className="py-1 pr-2 text-right">Answers</th>
                    <th className="py-1 pr-2 text-right">Cost</th>
                    <th className="py-1 pr-2 text-right">With web</th>
                    <th className="py-1 pr-2 text-right">Web cost</th>
                    <th className="py-1 text-right">Searches</th>
                  </tr>
                </thead>
                <tbody>
                  {[...s.by_day].reverse().map((d) => (
                    <tr key={d.date} className="border-t border-slate-700/60">
                      <td className="py-1 pr-2 tabular-nums">{d.date}</td>
                      <td className="py-1 pr-2 text-right tabular-nums">
                        {d.answers}
                      </td>
                      <td className="py-1 pr-2 text-right tabular-nums">
                        {usd(d.cost)}
                      </td>
                      <td className="py-1 pr-2 text-right tabular-nums">
                        {d.web_answers}
                      </td>
                      <td className="py-1 pr-2 text-right tabular-nums">
                        {usd(d.web_cost)}
                      </td>
                      <td className="py-1 text-right tabular-nums">
                        {d.searches}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-2 font-semibold">
              Most expensive answers, last 30 days
            </h2>
            {s.most_expensive.length === 0 ? (
              <p className="text-sm text-slate-400">No answers yet.</p>
            ) : (
              <ul className="divide-y divide-slate-700/60">
                {s.most_expensive.map((r) => (
                  <li key={r.id} className="py-2 text-sm">
                    <div className="flex flex-wrap items-baseline gap-x-3 text-xs text-slate-400">
                      <span className="font-semibold tabular-nums text-slate-100">
                        {usd(r.cost, 3)}
                      </span>
                      <span>{r.when.slice(0, 16).replace("T", " ")}</span>
                      <span>
                        {r.searches} searches · {r.fetches} reads · {r.calls}{" "}
                        API calls
                      </span>
                      {r.outcome !== "ok" && <span>{r.outcome}</span>}
                      {r.source !== "chat" && <span>{r.source}</span>}
                      {r.user && (
                        <span>
                          {r.user}
                          {r.tier ? ` (${r.tier})` : ""}
                        </span>
                      )}
                    </div>
                    <div className="font-medium">
                      {r.question || "(no question stored)"}
                    </div>
                    <div className="font-mono text-xs text-slate-400">
                      {r.tools.join(", ") || "no tools"}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
