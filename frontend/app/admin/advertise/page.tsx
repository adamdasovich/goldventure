"use client";

/**
 * Admin: the rate card the /advertise media kit quotes. Prices are CAD,
 * whole dollars; the terms and what each buys are fixed in the backend
 * (core/advertising.py CORE_SHACK_RATES). A save clears the API cache, and
 * /advertise re-renders within a minute. Reads and writes
 * /api/admin/advertise/rates/.
 */

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button, buttonClasses } from "@/components/ui/Button";
import { authorizedFetch } from "@/lib/api";

interface Term {
  term: string;
  buys: string;
  founding: number;
  list: number;
}
interface Rates {
  currency: string;
  core_shack: Term[];
  make_good_impressions: number;
  list_rate_engaged_sessions: number;
  directory_founding: number;
}
interface Payload {
  rates: Rates;
  defaults: Rates;
  updated_at: string | null;
  updated_by: string | null;
}

const fmt = (v: number) => v.toLocaleString("en-CA");

export default function AdvertiseRatesAdminPage() {
  const { user } = useAuth();
  const [data, setData] = useState<Payload | null>(null);
  const [form, setForm] = useState<Rates | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const apply = (payload: Payload) => {
    setData(payload);
    setForm(structuredClone(payload.rates));
  };

  const load = useCallback(
    () =>
      authorizedFetch("/admin/advertise/rates/")
        .then(async (res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          apply(await res.json());
        })
        .catch((err) =>
          setError(err instanceof Error ? err.message : "Failed to load"),
        )
        .finally(() => setLoading(false)),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  const save = async () => {
    if (!form) return;
    setSaving(true);
    setSaveMsg(null);
    setFieldErrors({});
    try {
      const res = await authorizedFetch("/admin/advertise/rates/", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          core_shack: form.core_shack.map(({ term, founding, list }) => ({
            term,
            founding,
            list,
          })),
          make_good_impressions: form.make_good_impressions,
          list_rate_engaged_sessions: form.list_rate_engaged_sessions,
          directory_founding: form.directory_founding,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setFieldErrors(body.errors ?? {});
        setSaveMsg("Not saved: fix the fields marked below.");
        return;
      }
      apply(body);
      setSaveMsg("Saved. /advertise shows the new rates within a minute.");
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

  const setPrice = (term: string, key: "founding" | "list", value: string) =>
    setForm((f) =>
      f
        ? {
            ...f,
            core_shack: f.core_shack.map((r) =>
              r.term === term ? { ...r, [key]: Number(value) } : r,
            ),
          }
        : f,
    );
  const setField = (
    key:
      | "make_good_impressions"
      | "list_rate_engaged_sessions"
      | "directory_founding",
    value: string,
  ) => setForm((f) => (f ? { ...f, [key]: Number(value) } : f));

  const input = (
    value: number,
    onChange: (v: string) => void,
    err: string | undefined,
    label: string,
    prefix?: string,
  ) => (
    <span className="block">
      <span className="flex items-center gap-1">
        {prefix && <span className="text-slate-400">{prefix}</span>}
        <input
          type="number"
          inputMode="numeric"
          min={0}
          step={1}
          aria-label={label}
          value={String(value)}
          onChange={(e) => onChange(e.target.value)}
          className="w-28 rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-right tabular-nums text-slate-100 focus:border-gold-500 focus:outline-none"
        />
      </span>
      {err && <span className="mt-1 block text-xs text-red-400">{err}</span>}
    </span>
  );

  const defaults = data?.defaults;
  const changed = (term: string, key: "founding" | "list", v: number) => {
    const d = defaults?.core_shack.find((r) => r.term === term);
    return d ? d[key] !== v : false;
  };

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Advertising rates</h1>
          <p className="text-sm text-slate-400">
            What the{" "}
            <Link href="/advertise" className="text-gold-300 underline">
              media kit
            </Link>{" "}
            quotes. CAD, whole dollars. A save shows on the page within a
            minute.
          </p>
        </div>
        <Link href="/advertise" className={buttonClasses("secondary", "sm")}>
          Open the media kit
        </Link>
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
      {loading && !data && <p className="text-sm text-slate-400">Loading…</p>}

      {form && defaults && (
        <>
          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-1 font-semibold">The Core Shack</h2>
            <p className="mb-4 text-xs text-slate-400">
              Founding rates go to the first buyers; list rates apply once the
              traffic level below is met. A founding price cannot exceed its
              list price.
            </p>
            {fieldErrors.core_shack && (
              <p className="mb-2 text-xs text-red-400">
                {fieldErrors.core_shack}
              </p>
            )}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[520px] text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase text-slate-400">
                    <th className="py-1 pr-3">Term</th>
                    <th className="py-1 pr-3">Buys</th>
                    <th className="py-1 pr-3">Founding</th>
                    <th className="py-1">List</th>
                  </tr>
                </thead>
                <tbody>
                  {form.core_shack.map((r) => (
                    <tr
                      key={r.term}
                      className="border-t border-slate-700/60 align-top"
                    >
                      <td className="py-2 pr-3 font-medium text-slate-100">
                        {r.term}
                      </td>
                      <td className="py-2 pr-3 text-slate-300">{r.buys}</td>
                      <td className="py-2 pr-3">
                        {input(
                          r.founding,
                          (v) => setPrice(r.term, "founding", v),
                          fieldErrors[`${r.term}.founding`],
                          `${r.term} founding price`,
                          "C$",
                        )}
                        {changed(r.term, "founding", r.founding) && (
                          <span className="mt-1 block text-xs text-slate-500">
                            default C$
                            {fmt(
                              defaults.core_shack.find((d) => d.term === r.term)
                                ?.founding ?? 0,
                            )}
                          </span>
                        )}
                      </td>
                      <td className="py-2">
                        {input(
                          r.list,
                          (v) => setPrice(r.term, "list", v),
                          fieldErrors[`${r.term}.list`],
                          `${r.term} list price`,
                          "C$",
                        )}
                        {changed(r.term, "list", r.list) && (
                          <span className="mt-1 block text-xs text-slate-500">
                            default C$
                            {fmt(
                              defaults.core_shack.find((d) => d.term === r.term)
                                ?.list ?? 0,
                            )}
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
            <h2 className="mb-4 font-semibold">Terms on the page</h2>
            <div className="grid gap-5 md:grid-cols-3">
              <label className="block text-sm">
                <span className="mb-1 block text-slate-300">
                  Make-good below (card impressions a week)
                </span>
                {input(
                  form.make_good_impressions,
                  (v) => setField("make_good_impressions", v),
                  fieldErrors.make_good_impressions,
                  "Make-good threshold",
                )}
                <span className="mt-1 block text-xs text-slate-500">
                  A week under this is followed by a free one.
                </span>
              </label>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-300">
                  List rates from (engaged sessions a month)
                </span>
                {input(
                  form.list_rate_engaged_sessions,
                  (v) => setField("list_rate_engaged_sessions", v),
                  fieldErrors.list_rate_engaged_sessions,
                  "List-rate traffic level",
                )}
                <span className="mt-1 block text-xs text-slate-500">
                  Two months running.
                </span>
              </label>
              <label className="block text-sm">
                <span className="mb-1 block text-slate-300">
                  Directory founding listing (a year)
                </span>
                {input(
                  form.directory_founding,
                  (v) => setField("directory_founding", v),
                  fieldErrors.directory_founding,
                  "Directory founding listing price",
                  "C$",
                )}
                <span className="mt-1 block text-xs text-slate-500">
                  Quoted as coming; not sold yet.
                </span>
              </label>
            </div>
          </section>

          <div className="flex flex-wrap items-center gap-3">
            <Button size="sm" onClick={save} disabled={saving}>
              {saving ? "Saving…" : "Save"}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setForm(structuredClone(data!.rates));
                setFieldErrors({});
                setSaveMsg(null);
              }}
              disabled={saving}
            >
              Discard changes
            </Button>
            {saveMsg && (
              <span className="text-sm text-slate-300">{saveMsg}</span>
            )}
            {data?.updated_by && data.updated_at && (
              <span className="text-xs text-slate-500">
                Last changed by {data.updated_by},{" "}
                {data.updated_at.slice(0, 16).replace("T", " ")}
              </span>
            )}
          </div>
        </>
      )}
    </div>
  );
}
