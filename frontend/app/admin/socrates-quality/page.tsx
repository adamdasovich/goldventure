"use client";

/**
 * Admin: Ask Socrates quality. The numbers the Monday mail carries
 * (core/socrates_quality.py), on a page with a window picker: answers,
 * users, speed, rounds, each tool's calls / empty results / errors, the
 * answers that said "I could not find", the questions asked more than
 * once, and the slowest turns. Reads /api/admin/socrates-quality/.
 */

import React, { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { authHeader } from "@/lib/insidersAdmin";

interface ToolRow {
  tool: string;
  calls: number;
  empty: number;
  errors: number;
  avg_seconds: number;
}
interface NegativeRow {
  when: string;
  question: string;
  tools: string[];
  answer: string;
  duration_ms: number | null;
  rounds: number | null;
}
interface RepeatRow {
  question: string;
  times: number;
}
interface SlowRow {
  id: number;
  duration_ms: number;
  rounds: number | null;
  tools_called: string[];
}
interface Stats {
  days: number;
  since: string;
  answers: number;
  users: number;
  negative_answers: number;
  avg_duration_ms: number;
  avg_rounds: number;
  avg_input_tokens: number;
  avg_output_tokens: number;
  rounds_histogram: Record<string, number>;
  tools: ToolRow[];
  negatives: NegativeRow[];
  repeated_questions: RepeatRow[];
  slowest: SlowRow[];
  text: string;
}

const secs = (ms: number | null | undefined) =>
  ms === null || ms === undefined ? "–" : `${(ms / 1000).toFixed(1)} s`;

export default function SocratesQualityAdminPage() {
  const { user } = useAuth();
  const [stats, setStats] = useState<Stats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [days, setDays] = useState(7);
  const [showText, setShowText] = useState(false);

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  // Changing the window shows the spinner and clears the old error in the
  // same render; the effect below only starts the request (the page starts
  // in the loading state).
  const [fetchedDays, setFetchedDays] = useState(days);
  if (fetchedDays !== days) {
    setFetchedDays(days);
    setLoading(true);
    setError(null);
  }

  // The request itself: state is set only in its handlers. load() below
  // adds the spinner for the refresh button.
  const fetchStats = useCallback(
    () =>
      fetch(`${apiBase}/admin/socrates-quality/?days=${days}`, {
        headers: authHeader(),
        cache: "no-store",
      })
        .then(async (res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setStats(await res.json());
        })
        .catch((err) => {
          setError(err instanceof Error ? err.message : "Failed to load");
        })
        .finally(() => setLoading(false)),
    [apiBase, days],
  );

  const load = () => {
    setLoading(true);
    setError(null);
    return fetchStats();
  };

  useEffect(() => {
    fetchStats();
  }, [fetchStats]);

  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );
  }

  const histogram = Object.entries(stats?.rounds_histogram ?? {})
    .map(([k, v]) => [Number(k), v] as const)
    .filter(([k]) => Number.isFinite(k))
    .sort((a, b) => a[0] - b[0]);
  const maxRounds = Math.max(1, ...histogram.map(([, v]) => v));

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Ask Socrates quality</h1>
          <p className="text-sm text-slate-400">
            Every answer stores its duration, tool rounds, tokens and whether it
            came back empty-handed. These are the Monday mail&apos;s numbers on
            demand.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            className="rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-gold-500 focus:outline-none"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {[1, 7, 14, 30, 90].map((d) => (
              <option key={d} value={d}>
                last {d} day{d === 1 ? "" : "s"}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="secondary"
            onClick={load}
            disabled={loading}
          >
            Reload
          </Button>
        </div>
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
      {loading && !stats && <p className="text-sm text-slate-400">Loading…</p>}

      {stats && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
            <Tile label="Answers" value={stats.answers} />
            <Tile label="People asking" value={stats.users} />
            <Tile
              label="Empty-handed"
              value={`${stats.negative_answers}${stats.answers ? ` (${Math.round((100 * stats.negative_answers) / stats.answers)}%)` : ""}`}
            />
            <Tile label="Avg answer time" value={secs(stats.avg_duration_ms)} />
            <Tile label="Avg tool rounds" value={stats.avg_rounds} />
            <Tile
              label="Avg input tokens"
              value={stats.avg_input_tokens.toLocaleString("en-US")}
            />
            <Tile
              label="Avg output tokens"
              value={stats.avg_output_tokens.toLocaleString("en-US")}
            />
          </div>

          <section className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
              <h2 className="mb-2 font-semibold">Tools</h2>
              <p className="mb-3 text-xs text-slate-400">
                Calls in the window, how many found nothing, how many errored,
                and the average seconds a call took. A tool that is often empty
                is being asked the wrong question or holds no data.
              </p>
              {stats.tools.length === 0 ? (
                <p className="text-sm text-slate-400">No tool calls yet.</p>
              ) : (
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs uppercase text-slate-400">
                      <th className="py-1 pr-2">Tool</th>
                      <th className="py-1 pr-2 text-right">Calls</th>
                      <th className="py-1 pr-2 text-right">Empty</th>
                      <th className="py-1 pr-2 text-right">Errors</th>
                      <th className="py-1 text-right">Avg s</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.tools.map((t) => (
                      <tr key={t.tool} className="border-t border-slate-700/60">
                        <td className="py-1 pr-2 font-mono text-xs">
                          {t.tool}
                        </td>
                        <td className="py-1 pr-2 text-right tabular-nums">
                          {t.calls}
                        </td>
                        <td
                          className={`py-1 pr-2 text-right tabular-nums ${t.empty ? "text-amber-400" : ""}`}
                        >
                          {t.empty}
                        </td>
                        <td
                          className={`py-1 pr-2 text-right tabular-nums ${t.errors ? "text-red-400" : ""}`}
                        >
                          {t.errors}
                        </td>
                        <td className="py-1 text-right tabular-nums">
                          {t.avg_seconds}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
              <h2 className="mb-2 font-semibold">Tool rounds per answer</h2>
              <p className="mb-3 text-xs text-slate-400">
                The cap is 8 with a nudge at 6. Answers at the cap were cut
                short.
              </p>
              {histogram.length === 0 ? (
                <p className="text-sm text-slate-400">No answers yet.</p>
              ) : (
                <ul className="space-y-1 text-sm">
                  {histogram.map(([rounds, count]) => (
                    <li key={rounds} className="flex items-center gap-2">
                      <span className="w-16 shrink-0 tabular-nums text-slate-300">
                        {rounds} round{rounds === 1 ? "" : "s"}
                      </span>
                      <span
                        className={`h-3 rounded ${rounds >= 8 ? "bg-red-400" : rounds >= 6 ? "bg-amber-400" : "bg-slate-500"}`}
                        style={{
                          width: `${Math.max(4, (100 * count) / maxRounds)}%`,
                        }}
                        aria-hidden="true"
                      />
                      <span className="tabular-nums text-slate-300">
                        {count}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
              <h3 className="mb-1 mt-5 text-sm font-semibold">
                Slowest answers
              </h3>
              {stats.slowest.length === 0 ? (
                <p className="text-sm text-slate-400">None.</p>
              ) : (
                <ul className="space-y-1 text-xs text-slate-300">
                  {stats.slowest.map((s) => (
                    <li key={s.id}>
                      <span className="tabular-nums">
                        {secs(s.duration_ms)}
                      </span>
                      {" · "}
                      {s.rounds ?? "?"} rounds
                      {" · "}
                      <span className="font-mono">
                        {(s.tools_called ?? []).join(", ") || "no tools"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-2 font-semibold">
              Answers that came back empty-handed ({stats.negatives.length})
            </h2>
            <p className="mb-3 text-xs text-slate-400">
              Answers that say they could not find something. Each one is either
              a data gap (the release has no body, the filing is not on file) or
              a tool asked the wrong way.
            </p>
            {stats.negatives.length === 0 ? (
              <p className="text-sm text-slate-400">None in the window.</p>
            ) : (
              <ul className="divide-y divide-slate-700/60">
                {stats.negatives.map((n, i) => (
                  <li key={`${n.when}-${i}`} className="py-2 text-sm">
                    <div className="flex flex-wrap items-baseline gap-x-3 text-xs text-slate-400">
                      <span>{n.when.slice(0, 16).replace("T", " ")}</span>
                      <span>{secs(n.duration_ms)}</span>
                      <span>{n.rounds ?? "?"} rounds</span>
                      <span className="font-mono">
                        {(n.tools ?? []).join(", ") || "no tools"}
                      </span>
                    </div>
                    <div className="font-medium">
                      {n.question || "(no question stored)"}
                    </div>
                    <div className="text-slate-300">{n.answer}</div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-2 font-semibold">
              Questions asked more than once
            </h2>
            {stats.repeated_questions.length === 0 ? (
              <p className="text-sm text-slate-400">None in the window.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {stats.repeated_questions.map((r) => (
                  <li key={r.question} className="flex gap-3">
                    <span className="w-10 shrink-0 tabular-nums text-slate-400">
                      {r.times}×
                    </span>
                    <span>{r.question}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <button
              type="button"
              className="text-sm text-gold-400 hover:underline"
              onClick={() => setShowText((v) => !v)}
            >
              {showText ? "Hide" : "Show"} the report as the Monday mail renders
              it
            </button>
            {showText && (
              <pre className="mt-3 overflow-x-auto whitespace-pre-wrap text-xs text-slate-300">
                {stats.text}
              </pre>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function Tile({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-3">
      <div className="text-xs uppercase tracking-wide text-slate-400">
        {label}
      </div>
      <div className="text-xl font-semibold">{value}</div>
    </div>
  );
}
