"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";

import ExportFilterForm from "@/components/data-exports/ExportFilterForm";
import ExportHistory from "@/components/data-exports/ExportHistory";
import UpgradeModal from "@/components/UpgradeModal";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import InfoTip from "@/components/ui/InfoTip";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { trackExport } from "@/lib/analytics";
import {
  dataExportsAPI,
  defaultValues,
  downloadExport,
  ExportRefused,
  toQuery,
  valuesFromHistory,
  type ExportCatalog,
  type ExportDefinition,
  type ExportHistoryRow,
  type FilterValues,
} from "@/lib/dataExportsApi";
import { formatBytes } from "@/lib/format";

/**
 * /data-exports: pick an export, set its filters, download it as CSV, see
 * what you downloaded. The catalog (GET /api/exports/) is public so a
 * signed-out visitor sees what an account unlocks; downloading needs an
 * account and, after the beta, Prospector. The limits are the server's
 * (docs/DATA_EXPORTS.md §2.5); the page shows them and passes the server's
 * own refusal text through.
 */

/** `help`: a refusal, so the line links to the guide's troubleshooting part. */
type Status = {
  tone: "ok" | "error" | "info";
  text: string;
  help?: boolean;
} | null;

const GUIDE = "/guides/data-exports";
const OPEN_TIP =
  " Opens in Excel with a double-click; in Google Sheets use File > Import.";
const OPEN_TIP_KEY = "jmi-export-open-tip";

/** True for a member's first three downloads in this browser, so the tip on
 *  opening the file shows while it helps and then stops. */
function takeOpenTip(): boolean {
  try {
    const n = Number(localStorage.getItem(OPEN_TIP_KEY) || 0);
    if (n >= 3) return false;
    localStorage.setItem(OPEN_TIP_KEY, String(n + 1));
    return true;
  } catch {
    return false;
  }
}

function viewOf(def: ExportDefinition, values: FilterValues): string {
  const v = values.view;
  return typeof v === "string" ? v : (Object.keys(def.columns)[0] ?? "");
}

export default function DataExportsClient() {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const { openLogin } = useAuthModal();
  const [catalog, setCatalog] = useState<ExportCatalog | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, FilterValues>>({});
  const [busy, setBusy] = useState<{ key: string; bytes: number } | null>(null);
  const [status, setStatus] = useState<Status>(null);
  const [history, setHistory] = useState<ExportHistoryRow[]>([]);
  // True until the first history fetch settles; later refreshes (after a
  // download) replace the rows in place without a loading state.
  const [historyLoading, setHistoryLoading] = useState(true);
  const [showUpgrade, setShowUpgrade] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const viewed = useRef(false);

  const loadCatalog = useCallback(() => {
    dataExportsAPI
      .catalog()
      .then((c) => {
        setCatalog(c);
        setValues((prev) => {
          const next = { ...prev };
          for (const e of c.exports)
            if (!next[e.key]) next[e.key] = defaultValues(e);
          return next;
        });
      })
      .catch(() => setLoadError("The export list could not be loaded."));
  }, []);

  const loadHistory = useCallback(() => {
    dataExportsAPI
      .history()
      .then((h) => {
        setHistory(h.results);
        setCatalog((c) => (c ? { ...c, usage: h.usage } : c));
      })
      .catch(() => setHistory([]))
      .finally(() => setHistoryLoading(false));
  }, []);

  useEffect(() => {
    if (authLoading) return;
    loadCatalog();
    if (isAuthenticated) loadHistory();
  }, [authLoading, isAuthenticated, loadCatalog, loadHistory]);

  useEffect(() => {
    if (catalog && !viewed.current) {
      viewed.current = true;
      trackExport("view", { signed_in: catalog.access.signed_in });
    }
  }, [catalog]);

  useEffect(() => () => abort.current?.abort(), []);

  const choose = (key: string) => {
    setSelected(key);
    setStatus(null);
    trackExport("select", { export: key });
    requestAnimationFrame(() =>
      panel.current?.scrollIntoView({ behavior: "smooth", block: "start" }),
    );
  };

  const definition = catalog?.exports.find((e) => e.key === selected) ?? null;
  const current = definition
    ? (values[definition.key] ?? defaultValues(definition))
    : null;

  const download = async () => {
    if (!catalog || !definition || !current) return;
    if (!catalog.access.signed_in) {
      trackExport("signin_prompt", { export: definition.key });
      openLogin();
      return;
    }
    if (!catalog.access.allowed) {
      setShowUpgrade(true);
      return;
    }
    const query = toQuery(definition, current);
    const controller = new AbortController();
    abort.current = controller;
    setBusy({ key: definition.key, bytes: 0 });
    setStatus(null);
    try {
      const { filename, bytes } = await downloadExport(
        definition.key,
        query,
        (p) => setBusy({ key: definition.key, bytes: p.bytes }),
        controller.signal,
      );
      setStatus({
        tone: "ok",
        text: `Saved ${filename} (${formatBytes(bytes)}).${takeOpenTip() ? OPEN_TIP : ""}`,
      });
      trackExport("download", {
        export: definition.key,
        has_params: query !== "",
      });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") {
        setStatus({ tone: "info", text: "Download cancelled." });
      } else if (e instanceof ExportRefused) {
        if (e.status === 403 && e.code === "upgrade_required") {
          setShowUpgrade(true);
        } else {
          setStatus({ tone: "error", text: e.message, help: true });
        }
        trackExport("refused", {
          export: definition.key,
          code: e.code ?? String(e.status),
        });
      } else {
        setStatus({
          tone: "error",
          text: "The download failed. Check your connection and try again.",
          help: true,
        });
      }
    } finally {
      setBusy(null);
      abort.current = null;
      loadHistory();
    }
  };

  const rerun = (row: ExportHistoryRow) => {
    const [key, view] = row.export_key.split(":");
    const def = catalog?.exports.find((e) => e.key === key);
    if (!def) return;
    const v = valuesFromHistory(def, row.filters);
    if (view) v.view = view;
    setValues((prev) => ({ ...prev, [key]: v }));
    trackExport("rerun", { export: key });
    choose(key);
    setStatus({
      tone: "info",
      text: "The same filters are loaded. Press Download when ready.",
    });
  };

  if (loadError) {
    return <p className="text-red-400">{loadError}</p>;
  }
  if (!catalog) {
    return <p className="text-slate-400">Loading exports…</p>;
  }

  const usage = catalog.usage;
  const view = definition && current ? viewOf(definition, current) : "";
  const columns = definition ? (definition.columns[view] ?? []) : [];
  const fullTextOn = Boolean(
    definition?.full_text_filter && current?.[definition.full_text_filter],
  );
  const notes = definition
    ? columns.filter((c) => definition.column_notes?.[c])
    : [];
  // From 80% of the day's files, say how many are left before the refusal.
  const left = usage && !usage.exempt ? usage.daily_max - usage.today : null;
  const lowToday =
    left !== null && usage !== null && left <= Math.ceil(usage.daily_max / 5);

  return (
    <div className="space-y-10">
      <section aria-label="Access" className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <Badge variant="gold">Prospector feature</Badge>
          <span className="text-sm text-slate-300">
            {catalog.access.beta
              ? "Free for every signed-in account during the beta."
              : "Included with Prospector."}
          </span>
          {!catalog.access.signed_in && (
            <>
              <Button size="sm" onClick={() => openLogin()}>
                Sign in to download
              </Button>
              {catalog.access.beta && (
                <span className="text-sm text-slate-400">
                  A free account downloads all {catalog.exports.length} exports
                  during the beta.
                </span>
              )}
            </>
          )}
        </div>
        <Link
          href={GUIDE}
          className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:text-gold-300 md:min-h-6"
        >
          How exports work →
        </Link>
        {usage && !usage.exempt && (
          <p className="flex flex-wrap items-center text-sm text-slate-400">
            <span>
              Today {usage.today} of {usage.daily_max} · This month{" "}
              {usage.month} of {usage.monthly_max} · Full text today{" "}
              {usage.fulltext_today} of {usage.fulltext_daily_max}
            </span>
            <InfoTip label="About these counts">
              Files you have downloaded. The day resets at midnight Eastern, the
              month on the 1st. Investor-tool CSVs count too; refused requests
              do not.
            </InfoTip>
          </p>
        )}
        {lowToday && left !== null && usage && (
          <p className="inline-block rounded-md border border-amber-500/50 bg-amber-500/10 px-3 py-1.5 text-sm text-amber-200">
            {left > 0
              ? `${left} file${left === 1 ? "" : "s"} left today.`
              : `Today's ${usage.daily_max} files are used. More at midnight Eastern.`}
          </p>
        )}
      </section>

      {usage?.suspended && (
        <p className="rounded-md border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300">
          Exports are suspended on this account
          {usage.suspended_until
            ? ` until ${new Date(usage.suspended_until).toLocaleString()}`
            : ""}
          . Write to us if you think this is a mistake.
        </p>
      )}

      <section aria-label="Exports">
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {catalog.exports.map((e) => {
            const on = e.key === selected;
            return (
              <li key={e.key}>
                <button
                  type="button"
                  onClick={() => choose(e.key)}
                  aria-pressed={on}
                  className={`flex h-full w-full flex-col rounded-lg border p-4 text-left transition-colors ${
                    on
                      ? "border-gold-500 bg-slate-800"
                      : "border-slate-700 bg-slate-800/50 hover:border-slate-500"
                  }`}
                >
                  <span className="font-semibold text-slate-100">
                    {e.title}
                  </span>
                  <span className="mt-1 text-sm text-slate-400">
                    {e.summary}
                  </span>
                  <span className="mt-3 text-xs text-slate-500">
                    {Object.values(e.columns)[0]?.length ?? 0} columns
                    {Object.keys(e.columns).length > 1
                      ? ` · ${Object.keys(e.columns).length} layouts`
                      : ""}
                  </span>
                  {e.covers && (
                    <span className="mt-1 text-xs text-slate-300">
                      Covers: {e.covers.charAt(0).toLowerCase()}
                      {e.covers.slice(1)}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <div ref={panel} className="scroll-mt-24">
        {definition && current && (
          <section
            aria-label={`${definition.title} options`}
            className="rounded-lg border border-slate-700 bg-slate-800/40 p-5"
          >
            <h2 className="text-xl font-semibold text-gold-400">
              {definition.title}
            </h2>
            <p className="mt-1 text-sm text-slate-400">{definition.summary}</p>

            <div className="mt-5">
              <ExportFilterForm
                definition={definition}
                values={current}
                disabled={busy !== null}
                onChange={(next) =>
                  setValues((prev) => ({ ...prev, [definition.key]: next }))
                }
              />
            </div>

            <details className="mt-5 text-sm text-slate-400">
              <summary className="cursor-pointer text-slate-300">
                Columns in this file ({columns.length})
              </summary>
              <p className="mt-2 leading-relaxed">{columns.join(" · ")}</p>
              {notes.length > 0 && (
                <dl className="mt-3 space-y-1 text-xs">
                  {notes.map((c) => (
                    <div key={c}>
                      <dt className="inline font-medium text-slate-300">
                        {c}:
                      </dt>{" "}
                      <dd className="inline">{definition.column_notes[c]}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </details>

            {fullTextOn && (
              <p className="mt-4 text-xs text-slate-400">
                Full text counts against today&apos;s{" "}
                {catalog.limits.fulltext_daily_max} full-text files
                {usage && !usage.exempt
                  ? ` (${usage.fulltext_today} of ${usage.fulltext_daily_max} used)`
                  : ""}
                , and holds up to{" "}
                {catalog.limits.fulltext_max_rows.toLocaleString()} releases
                unless you pick companies or your watchlist.
              </p>
            )}

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <Button
                onClick={download}
                disabled={busy !== null || usage?.suspended}
              >
                {busy ? "Preparing…" : "Download CSV"}
              </Button>
              {busy && (
                <>
                  <span
                    className="text-sm tabular-nums text-slate-300"
                    aria-live="polite"
                  >
                    {busy.bytes
                      ? `${formatBytes(busy.bytes)} received`
                      : "Starting…"}
                  </span>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => abort.current?.abort()}
                  >
                    Cancel
                  </Button>
                </>
              )}
              <Button
                variant="ghost"
                size="sm"
                disabled={busy !== null}
                onClick={() =>
                  setValues((prev) => ({
                    ...prev,
                    [definition.key]: defaultValues(definition),
                  }))
                }
              >
                Reset filters
              </Button>
            </div>
            {status && (
              <p
                role="status"
                className={`mt-4 text-sm ${
                  status.tone === "ok"
                    ? "text-emerald-400"
                    : status.tone === "error"
                      ? "text-red-400"
                      : "text-slate-300"
                }`}
              >
                {status.text}
                {status.help && (
                  <>
                    {" "}
                    <Link
                      href={`${GUIDE}#troubleshooting`}
                      className="inline-flex min-h-11 items-center text-gold-400 underline hover:text-gold-300 md:min-h-0"
                    >
                      What can I do?
                    </Link>
                  </>
                )}
              </p>
            )}
          </section>
        )}
      </div>

      {catalog.access.signed_in && (
        <section aria-label="Your exports">
          <h2 className="mb-3 text-lg font-semibold text-slate-100">
            Your exports
          </h2>
          <ExportHistory
            rows={history}
            loading={historyLoading}
            onRerun={rerun}
          />
        </section>
      )}

      <section
        aria-label="Limits"
        className="text-xs leading-relaxed text-slate-500"
      >
        Each account can download {catalog.limits.daily_max} files a day
        (midnight Eastern resets it) and {catalog.limits.monthly_max} a month,
        at most {catalog.limits.burst_per_minute} a minute, one at a time. Files
        carry no personal data: no biographies, contact details or insider
        names. Investor tool tables exported from the tools count toward the
        same daily total.
      </section>

      {showUpgrade && (
        <UpgradeModal
          onClose={() => setShowUpgrade(false)}
          feature="CSV data exports"
        />
      )}
    </div>
  );
}
