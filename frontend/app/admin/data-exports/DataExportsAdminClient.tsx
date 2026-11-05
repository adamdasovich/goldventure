"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import ActivityChart, {
  type ChartPoint,
  type ChartSeries,
} from "@/components/admin/data-exports/ActivityChart";
import LogSearch from "@/components/admin/data-exports/LogSearch";
import SuspendDialog from "@/components/admin/data-exports/SuspendDialog";
import { Button } from "@/components/ui/Button";
import InfoTip from "@/components/ui/InfoTip";
import StatTile from "@/components/ui/StatTile";
import { ago, formatBytes, formatMs, formatWhen } from "@/lib/format";
import {
  exportsAdminAPI,
  type ExportsSummary,
} from "@/lib/dataExportsAdminApi";

/**
 * Admin: data exports (docs/DATA_EXPORTS.md §4). Who downloads what, how
 * often, what is refused, which accounts look like abuse, and what it costs
 * the server; the log search below; suspend / lift per user. Reads
 * /api/admin/exports/* (core/views/exports_admin.py). Refreshes every 20 s
 * while "Live" is on and the tab is visible.
 */

const SERIES: ChartSeries[] = [
  { key: "served", label: "Served", color: "#b8860b" },
  { key: "refused", label: "Refused", color: "#6366f1" },
];
const WINDOWS = [1, 7, 30, 90];
const POLL_MS = 20_000;

const LIMIT_LABELS: Record<string, string> = {
  burst_per_minute: "Exports a minute, per user",
  daily_files: "Files a day, per user",
  monthly_files: "Files a month, per user",
  fulltext_daily: "Full-text release files a day",
  fulltext_max_rows: "Releases per full-text file (unfiltered)",
  lock_seconds: "Concurrency lock expiry (s)",
  alert_burst_refusals_per_hour: "Alert: burst refusals in an hour",
  alert_unfiltered_exports_per_day:
    "Alert: different unfiltered exports in 24 h",
  alert_new_account_hours: "Alert: account counts as new for (h)",
  alert_new_account_files: "Alert: files from a new account",
  alert_shared_ip_accounts: "Alert: accounts on one IP in 24 h",
};

/** When each alert rule trips (core/data_exports/limits.py), in the limits
 *  now in force, so a flag reads without the guide. */
function ruleNote(rule: string, l: Record<string, number>): string {
  switch (rule) {
    case "maximum":
      return `A request was refused at the daily (${l.daily_files}), monthly (${l.monthly_files}) or full-text (${l.fulltext_daily}) maximum. Usually a heavy but normal user.`;
    case "hammering":
      return `${l.alert_burst_refusals_per_hour} or more "too many a minute" refusals inside an hour. Often a script retrying in a loop.`;
    case "whole_database":
      return `${l.alert_unfiltered_exports_per_day} or more different exports downloaded unfiltered within 24 hours: someone copying the database.`;
    case "new_account":
      return `An account under ${l.alert_new_account_hours} hours old downloaded ${l.alert_new_account_files} or more files.`;
    case "shared_ip":
      return `${l.alert_shared_ip_accounts} or more member accounts downloaded from one IP address within 24 hours. An office, or one person with several accounts.`;
    default:
      return "";
  }
}

function Section({
  title,
  children,
  id,
}: {
  title: string;
  children: React.ReactNode;
  id?: string;
}) {
  return (
    <section
      id={id}
      className="scroll-mt-24 rounded-lg border border-slate-700 bg-slate-900 p-5"
    >
      <h2 className="mb-4 text-lg font-semibold text-slate-100">{title}</h2>
      {children}
    </section>
  );
}

export default function DataExportsAdminClient() {
  const params = useSearchParams();
  const initialUser = Number(params.get("user")) || null;
  const [days, setDays] = useState(30);
  const [data, setData] = useState<ExportsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState(true);
  const [updatedAt, setUpdatedAt] = useState<number>(0);
  const [logUser, setLogUser] = useState<number | null>(initialUser);
  const [suspendFor, setSuspendFor] = useState<{
    id: number;
    email: string;
  } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [logRefresh, setLogRefresh] = useState(0);
  const logsRef = useRef<HTMLDivElement | null>(null);

  // Changing the window shows the spinner in the same render; the effect
  // below only starts the request.
  const [fetchedDays, setFetchedDays] = useState(days);
  if (fetchedDays !== days) {
    setFetchedDays(days);
    setLoading(true);
  }

  const fetchSummary = useCallback(
    () =>
      exportsAdminAPI
        .summary(days)
        .then((d) => {
          setData(d);
          setError(null);
          setUpdatedAt(Date.now());
        })
        .catch((e) =>
          setError(e instanceof Error ? e.message : "Failed to load"),
        )
        .finally(() => setLoading(false)),
    [days],
  );

  useEffect(() => {
    fetchSummary();
  }, [fetchSummary]);

  useEffect(() => {
    if (!live) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        fetchSummary();
        setLogRefresh((n) => n + 1);
      }
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [live, fetchSummary]);

  // Where the page lands, once the summary is in (until then it is one line,
  // so the scroll position the browser brought from the last page or a
  // reload survives into the full page): the top, or with the alert mail's
  // ?user= link that user's log. Once only: every poll replaces `data`.
  const landed = useRef(false);
  useEffect(() => {
    if (!data || landed.current) return;
    landed.current = true;
    if (initialUser) logsRef.current?.scrollIntoView({ block: "start" });
    else window.scrollTo(0, 0);
  }, [initialUser, data]);

  const showLogs = (userId: number) => {
    setLogUser(userId);
    logsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const lift = async (userId: number, email: string) => {
    setNotice(null);
    try {
      await exportsAdminAPI.lift(userId);
      setNotice(`Exports restored for ${email}.`);
      fetchSummary();
    } catch (e) {
      setNotice(
        e instanceof Error ? e.message : "Could not lift the suspension.",
      );
    }
  };

  if (error && !data) {
    return (
      <div className="p-6 text-red-400">
        {error.includes("403") || error.toLowerCase().includes("superuser")
          ? "Superuser access required."
          : error}
      </div>
    );
  }
  if (!data) {
    return <div className="p-6 text-slate-400">Loading export activity…</div>;
  }

  // "x min ago" is measured from the summary's own clock, so a render
  // between polls does not drift.
  const now = new Date(data.now).getTime();
  const t = data.totals;
  const dayPoints: ChartPoint[] = data.daily.map((d, i) => {
    const date = new Date(`${d.date}T12:00:00`);
    const every = data.days <= 7 ? 1 : data.days <= 31 ? 7 : 14;
    return {
      label: date.toLocaleDateString(undefined, {
        weekday: "short",
        month: "short",
        day: "numeric",
      }),
      tick:
        i % every === 0
          ? date.toLocaleDateString(undefined, {
              month: "short",
              day: "numeric",
            })
          : undefined,
      values: { served: d.served, refused: d.refused },
      extra: [
        `${d.users} user${d.users === 1 ? "" : "s"}`,
        formatBytes(d.bytes),
        ...(d.errors ? [`${d.errors} failed`] : []),
      ],
    };
  });
  const hourPoints: ChartPoint[] = data.hourly.map((h, i) => {
    const hour = new Date(h.hour);
    return {
      label: hour.toLocaleString(undefined, {
        weekday: "short",
        hour: "numeric",
      }),
      tick:
        i % 6 === 0
          ? hour.toLocaleTimeString(undefined, { hour: "numeric" })
          : undefined,
      values: { served: h.served, refused: h.refused },
    };
  });
  const host = data.resources.host;

  return (
    <div className="space-y-6 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gold-400">Data exports</h1>
          <p className="mt-1 text-sm text-slate-400">
            Downloads, refusals and abuse watch. Days are Eastern; the limits
            are in <code>EXPORT_LIMITS</code>.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {WINDOWS.map((w) => (
            <Button
              key={w}
              size="sm"
              variant={w === days ? "primary" : "ghost"}
              onClick={() => setDays(w)}
            >
              {w === 1 ? "Today" : `${w} days`}
            </Button>
          ))}
          <label className="ml-2 flex min-h-[44px] items-center gap-2 text-sm text-slate-300 sm:min-h-0">
            <input
              type="checkbox"
              className="h-5 w-5 accent-amber-500"
              checked={live}
              onChange={(e) => setLive(e.target.checked)}
            />
            Live
          </label>
          <span className="text-xs text-slate-500">
            {loading
              ? "Updating…"
              : `Updated ${new Date(updatedAt || now).toLocaleTimeString()}`}
          </span>
        </div>
      </header>

      {notice && (
        <p
          role="status"
          className="rounded-md border border-slate-700 bg-slate-800 p-3 text-sm text-slate-200"
        >
          {notice}
        </p>
      )}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <StatTile
          label="Files today"
          value={t.today.served.toLocaleString()}
          sub={`${t.today.users} users`}
        />
        <StatTile
          label={`Files, ${data.days === 1 ? "today" : `${data.days} days`}`}
          value={t.window.served.toLocaleString()}
          sub={`${t.last_7_days.served.toLocaleString()} in 7 days`}
        />
        <StatTile
          label="Users exporting"
          value={t.window.users.toLocaleString()}
          sub="in the window"
        />
        <StatTile
          label="Data served"
          value={formatBytes(t.window.bytes)}
          sub={`${t.window.rows.toLocaleString()} rows`}
        />
        <StatTile
          label="Refused"
          value={t.window.refused.toLocaleString()}
          sub={t.window.errors ? `${t.window.errors} failed` : "no failures"}
        />
        <StatTile
          label="Running now"
          value={String(data.resources.in_flight)}
          sub={`${data.last_15_min} requests in 15 min`}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <Section title="Activity by day">
            <ActivityChart
              points={dayPoints}
              series={SERIES}
              title={`Exports served and refused per day, last ${data.days} days`}
            />
          </Section>
        </div>
        <Section title="Last 24 hours">
          <ActivityChart
            points={hourPoints}
            series={SERIES}
            height={140}
            title="Exports served and refused per hour, last 24 hours"
          />
          <h3 className="mb-2 mt-5 text-sm font-medium text-slate-300">
            Running now
          </h3>
          {data.live.length ? (
            <ul className="space-y-1 text-sm">
              {data.live.map((l) => (
                <li key={l.id} className="text-slate-300">
                  {l.title} · {l.user.email}{" "}
                  <span className="text-slate-500">({l.running_s} s)</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-500">Nothing in flight.</p>
          )}
        </Section>
      </div>

      <Section title="Abuse watch (last 24 hours)">
        {data.flags.length ? (
          <ul className="divide-y divide-slate-800">
            {data.flags.map((f, i) => (
              <li
                key={`${f.rule}-${i}`}
                className="flex flex-wrap items-center gap-3 py-3"
              >
                <span className="inline-flex items-center">
                  <span className="rounded-full border border-amber-500/50 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-300">
                    ⚠ {f.label}
                  </span>
                  <InfoTip label={`When "${f.label}" trips`}>
                    {ruleNote(f.rule, data.limits)}
                  </InfoTip>
                </span>
                <span className="text-sm text-slate-300">{f.detail}</span>
                <span className="flex flex-wrap gap-2">
                  {f.users.map((u) => (
                    <span
                      key={u.id}
                      className="inline-flex items-center gap-1 text-sm"
                    >
                      <span className="text-slate-200">{u.email}</span>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => showLogs(u.id)}
                      >
                        Logs
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setSuspendFor(u)}
                      >
                        Suspend
                      </Button>
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-400">
            No account tripped a rule in the last 24 hours. Each rule also mails
            the superusers, once a day per account.
          </p>
        )}
      </Section>

      <Section title="Most popular exports">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="py-2 pr-3 font-medium">Export</th>
                <th className="py-2 pr-3 font-medium">Share</th>
                <th className="py-2 pr-3 text-right font-medium">Files</th>
                <th className="py-2 pr-3 text-right font-medium">Users</th>
                <th className="py-2 pr-3 text-right font-medium">Rows</th>
                <th className="py-2 pr-3 text-right font-medium">Data</th>
                <th className="py-2 pr-3 text-right font-medium">Avg</th>
                <th className="py-2 pr-3 text-right font-medium">p95</th>
                <th className="py-2 text-right font-medium">
                  Refused / failed
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {data.exports.map((e) => (
                <tr key={e.export_key}>
                  <td className="py-2 pr-3 text-slate-200">{e.title}</td>
                  <td className="py-2 pr-3">
                    <div className="flex items-center gap-2">
                      <div className="h-2 w-24 rounded-full bg-slate-800">
                        <div
                          className="h-2 rounded-full"
                          style={{
                            width: `${Math.round(e.share * 100)}%`,
                            background: "#b8860b",
                          }}
                        />
                      </div>
                      <span className="text-xs tabular-nums text-slate-400">
                        {Math.round(e.share * 100)}%
                      </span>
                    </div>
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {e.served}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {e.users}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {e.rows.toLocaleString()}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {formatBytes(e.bytes)}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums text-slate-400">
                    {formatMs(e.avg_ms)}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums text-slate-400">
                    {formatMs(e.p95_ms)}
                  </td>
                  <td className="py-2 text-right tabular-nums text-slate-400">
                    {e.refused} / {e.errors}
                  </td>
                </tr>
              ))}
              {!data.exports.length && (
                <tr>
                  <td colSpan={9} className="py-6 text-center text-slate-500">
                    No exports in this window.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Users">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[900px] text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-400">
              <tr>
                <th className="py-2 pr-3 font-medium">User</th>
                <th className="py-2 pr-3 text-right font-medium">Today</th>
                <th className="py-2 pr-3 text-right font-medium">Window</th>
                <th className="py-2 pr-3 text-right font-medium">Data</th>
                <th className="py-2 pr-3 text-right font-medium">Refused</th>
                <th className="py-2 pr-3 font-medium">Mostly</th>
                <th className="py-2 pr-3 font-medium">Last</th>
                <th className="py-2 pr-3 text-right font-medium">IPs</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {data.users.map((u) => (
                <tr key={u.id} className="align-top">
                  <td className="py-2 pr-3">
                    <div className="text-slate-200">{u.email}</div>
                    <div className="text-xs text-slate-500">
                      {u.name} · joined{" "}
                      {new Date(u.joined).toLocaleDateString()}
                      {u.is_staff ? " · staff" : ""}
                    </div>
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {u.today}
                    <span className="text-xs text-slate-500">
                      {" "}
                      / {data.limits.daily_files}
                    </span>
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {u.served}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {formatBytes(u.bytes)}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {u.refused}
                  </td>
                  <td className="py-2 pr-3 text-xs text-slate-400">
                    {u.top_exports.join(", ")}
                  </td>
                  <td className="py-2 pr-3 text-xs text-slate-400">
                    {ago(u.last_at, now)}
                  </td>
                  <td className="py-2 pr-3 text-right tabular-nums">{u.ips}</td>
                  <td className="py-2 pr-3 text-xs">
                    {u.suspended ? (
                      <span className="text-red-400">
                        Suspended
                        {u.suspended_until
                          ? ` until ${new Date(u.suspended_until).toLocaleString()}`
                          : ""}
                      </span>
                    ) : u.flags.length ? (
                      <span className="text-amber-300">
                        ⚠ {u.flags.length} flag(s)
                      </span>
                    ) : (
                      <span className="text-slate-500">OK</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap py-2 text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => showLogs(u.id)}
                    >
                      Logs
                    </Button>
                    {!u.is_staff &&
                      (u.suspended ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => lift(u.id, u.email)}
                        >
                          Lift
                        </Button>
                      ) : (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setSuspendFor(u)}
                        >
                          Suspend
                        </Button>
                      ))}
                  </td>
                </tr>
              ))}
              {!data.users.length && (
                <tr>
                  <td colSpan={10} className="py-6 text-center text-slate-500">
                    Nobody exported in this window.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {data.suspensions.length > 0 && (
          <div className="mt-5">
            <h3 className="mb-2 text-sm font-medium text-slate-300">
              Suspended now
            </h3>
            <ul className="space-y-2 text-sm">
              {data.suspensions.map((s) => (
                <li
                  key={s.user.id}
                  className="flex flex-wrap items-center gap-3"
                >
                  <span className="text-slate-200">{s.user.email}</span>
                  <span className="text-xs text-slate-400">
                    {s.until
                      ? `until ${new Date(s.until).toLocaleString()}`
                      : "until lifted"}
                    {s.reason ? ` · ${s.reason}` : ""}
                    {s.created_by ? ` · by ${s.created_by}` : ""}
                  </span>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => lift(s.user.id, s.user.email)}
                  >
                    Lift
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </Section>

      <div className="grid gap-6 xl:grid-cols-2">
        <Section title="Server and cost">
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
            <dt className="text-slate-400">Load (1 / 5 min)</dt>
            <dd className="tabular-nums text-slate-200">
              {host.load1 ?? "–"} / {host.load5 ?? "–"}{" "}
              <span className="text-xs text-slate-500">
                on {host.cpu_count} cores
              </span>
            </dd>
            <dt className="text-slate-400">Memory available</dt>
            <dd className="tabular-nums text-slate-200">
              {host.mem_available_mb !== null && host.mem_total_mb
                ? `${(host.mem_available_mb / 1024).toFixed(1)} of ${(host.mem_total_mb / 1024).toFixed(1)} GB`
                : "–"}
            </dd>
            <dt className="text-slate-400">Memory pressure (PSI some, 60 s)</dt>
            <dd className="tabular-nums text-slate-200">
              {host.memory_psi_some_avg60 ?? "–"}
            </dd>
            <dt className="text-slate-400">Swap used</dt>
            <dd className="tabular-nums text-slate-200">
              {host.swap_used_mb !== null ? `${host.swap_used_mb} MB` : "–"}
            </dd>
            <dt className="text-slate-400">Export time today</dt>
            <dd className="tabular-nums text-slate-200">
              {formatMs(data.resources.busy_ms_today)}
            </dd>
            <dt className="text-slate-400">Export time in the window</dt>
            <dd className="tabular-nums text-slate-200">
              {formatMs(data.resources.busy_ms_window)}
            </dd>
          </dl>
          <h3 className="mb-2 mt-5 text-sm font-medium text-slate-300">
            Slowest exports in the window
          </h3>
          {data.resources.slowest.length ? (
            <ul className="space-y-1 text-xs text-slate-400">
              {data.resources.slowest.map((s) => (
                <li key={s.id}>
                  <span className="tabular-nums text-slate-200">
                    {formatMs(s.duration_ms)}
                  </span>{" "}
                  · {s.title} · {s.rows.toLocaleString()} rows ·{" "}
                  {formatBytes(s.bytes)} · {s.user} ·{" "}
                  {formatWhen(s.started_at, true)}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-500">None yet.</p>
          )}
          <p className="mt-4 text-xs text-slate-500">
            The host readings are this moment&apos;s (core/resource_guard.py).
            Export time is the request time from the first query to the last
            byte.
          </p>
        </Section>

        <Section title="Limits in force">
          <dl className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-2 text-sm">
            {Object.entries(data.limits).map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-slate-400">{LIMIT_LABELS[k] ?? k}</dt>
                <dd className="text-right tabular-nums text-slate-200">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-4 text-xs text-slate-500">
            Change one with its <code>EXPORT_*</code> variable in the server
            .env and a gunicorn reload. Staff and superusers are logged, never
            limited.
          </p>
        </Section>
      </div>

      <div ref={logsRef} className="scroll-mt-24">
        <Section title="Download log">
          <LogSearch
            catalog={data.catalog}
            userId={logUser}
            onClearUser={() => setLogUser(null)}
            onSuspend={setSuspendFor}
            refreshKey={logRefresh}
          />
        </Section>
      </div>

      {suspendFor && (
        <SuspendDialog
          user={suspendFor}
          onClose={() => setSuspendFor(null)}
          onDone={(message) => {
            setSuspendFor(null);
            setNotice(message);
            fetchSummary();
          }}
        />
      )}
    </div>
  );
}
