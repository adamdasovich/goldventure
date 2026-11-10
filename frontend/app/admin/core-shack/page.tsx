"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { authorizedFetch, companyAPI, ApiError } from "@/lib/api";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import CoreShackCard from "@/components/core-shack/CoreShackCard";
import {
  coreShackAPI,
  type CoreShackAdminBody,
  type CoreShackAdminList,
  type CoreShackAdminRow,
  type CoreShackCard as CoreShackCardData,
  type CoreShackPaidBy,
  type CoreShackPlanWeeks,
  fmtDate,
} from "@/lib/coreShack";
import { revalidateCoreShack } from "./actions";

type Form = {
  company_id: number | null;
  company_name: string;
  company_website: string;
  headline: string;
  pitch: string;
  cta_label: string;
  cta_url: string;
  start_date: string;
  end_date: string;
  is_active: boolean;
  paid_by: CoreShackPaidBy;
  disclosure_text: string;
  image_url: string;
  video_url: string;
  stats: string[];
  event_label: string;
  event_date: string;
  event_url: string;
  flagship_project: number | null;
  filings_note: string;
  filings_url: string;
};

function nextMondayWeek(): { start: string; end: string } {
  const d = new Date();
  const day = d.getDay(); // 0 Sun .. 6 Sat
  const toMonday = (8 - day) % 7 || 7;
  const start = new Date(d);
  start.setDate(d.getDate() + toMonday);
  const end = new Date(start);
  end.setDate(start.getDate() + 6);
  // Local date parts: toISOString() is UTC and shifted the week a day
  // forward after 7 PM Eastern.
  const iso = (x: Date) =>
    `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}-${String(x.getDate()).padStart(2, "0")}`;
  return { start: iso(start), end: iso(end) };
}

function emptyForm(): Form {
  const w = nextMondayWeek();
  return {
    company_id: null,
    company_name: "",
    company_website: "",
    headline: "",
    pitch: "",
    cta_label: "More from the company",
    cta_url: "",
    start_date: w.start,
    end_date: w.end,
    is_active: true,
    paid_by: "invoice",
    disclosure_text: "",
    image_url: "",
    video_url: "",
    stats: ["market_cap", "last_financing", "insider_net_90d"],
    event_label: "",
    event_date: "",
    event_url: "",
    flagship_project: null,
    filings_note: "",
    filings_url: "",
  };
}

function fromRow(r: CoreShackAdminRow): Form {
  return {
    company_id: r.company.id,
    company_name: r.company.name,
    company_website: r.company.website || "",
    headline: r.headline,
    pitch: r.pitch,
    cta_label: r.cta_label,
    cta_url: r.cta_url,
    start_date: r.start_date,
    end_date: r.end_date,
    is_active: r.is_active,
    paid_by: r.paid_by ?? "invoice",
    disclosure_text: r.disclosure_text,
    image_url: r.image_url,
    video_url: r.video_url,
    stats: r.stats.length
      ? r.stats
      : ["market_cap", "last_financing", "insider_net_90d"],
    event_label: r.event_label,
    event_date: r.event_date || "",
    event_url: r.event_url,
    flagship_project: r.flagship_project,
    filings_note: r.filings_note,
    filings_url: r.filings_url,
  };
}

const PAID_BY_FALLBACK: { key: CoreShackPaidBy; label: string }[] = [
  { key: "invoice", label: "Invoiced" },
  { key: "company_plan", label: "Annual company plan" },
  { key: "unpaid", label: "Unpaid (test or demonstration)" },
];
const PAID_BY_SHORT: Record<CoreShackPaidBy, string> = {
  invoice: "invoiced",
  company_plan: "plan week",
  unpaid: "unpaid",
};

const STATUS_VARIANT: Record<string, "success" | "info" | "slate" | "warning"> =
  {
    live: "success",
    scheduled: "info",
    past: "slate",
    off: "warning",
  };

const field =
  "w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-gold-500 focus:outline-none";
const label =
  "block text-xs font-medium uppercase tracking-wide text-slate-400 mb-1";

/**
 * /admin/core-shack: the list of features and the form for one. The
 * preview under the form is the real card, built by the same endpoint the
 * homepage reads, so what the admin sees is what the visitor will.
 */
export default function CoreShackAdminPage() {
  const { user, accessToken } = useAuth();
  const [list, setList] = useState<CoreShackAdminList | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [form, setForm] = useState<Form>(emptyForm());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preview, setPreview] = useState<CoreShackCardData | null>(null);
  const [companyQuery, setCompanyQuery] = useState("");
  const [companyHits, setCompanyHits] = useState<
    { id: number; name: string; ticker_symbol?: string; website?: string }[]
  >([]);
  const [projects, setProjects] = useState<
    { id: number; name: string; project_stage: string; is_flagship: boolean }[]
  >([]);
  const [plan, setPlan] = useState<CoreShackPlanWeeks | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  // State is set only in the response handlers, so the effect below can
  // start the request without a synchronous state update.
  const load = useCallback(
    () =>
      coreShackAPI.admin
        .list()
        .then((r) => setList(r))
        .catch((e) => {
          setError(e instanceof Error ? e.message : "Could not load");
        }),
    [],
  );

  useEffect(() => {
    if (accessToken) load();
  }, [accessToken, load]);

  // Company typeahead.
  useEffect(() => {
    const q = companyQuery.trim();
    if (q.length < 2) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clears the typeahead the moment the query is too short; the fetch below is debounced
      setCompanyHits([]);
      return;
    }
    const t = setTimeout(() => {
      companyAPI
        .getAll({ search: q, page_size: 8 })
        .then((r) =>
          setCompanyHits(
            (r.results ?? []).map((c) => ({
              id: c.id,
              name: c.name,
              ticker_symbol: c.ticker_symbol,
              website: c.website,
            })),
          ),
        )
        .catch(() => setCompanyHits([]));
    }, 220);
    return () => clearTimeout(t);
  }, [companyQuery]);

  // Projects for the flagship override.
  useEffect(() => {
    if (!form.company_id) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clears the project list when the company is removed; the fetch below only runs with one
      setProjects([]);
      return;
    }
    coreShackAPI.admin
      .projects(form.company_id)
      .then((r) => setProjects(r.results ?? []))
      .catch(() => setProjects([]));
  }, [form.company_id]);

  // The annual company plan's weeks, for the "Paid by" choice. The feature
  // being edited is left out of the count, so its own week is not "used".
  useEffect(() => {
    if (!form.company_id) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clears the plan line when the company is removed; the fetch below only runs with one
      setPlan(null);
      return;
    }
    coreShackAPI.admin
      .plan(form.company_id, typeof editing === "number" ? editing : undefined)
      .then(setPlan)
      .catch(() => setPlan(null));
  }, [form.company_id, editing]);

  const limits = list?.limits ?? {
    headline: 60,
    pitch: 160,
    cta_label: 24,
    filings_note: 280,
  };
  const statChoices = list?.stat_choices ?? [];

  const startNew = () => {
    setEditing("new");
    setForm(emptyForm());
    setPreview(null);
    setError(null);
    setNotice(null);
  };

  const startEdit = async (r: CoreShackAdminRow) => {
    setEditing(r.id);
    setForm(fromRow(r));
    setError(null);
    setNotice(null);
    try {
      setPreview(await coreShackAPI.admin.preview(r.id));
    } catch {
      setPreview(null);
    }
  };

  const body = (): CoreShackAdminBody => ({
    company_id: form.company_id ?? undefined,
    headline: form.headline,
    pitch: form.pitch,
    cta_label: form.cta_label,
    cta_url: form.cta_url,
    start_date: form.start_date,
    end_date: form.end_date,
    is_active: form.is_active,
    paid_by: form.paid_by,
    disclosure_text: form.disclosure_text,
    image_url: form.image_url,
    video_url: form.video_url,
    stats: form.stats,
    event_label: form.event_label,
    event_date: form.event_date || null,
    event_url: form.event_url,
    flagship_project: form.flagship_project,
    filings_note: form.filings_note,
    filings_url: form.filings_url,
  });

  const save = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const saved =
        editing === "new"
          ? await coreShackAPI.admin.create(body())
          : await coreShackAPI.admin.update(editing as number, body());
      setEditing(saved.id);
      setForm(fromRow(saved));
      setNotice(`Saved. Status: ${saved.status}.`);
      await load();
      if (accessToken) await revalidateCoreShack(accessToken);
      try {
        setPreview(await coreShackAPI.admin.preview(saved.id));
      } catch {
        setPreview(null);
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm("Delete this feature? The archive forgets it too."))
      return;
    try {
      await coreShackAPI.admin.remove(id);
      if (editing === id) {
        setEditing(null);
        setPreview(null);
      }
      await load();
      if (accessToken) await revalidateCoreShack(accessToken);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    }
  };

  const uploadImage = async (file: File) => {
    if (typeof editing !== "number" || !accessToken) return;
    const fd = new FormData();
    fd.append("file", file);
    setSaving(true);
    try {
      // No Content-Type header: the browser adds the multipart boundary.
      const res = await authorizedFetch(`/admin/core-shack/${editing}/image/`, {
        method: "POST",
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setForm((f) => ({ ...f, image_url: data.image_url }));
      setNotice("Image uploaded.");
      await revalidateCoreShack(accessToken);
      setPreview(await coreShackAPI.admin.preview(editing));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setSaving(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const toggleStat = (key: string) =>
    setForm((f) => {
      const has = f.stats.includes(key);
      if (has) return { ...f, stats: f.stats.filter((k) => k !== key) };
      if (f.stats.length >= 3) return f;
      return { ...f, stats: [...f.stats, key] };
    });

  const rows = useMemo(() => list?.results ?? [], [list]);

  if (!user?.is_superuser) {
    return (
      <div className="p-6 text-slate-400">
        The Core Shack is superuser-only.
      </div>
    );
  }

  return (
    <div className="space-y-6 p-4 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-display text-xl font-semibold text-gold-400">
            The Core Shack
          </h2>
          <p className="text-sm text-slate-400">
            One paid featured company a week on the homepage, beside the
            platform&apos;s own data.
          </p>
        </div>
        <Button variant="primary" onClick={startNew}>
          New feature
        </Button>
      </div>

      {error && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-sm text-red-200">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-sm text-emerald-200">
          {notice}
        </div>
      )}

      {/* ── List ── */}
      <div className="overflow-x-auto rounded-xl border border-slate-700/60">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-800/60 text-left text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Company</th>
              <th className="px-3 py-2">Headline</th>
              <th className="px-3 py-2">Week</th>
              <th className="px-3 py-2"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800">
            {rows.length === 0 && (
              <tr>
                <td
                  colSpan={5}
                  className="px-3 py-6 text-center text-slate-500"
                >
                  No features yet. The shack is empty.
                </td>
              </tr>
            )}
            {rows.map((r) => (
              <tr
                key={r.id}
                className={editing === r.id ? "bg-gold-500/5" : ""}
              >
                <td className="px-3 py-2">
                  <Badge variant={STATUS_VARIANT[r.status] ?? "slate"}>
                    {r.status}
                  </Badge>
                  <span className="ml-2 text-xs text-slate-500">
                    {PAID_BY_SHORT[r.paid_by] ?? r.paid_by}
                  </span>
                </td>
                <td className="px-3 py-2 text-slate-100">
                  {r.company.name}
                  {r.company.ticker ? (
                    <span className="ml-1 font-mono text-xs text-slate-500">
                      {r.company.ticker}
                    </span>
                  ) : null}
                </td>
                <td className="max-w-xs truncate px-3 py-2 text-slate-300">
                  {r.headline}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-400">
                  {fmtDate(r.start_date)} – {fmtDate(r.end_date)}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  <button
                    type="button"
                    onClick={() => startEdit(r)}
                    className="mr-3 text-gold-400 hover:text-gold-300"
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(r.id)}
                    className="text-slate-500 hover:text-red-400"
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* ── Form ── */}
      {editing !== null && (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
            className="space-y-4 rounded-xl border border-slate-700/60 bg-slate-900/60 p-4"
          >
            <h3 className="font-semibold text-slate-100">
              {editing === "new" ? "New feature" : `Feature #${editing}`}
            </h3>

            <div className="relative">
              <label className={label}>Company</label>
              {form.company_id ? (
                <div className="flex items-center justify-between rounded-lg border border-gold-500/40 bg-gold-500/10 px-3 py-2 text-sm text-gold-100">
                  <span>{form.company_name}</span>
                  {editing === "new" && (
                    <button
                      type="button"
                      className="text-xs text-slate-400 hover:text-white"
                      onClick={() =>
                        setForm((f) => ({
                          ...f,
                          company_id: null,
                          company_name: "",
                          company_website: "",
                        }))
                      }
                    >
                      change
                    </button>
                  )}
                </div>
              ) : (
                <>
                  <input
                    className={field}
                    placeholder="Search by name or ticker…"
                    value={companyQuery}
                    onChange={(e) => setCompanyQuery(e.target.value)}
                  />
                  {companyHits.length > 0 && (
                    <ul className="absolute z-10 mt-1 w-full overflow-hidden rounded-lg border border-slate-700 bg-slate-900 shadow-xl">
                      {companyHits.map((c) => (
                        <li key={c.id}>
                          <button
                            type="button"
                            className="flex w-full justify-between px-3 py-2 text-left text-sm text-slate-200 hover:bg-slate-800"
                            onClick={() => {
                              setForm((f) => ({
                                ...f,
                                company_id: c.id,
                                company_name: c.name,
                                company_website: c.website || "",
                                cta_url: f.cta_url,
                              }));
                              setCompanyQuery("");
                              setCompanyHits([]);
                            }}
                          >
                            <span>{c.name}</span>
                            <span className="font-mono text-xs text-slate-500">
                              {c.ticker_symbol}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
            </div>

            <div>
              <label className={label}>
                Headline{" "}
                <span className="text-slate-600">
                  {form.headline.length}/{limits.headline}
                </span>
              </label>
              <input
                className={field}
                maxLength={limits.headline}
                value={form.headline}
                onChange={(e) =>
                  setForm((f) => ({ ...f, headline: e.target.value }))
                }
                required
              />
            </div>
            <div>
              <label className={label}>
                Pitch{" "}
                <span className="text-slate-600">
                  {form.pitch.length}/{limits.pitch}
                </span>
              </label>
              <textarea
                className={field}
                rows={2}
                maxLength={limits.pitch}
                value={form.pitch}
                onChange={(e) =>
                  setForm((f) => ({ ...f, pitch: e.target.value }))
                }
                required
              />
              <p className="mt-1 text-[11px] text-slate-500">
                Plain statements only. &ldquo;Undervalued&rdquo;, price targets
                and the like are refused.
              </p>
            </div>

            <div className="grid grid-cols-[1fr_2fr] gap-3">
              <div>
                <label className={label}>Extra link label</label>
                <input
                  className={field}
                  maxLength={limits.cta_label}
                  value={form.cta_label}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, cta_label: e.target.value }))
                  }
                />
              </div>
              <div>
                <label className={label}>Extra link (optional)</label>
                <input
                  className={field}
                  value={form.cta_url}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, cta_url: e.target.value }))
                  }
                  placeholder="A deck or presentation on the company's site, or /a/path/here"
                />
                <p className="mt-1 text-[11px] text-slate-500">
                  The main button always opens the company&apos;s profile page.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={label}>Start</label>
                <input
                  type="date"
                  className={field}
                  value={form.start_date}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, start_date: e.target.value }))
                  }
                  required
                />
              </div>
              <div>
                <label className={label}>End</label>
                <input
                  type="date"
                  className={field}
                  value={form.end_date}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, end_date: e.target.value }))
                  }
                  required
                />
              </div>
            </div>

            <label className="flex items-center gap-2 text-sm text-slate-300">
              <input
                type="checkbox"
                checked={form.is_active}
                onChange={(e) =>
                  setForm((f) => ({ ...f, is_active: e.target.checked }))
                }
              />
              Active (off = never shown, whatever the dates)
            </label>

            <div>
              <label className={label} htmlFor="core-shack-paid-by">
                Paid by
              </label>
              <select
                id="core-shack-paid-by"
                className={field}
                value={form.paid_by}
                onChange={(e) =>
                  setForm((f) => ({
                    ...f,
                    paid_by: e.target.value as CoreShackPaidBy,
                  }))
                }
              >
                {(list?.paid_by_choices ?? PAID_BY_FALLBACK).map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </select>
              {form.company_id && plan && (
                <p
                  className={`mt-1 text-[11px] ${
                    form.paid_by === "company_plan" &&
                    (!plan.eligible || plan.remaining === 0)
                      ? "text-amber-400"
                      : "text-slate-500"
                  }`}
                >
                  {plan.eligible
                    ? `Annual company plan: ${plan.remaining} of ${plan.included} weeks left this plan year (${plan.period_start} to ${plan.period_end}).`
                    : `No plan weeks: ${plan.reason}`}
                </p>
              )}
            </div>

            <div>
              <label className={label}>Three live stats</label>
              <div className="flex flex-wrap gap-1.5">
                {statChoices.map((s) => {
                  const on = form.stats.includes(s.key);
                  return (
                    <button
                      key={s.key}
                      type="button"
                      onClick={() => toggleStat(s.key)}
                      className={`rounded-full border px-3 py-1 text-xs ${
                        on
                          ? "border-gold-500/60 bg-gold-500/15 text-gold-200"
                          : "border-slate-700 text-slate-400 hover:border-slate-500"
                      }`}
                    >
                      {s.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <label className={label}>Disclosure (optional override)</label>
              <input
                className={field}
                maxLength={200}
                value={form.disclosure_text}
                onChange={(e) =>
                  setForm((f) => ({ ...f, disclosure_text: e.target.value }))
                }
                placeholder={`Paid placement. ${form.company_name || "Company"} paid for this position.`}
              />
            </div>

            <details className="rounded-lg border border-slate-800 p-3">
              <summary className="cursor-pointer text-sm text-slate-300">
                Optional: photo, video, event, filings note, flagship
              </summary>
              <div className="mt-3 space-y-3">
                <div>
                  <label className={label}>
                    Project photo (16:9, JPEG/PNG/WebP, 2 MB)
                  </label>
                  {typeof editing === "number" ? (
                    <input
                      ref={fileRef}
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      className="text-sm text-slate-300"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) uploadImage(f);
                      }}
                    />
                  ) : (
                    <p className="text-xs text-slate-500">
                      Save first, then upload.
                    </p>
                  )}
                  <input
                    className={`${field} mt-2`}
                    value={form.image_url}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, image_url: e.target.value }))
                    }
                    placeholder="or an https:// image URL"
                  />
                </div>
                <div>
                  <label className={label}>Video URL</label>
                  <input
                    className={field}
                    value={form.video_url}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, video_url: e.target.value }))
                    }
                  />
                </div>
                <div className="grid grid-cols-[2fr_1fr] gap-3">
                  <div>
                    <label className={label}>Upcoming event</label>
                    <input
                      className={field}
                      maxLength={120}
                      value={form.event_label}
                      onChange={(e) =>
                        setForm((f) => ({ ...f, event_label: e.target.value }))
                      }
                      placeholder="Presenting at … "
                    />
                  </div>
                  <div>
                    <label className={label}>Date</label>
                    <input
                      type="date"
                      className={field}
                      value={form.event_date}
                      onChange={(e) =>
                        setForm((f) => ({ ...f, event_date: e.target.value }))
                      }
                    />
                  </div>
                </div>
                <div>
                  <label className={label}>Event URL</label>
                  <input
                    className={field}
                    value={form.event_url}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, event_url: e.target.value }))
                    }
                  />
                </div>
                <div>
                  <label className={label}>Flagship project override</label>
                  <select
                    className={field}
                    value={form.flagship_project ?? ""}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        flagship_project: e.target.value
                          ? Number(e.target.value)
                          : null,
                      }))
                    }
                  >
                    <option value="">Company&apos;s own flagship</option>
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                        {p.is_flagship ? " (flagship)" : ""}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className={label}>
                    &ldquo;What to look at in our filings&rdquo;{" "}
                    <span className="text-slate-600">
                      {form.filings_note.length}/{limits.filings_note}
                    </span>
                  </label>
                  <textarea
                    className={field}
                    rows={2}
                    maxLength={limits.filings_note}
                    value={form.filings_note}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, filings_note: e.target.value }))
                    }
                  />
                  <input
                    className={`${field} mt-2`}
                    value={form.filings_url}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, filings_url: e.target.value }))
                    }
                    placeholder="/companies/… or a document on this site"
                  />
                </div>
              </div>
            </details>

            <div className="flex items-center gap-3">
              <Button
                type="submit"
                variant="primary"
                disabled={saving || !form.company_id}
              >
                {saving ? "Saving…" : "Save"}
              </Button>
              <button
                type="button"
                onClick={() => {
                  setEditing(null);
                  setPreview(null);
                }}
                className="text-sm text-slate-400 hover:text-white"
              >
                Close
              </button>
            </div>
          </form>

          <div>
            <p className="mb-2 font-mono text-[11px] uppercase tracking-widest text-slate-500">
              Preview · as the homepage renders it
            </p>
            {preview ? (
              <CoreShackCard card={preview} surface="preview" />
            ) : (
              <div className="rounded-2xl border border-dashed border-slate-700 px-6 py-10 text-center text-sm text-slate-500">
                Save to see the card with its live dossier.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
