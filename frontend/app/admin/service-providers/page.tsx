"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import ClaimsQueue from "@/components/services/ClaimsQueue";
import {
  ONBOARDING_STEPS,
  servicesAdminAPI,
  type OnboardingRun,
  type ServiceAlias,
  type ServiceCategoryNode,
  type ServiceMentionRow,
  type ServiceProviderDetail,
  type ReviewQueue,
  type ServiceProviderRow,
} from "@/lib/services";

type Tab = "onboard" | "firms" | "mentions" | "claims";

const field =
  "w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-gold-500 focus:outline-none";
const label =
  "block text-xs font-medium uppercase tracking-wide text-slate-400 mb-1";

const RUN_VARIANT: Record<
  string,
  "success" | "info" | "slate" | "warning" | "error"
> = {
  queued: "slate",
  running: "info",
  done: "success",
  stopped: "warning",
  failed: "error",
};

const STEP_MARK: Record<string, string> = {
  done: "✓",
  skipped: "–",
  running: "…",
  stopped: "■",
  failed: "✕",
};

const STEP_COLOUR: Record<string, string> = {
  done: "text-emerald-400",
  skipped: "text-slate-500",
  running: "text-sky-400",
  stopped: "text-amber-400",
  failed: "text-red-400",
};

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : "Something went wrong";
}

function Highlighted({ text, alias }: { text: string; alias: string }) {
  if (!alias) return <>{text}</>;
  const at = text.toLowerCase().indexOf(alias.toLowerCase());
  if (at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <mark className="rounded bg-gold-500/25 px-0.5 text-gold-200">
        {text.slice(at, at + alias.length)}
      </mark>
      {text.slice(at + alias.length)}
    </>
  );
}

/**
 * /admin/service-providers: the service and dealer directory's superuser
 * page (Phase 1). Onboard firms from their website URLs, edit a firm and its
 * aliases, and confirm or reject the mentions the extractor found in
 * releases. Nothing here is public yet.
 */
export default function ServiceProvidersAdminPage() {
  const { accessToken } = useAuth();
  const [tab, setTab] = useState<Tab>("onboard");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Onboarding
  const [urls, setUrls] = useState("");
  const [kind, setKind] = useState("auto");
  const [publish, setPublish] = useState(true);
  const [runs, setRuns] = useState<OnboardingRun[]>([]);
  const [sending, setSending] = useState(false);

  // Firms
  const [firms, setFirms] = useState<ServiceProviderRow[]>([]);
  const [totals, setTotals] = useState<{
    pending: number;
    confirmed: number;
    rejected: number;
  } | null>(null);
  const [statuses, setStatuses] = useState<{ key: string; label: string }[]>(
    [],
  );
  const [q, setQ] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [selected, setSelected] = useState<ServiceProviderDetail | null>(null);
  const [draft, setDraft] = useState<ServiceProviderDetail | null>(null);
  const [categories, setCategories] = useState<ServiceCategoryNode[]>([]);
  const [newFirm, setNewFirm] = useState({
    name: "",
    kind: "service",
    website: "",
  });

  // Mentions
  const [mentions, setMentions] = useState<ServiceMentionRow[]>([]);
  const [mentionTotal, setMentionTotal] = useState(0);
  const [mentionStatus, setMentionStatus] = useState("pending");
  const [mentionProvider, setMentionProvider] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [ticked, setTicked] = useState<Set<number>>(new Set());
  // "firms": one card per firm (the default); "list": one sentence at a time.
  const [mentionMode, setMentionMode] = useState<"firms" | "list">("firms");
  const [queue, setQueue] = useState<ReviewQueue | null>(null);

  const loadRuns = useCallback(
    () =>
      servicesAdminAPI
        .runs()
        .then((r) => setRuns(r.results))
        .catch((e) => setError(errorText(e))),
    [],
  );

  const loadFirms = useCallback(
    () =>
      servicesAdminAPI
        .providers({ q, kind: kindFilter, status: statusFilter })
        .then((r) => {
          setFirms(r.results);
          setTotals(r.mention_totals);
          setStatuses(r.statuses);
        })
        .catch((e) => setError(errorText(e))),
    [q, kindFilter, statusFilter],
  );

  const loadMentions = useCallback(
    () =>
      servicesAdminAPI
        .mentions({
          status: mentionStatus,
          provider: mentionProvider ?? undefined,
          offset,
        })
        .then((r) => {
          setMentions(r.results);
          setMentionTotal(r.total);
          setTicked(new Set());
        })
        .catch((e) => setError(errorText(e))),
    [mentionStatus, mentionProvider, offset],
  );

  const loadQueue = useCallback(
    () =>
      servicesAdminAPI
        .reviewQueue()
        .then((r) => setQueue(r))
        .catch((e) => setError(errorText(e))),
    [],
  );

  const openFirm = useCallback(
    (id: number) =>
      servicesAdminAPI
        .provider(id)
        .then((d) => {
          setSelected(d);
          setDraft(d);
          setTab("firms");
        })
        .catch((e) => setError(errorText(e))),
    [],
  );

  useEffect(() => {
    if (!accessToken) return;
    loadRuns();
    servicesAdminAPI
      .categories()
      .then((r) => setCategories(r.results))
      .catch(() => setCategories([]));
  }, [accessToken, loadRuns]);

  useEffect(() => {
    if (accessToken && tab === "firms") loadFirms();
  }, [accessToken, tab, loadFirms]);

  useEffect(() => {
    if (!accessToken || tab !== "mentions") return;
    if (mentionMode === "list") loadMentions();
    else loadQueue();
  }, [accessToken, tab, mentionMode, loadMentions, loadQueue]);

  // Poll while a run is still working.
  const active = runs.some(
    (r) => r.status === "queued" || r.status === "running",
  );
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => loadRuns(), 4000);
    return () => clearInterval(t);
  }, [active, loadRuns]);

  const categoryName = useMemo(() => {
    const m: Record<string, string> = {};
    for (const top of categories) {
      m[top.slug] = top.name;
      for (const c of top.children) m[c.slug] = c.name;
    }
    return m;
  }, [categories]);

  const submitUrls = async () => {
    setError(null);
    setNotice(null);
    setSending(true);
    try {
      const r = await servicesAdminAPI.onboard({ urls, kind, publish });
      setNotice(
        `${r.results.length} ${r.results.length === 1 ? "run" : "runs"} queued`,
      );
      setUrls("");
      await loadRuns();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSending(false);
    }
  };

  const addFirm = async () => {
    setError(null);
    try {
      const d = await servicesAdminAPI.createProvider({
        name: newFirm.name.trim(),
        kind: newFirm.kind as "service" | "dealer",
        website: newFirm.website.trim() || undefined,
      });
      setNewFirm({ name: "", kind: "service", website: "" });
      setSelected(d);
      setDraft(d);
      await loadFirms();
    } catch (e) {
      setError(errorText(e));
    }
  };

  const saveFirm = async () => {
    if (!draft || !selected) return;
    setError(null);
    setNotice(null);
    try {
      const body: Record<string, unknown> = {
        name: draft.name,
        kind: draft.kind,
        status: draft.status,
        website: draft.website,
        legal_name: draft.legal_name,
        tagline: draft.tagline,
        description: draft.description,
        general_email: draft.general_email,
        news_url: draft.news_url,
        phone: draft.phone,
        hq_city: draft.hq_city,
        hq_region: draft.hq_region,
        hq_country: draft.hq_country,
        categories: draft.categories,
        aliases: draft.aliases.map((a) => ({
          alias: a.alias,
          case_sensitive: a.case_sensitive,
        })),
      };
      if (draft.kind === "dealer") {
        body.ciro_member = draft.ciro_member;
        body.registration_note = draft.registration_note;
        body.offers_retail_accounts = draft.offers_retail_accounts;
      }
      const d = await servicesAdminAPI.updateProvider(selected.id, body);
      setSelected(d);
      setDraft(d);
      setNotice(
        "Saved. Re-run the mentions if you changed the aliases or categories.",
      );
      await loadFirms();
    } catch (e) {
      setError(errorText(e));
    }
  };

  const confirmRegistration = async (checked: boolean) => {
    if (!selected) return;
    try {
      const d = await servicesAdminAPI.updateProvider(selected.id, {
        registration_checked: checked,
      });
      setSelected(d);
      setDraft(d);
    } catch (e) {
      setError(errorText(e));
    }
  };

  const rerunMentions = async () => {
    if (!selected) return;
    try {
      await servicesAdminAPI.extract(selected.id);
      setNotice(
        `Mention extraction queued for ${selected.name} (12 months). Reload the firm in a minute.`,
      );
    } catch (e) {
      setError(errorText(e));
    }
  };

  const removeFirm = async () => {
    if (!selected) return;
    if (
      !window.confirm(
        `Remove ${selected.name} from the directory? Its mentions go with it.`,
      )
    )
      return;
    try {
      await servicesAdminAPI.deleteProvider(selected.id);
      setSelected(null);
      setDraft(null);
      await loadFirms();
    } catch (e) {
      setError(errorText(e));
    }
  };

  const review = async (
    ids: number[],
    status: "confirmed" | "rejected" | "pending",
  ) => {
    if (!ids.length) return;
    try {
      await servicesAdminAPI.review(ids, status);
      if (mentionMode === "list") await loadMentions();
      else await loadQueue();
    } catch (e) {
      setError(errorText(e));
    }
  };

  const trustFirm = async (id: number, name: string, trusted: boolean) => {
    setError(null);
    setNotice(null);
    try {
      const r = await servicesAdminAPI.trust(id, trusted);
      setNotice(
        trusted
          ? `${name}: trusted. ${r.confirmed.toLocaleString()} mentions confirmed; new ones will be confirmed as they are found.`
          : `${name}: no longer trusted. New mentions will wait for review.`,
      );
      if (tab === "mentions") await loadQueue();
      if (selected?.id === id) {
        const d = await servicesAdminAPI.provider(id);
        setSelected(d);
        setDraft(d);
      }
    } catch (e) {
      setError(errorText(e));
    }
  };

  const fetchPosts = async () => {
    if (!selected) return;
    try {
      if (draft && draft.news_url !== selected.news_url) {
        await servicesAdminAPI.updateProvider(selected.id, {
          news_url: draft.news_url,
        });
      }
      await servicesAdminAPI.crawlReleases(selected.id);
      setNotice(
        `Fetching ${selected.name}'s posts (24 months) on the scrape worker. Reload the firm in a minute or two.`,
      );
    } catch (e) {
      setError(errorText(e));
    }
  };

  const setAlias = (i: number, patch: Partial<ServiceAlias>) =>
    setDraft((d) =>
      d
        ? {
            ...d,
            aliases: d.aliases.map((a, n) =>
              n === i ? { ...a, ...patch } : a,
            ),
          }
        : d,
    );

  const toggleCategory = (slug: string) =>
    setDraft((d) =>
      d
        ? {
            ...d,
            categories: d.categories.includes(slug)
              ? d.categories.filter((c) => c !== slug)
              : [...d.categories, slug],
          }
        : d,
    );

  return (
    <div className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="font-display text-2xl font-semibold text-gold-400">
        Service providers and dealers
      </h1>
      <p className="mt-1 text-sm text-slate-400">
        Onboard firms from their websites, keep their aliases right, confirm
        what the releases say they did, and review the firms&apos; claims. The
        public pages are at <Link href="/services" className="text-gold-300 underline">/services</Link>.
      </p>

      <div className="mt-6 flex gap-2 border-b border-slate-700">
        {(
          [
            ["onboard", "Onboard from a URL"],
            ["firms", "Firms"],
            ["mentions", "Mentions to confirm"],
            ["claims", "Claims"],
          ] as [Tab, string][]
        ).map(([key, text]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${
              tab === key
                ? "border-gold-500 text-gold-400"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            {text}
            {key === "mentions" && queue
              ? ` (${queue.firms_to_decide} firms)`
              : ""}
          </button>
        ))}
      </div>

      {error && (
        <div className="mt-4 rounded-lg border border-red-500/40 bg-red-500/10 px-4 py-2 text-sm text-red-300">
          {error}
        </div>
      )}
      {notice && (
        <div className="mt-4 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      {tab === "claims" && <ClaimsQueue />}

      {tab === "onboard" && (
        <section className="mt-6 space-y-6">
          <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
            <label className={label} htmlFor="svc-urls">
              Website addresses, one per line (up to 50)
            </label>
            <textarea
              id="svc-urls"
              rows={4}
              className={field}
              placeholder={
                "https://www.example-lab.com\nhttps://www.example-securities.com"
              }
              value={urls}
              onChange={(e) => setUrls(e.target.value)}
            />
            <div className="mt-3 flex flex-wrap items-end gap-4">
              <div>
                <label className={label} htmlFor="svc-kind">
                  Kind
                </label>
                <select
                  id="svc-kind"
                  className={field}
                  value={kind}
                  onChange={(e) => setKind(e.target.value)}
                >
                  <option value="auto">Decide from the site</option>
                  <option value="service">Service company</option>
                  <option value="dealer">Investment dealer</option>
                </select>
              </div>
              <label className="flex items-center gap-2 text-sm text-slate-300">
                <input
                  type="checkbox"
                  checked={publish}
                  onChange={(e) => setPublish(e.target.checked)}
                />
                Publish (off = save as a draft)
              </label>
              <Button onClick={submitUrls} disabled={sending || !urls.trim()}>
                {sending ? "Queuing…" : "Onboard"}
              </Button>
            </div>
            <p className="mt-3 text-xs text-slate-500">
              One URL runs on the interactive worker; a list runs on the scrape
              worker. Each run reads up to seven pages and makes one Claude call
              (about US$0.03). IR and promotion firms are stopped.
            </p>
          </div>

          <div className="space-y-3">
            {runs.length === 0 && (
              <p className="text-sm text-slate-500">No runs yet.</p>
            )}
            {runs.map((r) => (
              <div
                key={r.id}
                className="rounded-xl border border-slate-700/60 bg-slate-900/40 p-4"
              >
                <div className="flex flex-wrap items-center gap-3">
                  <Badge variant={RUN_VARIANT[r.status] ?? "slate"}>
                    {r.status}
                  </Badge>
                  <a
                    href={r.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-sm text-slate-200 underline decoration-slate-600"
                  >
                    {r.url}
                  </a>
                  {r.provider_id && (
                    <button
                      type="button"
                      onClick={() => openFirm(r.provider_id as number)}
                      className="text-sm text-gold-400 underline"
                    >
                      {r.provider_name ?? `firm ${r.provider_id}`}
                    </button>
                  )}
                  <span className="ml-auto text-xs text-slate-500">
                    {r.used_browser ? "browser · " : ""}US$
                    {r.cost_usd.toFixed(4)}
                  </span>
                </div>
                <ol className="mt-3 grid gap-1 text-xs sm:grid-cols-2">
                  {ONBOARDING_STEPS.map((s) => {
                    const st = r.steps[s.key];
                    return (
                      <li key={s.key} className="flex gap-2">
                        <span
                          className={`w-4 shrink-0 text-center ${
                            st
                              ? (STEP_COLOUR[st.status] ?? "")
                              : "text-slate-600"
                          }`}
                        >
                          {st ? (STEP_MARK[st.status] ?? "·") : "·"}
                        </span>
                        <span className="text-slate-400">{s.label}</span>
                        {st?.summary && (
                          <span className="text-slate-300">: {st.summary}</span>
                        )}
                      </li>
                    );
                  })}
                </ol>
                {r.notes.length > 0 && (
                  <details className="mt-2 text-xs text-slate-400">
                    <summary className="cursor-pointer">
                      {r.notes.length} items dropped as unsupported by the pages
                    </summary>
                    <ul className="mt-1 list-disc pl-5">
                      {r.notes.map((n, i) => (
                        <li key={i}>{n}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === "firms" && (
        <section className="mt-6 grid gap-6 lg:grid-cols-[1fr_1.1fr]">
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <input
                className={`${field} max-w-xs`}
                placeholder="Search name, domain or alias"
                value={q}
                onChange={(e) => setQ(e.target.value)}
              />
              <select
                className={`${field} max-w-[10rem]`}
                value={kindFilter}
                onChange={(e) => setKindFilter(e.target.value)}
              >
                <option value="">All kinds</option>
                <option value="service">Service companies</option>
                <option value="dealer">Dealers</option>
              </select>
              <select
                className={`${field} max-w-[10rem]`}
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="">All statuses</option>
                {statuses.map((s) => (
                  <option key={s.key} value={s.key}>
                    {s.label}
                  </option>
                ))}
              </select>
            </div>
            {totals && (
              <p className="text-xs text-slate-500">
                Mentions: {totals.pending.toLocaleString()} pending,{" "}
                {totals.confirmed.toLocaleString()} confirmed,{" "}
                {totals.rejected.toLocaleString()} rejected
              </p>
            )}
            <div className="overflow-x-auto rounded-xl border border-slate-700/60">
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-900/80 text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Firm</th>
                    <th className="px-3 py-2 text-right">Mentions, 12 mo</th>
                    <th className="px-3 py-2 text-right">Companies</th>
                    <th className="px-3 py-2 text-right">Pending</th>
                  </tr>
                </thead>
                <tbody>
                  {firms.map((f) => (
                    <tr
                      key={f.id}
                      onClick={() => openFirm(f.id)}
                      className={`cursor-pointer border-t border-slate-800 hover:bg-slate-800/50 ${
                        selected?.id === f.id ? "bg-slate-800/70" : ""
                      }`}
                    >
                      <td className="px-3 py-2">
                        <div className="font-medium text-slate-100">
                          {f.name}
                        </div>
                        <div className="text-xs text-slate-500">
                          {f.kind === "dealer" ? "Dealer" : "Service"} ·{" "}
                          {f.domain || "no website yet"} · {f.status}
                        </div>
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {f.mentions_12m ?? 0}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {f.companies_12m ?? 0}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {f.pending ?? 0}
                      </td>
                    </tr>
                  ))}
                  {firms.length === 0 && (
                    <tr>
                      <td colSpan={4} className="px-3 py-4 text-slate-500">
                        No firms. Run seed_service_directory, or onboard one.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <div className="rounded-xl border border-slate-700/60 bg-slate-900/40 p-4">
              <p className={label}>Add a firm by hand</p>
              <div className="flex flex-wrap gap-2">
                <input
                  className={`${field} max-w-[14rem]`}
                  placeholder="Name"
                  value={newFirm.name}
                  onChange={(e) =>
                    setNewFirm({ ...newFirm, name: e.target.value })
                  }
                />
                <select
                  className={`${field} max-w-[9rem]`}
                  value={newFirm.kind}
                  onChange={(e) =>
                    setNewFirm({ ...newFirm, kind: e.target.value })
                  }
                >
                  <option value="service">Service</option>
                  <option value="dealer">Dealer</option>
                </select>
                <input
                  className={`${field} max-w-[14rem]`}
                  placeholder="Website (optional)"
                  value={newFirm.website}
                  onChange={(e) =>
                    setNewFirm({ ...newFirm, website: e.target.value })
                  }
                />
                <Button
                  variant="secondary"
                  onClick={addFirm}
                  disabled={!newFirm.name.trim()}
                >
                  Add
                </Button>
              </div>
            </div>
          </div>

          <div>
            {!draft || !selected ? (
              <p className="text-sm text-slate-500">Pick a firm to edit it.</p>
            ) : (
              <div className="space-y-4 rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-display text-lg font-semibold text-slate-100">
                    {selected.name}
                  </h2>
                  <Badge variant="slate">{selected.source}</Badge>
                  <span className="text-xs text-slate-500">
                    {selected.mentions_12m ?? 0} mentions from{" "}
                    {selected.companies_12m ?? 0} companies, 12 months
                  </span>
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label className={label}>Name</label>
                    <input
                      className={field}
                      value={draft.name}
                      onChange={(e) =>
                        setDraft({ ...draft, name: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className={label}>Website</label>
                    <input
                      className={field}
                      value={draft.website}
                      onChange={(e) =>
                        setDraft({ ...draft, website: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className={label}>Kind</label>
                    <select
                      className={field}
                      value={draft.kind}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          kind: e.target.value as "service" | "dealer",
                        })
                      }
                    >
                      <option value="service">Service company</option>
                      <option value="dealer">Investment dealer</option>
                    </select>
                  </div>
                  <div>
                    <label className={label}>Status</label>
                    <select
                      className={field}
                      value={draft.status}
                      onChange={(e) =>
                        setDraft({ ...draft, status: e.target.value })
                      }
                    >
                      {statuses.map((s) => (
                        <option key={s.key} value={s.key}>
                          {s.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="sm:col-span-2">
                    <label className={label}>Tagline</label>
                    <input
                      className={field}
                      maxLength={120}
                      value={draft.tagline}
                      onChange={(e) =>
                        setDraft({ ...draft, tagline: e.target.value })
                      }
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className={label}>
                      Description (the site&apos;s own words)
                    </label>
                    <textarea
                      rows={4}
                      className={field}
                      maxLength={2000}
                      value={draft.description}
                      onChange={(e) =>
                        setDraft({ ...draft, description: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className={label}>General email</label>
                    <input
                      className={field}
                      value={draft.general_email}
                      onChange={(e) =>
                        setDraft({ ...draft, general_email: e.target.value })
                      }
                    />
                  </div>
                  <div>
                    <label className={label}>Phone</label>
                    <input
                      className={field}
                      value={draft.phone}
                      onChange={(e) =>
                        setDraft({ ...draft, phone: e.target.value })
                      }
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className={label}>
                      News or blog page (empty = found by the crawl)
                    </label>
                    <input
                      className={field}
                      value={draft.news_url}
                      onChange={(e) =>
                        setDraft({ ...draft, news_url: e.target.value })
                      }
                    />
                  </div>
                </div>

                <div>
                  <p className={label}>Categories</p>
                  <div className="space-y-2">
                    {categories
                      .filter((t) =>
                        draft.kind === "dealer"
                          ? t.kind === "dealer"
                          : t.kind === "service",
                      )
                      .map((top) => (
                        <div key={top.slug} className="text-xs">
                          <label className="mr-3 inline-flex items-center gap-1 font-medium text-slate-200">
                            <input
                              type="checkbox"
                              checked={draft.categories.includes(top.slug)}
                              onChange={() => toggleCategory(top.slug)}
                            />
                            {top.name}
                          </label>
                          {top.children.map((c) => (
                            <label
                              key={c.slug}
                              className="mr-3 inline-flex items-center gap-1 text-slate-400"
                            >
                              <input
                                type="checkbox"
                                checked={draft.categories.includes(c.slug)}
                                onChange={() => toggleCategory(c.slug)}
                              />
                              {c.name}
                            </label>
                          ))}
                        </div>
                      ))}
                  </div>
                  <p className="mt-1 text-xs text-slate-500">
                    Categories decide the roles a firm can be found in: a lab is
                    only ever a laboratory, a dealer a lead agent or finder.
                  </p>
                </div>

                <div>
                  <p className={label}>
                    Aliases (the names matched in release text)
                  </p>
                  <div className="space-y-1">
                    {draft.aliases.map((a, i) => (
                      <div key={i} className="flex items-center gap-2">
                        <input
                          className={`${field} max-w-xs`}
                          value={a.alias}
                          onChange={(e) =>
                            setAlias(i, { alias: e.target.value })
                          }
                        />
                        <label className="flex items-center gap-1 text-xs text-slate-400">
                          <input
                            type="checkbox"
                            checked={a.case_sensitive}
                            onChange={(e) =>
                              setAlias(i, { case_sensitive: e.target.checked })
                            }
                          />
                          Case-sensitive
                        </label>
                        <button
                          type="button"
                          className="text-xs text-red-400 hover:underline"
                          onClick={() =>
                            setDraft({
                              ...draft,
                              aliases: draft.aliases.filter((_, n) => n !== i),
                            })
                          }
                        >
                          Remove
                        </button>
                      </div>
                    ))}
                    <button
                      type="button"
                      className="text-xs text-gold-400 hover:underline"
                      onClick={() =>
                        setDraft({
                          ...draft,
                          aliases: [
                            ...draft.aliases,
                            { alias: "", case_sensitive: false },
                          ],
                        })
                      }
                    >
                      + Add an alias
                    </button>
                  </div>
                </div>

                {draft.kind === "dealer" && (
                  <div className="rounded-lg border border-slate-700 p-3 text-sm">
                    <label className="flex items-center gap-2 text-slate-300">
                      <input
                        type="checkbox"
                        checked={draft.ciro_member}
                        onChange={(e) =>
                          setDraft({ ...draft, ciro_member: e.target.checked })
                        }
                      />
                      CIRO member (as the site states it)
                    </label>
                    <label className="mt-2 flex items-center gap-2 text-slate-300">
                      <input
                        type="checkbox"
                        checked={draft.offers_retail_accounts}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            offers_retail_accounts: e.target.checked,
                          })
                        }
                      />
                      Offers retail accounts
                    </label>
                    <div className="mt-2 flex items-center gap-3 text-xs text-slate-400">
                      {selected.registration_checked_at
                        ? `Registration checked ${selected.registration_checked_at.slice(0, 10)}`
                        : "Registration not checked: nothing is shown as registered until it is."}
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          confirmRegistration(!selected.registration_checked_at)
                        }
                      >
                        {selected.registration_checked_at
                          ? "Clear the check"
                          : "I checked it with CIRO"}
                      </Button>
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap gap-2">
                  <Button onClick={saveFirm}>Save</Button>
                  <Button variant="secondary" onClick={rerunMentions}>
                    Re-run mentions (12 months)
                  </Button>
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setMentionProvider(selected.id);
                      setMentionMode("list");
                      setMentionStatus("pending");
                      setOffset(0);
                      setTab("mentions");
                    }}
                  >
                    Review its mentions
                  </Button>
                  <Button variant="ghost" onClick={removeFirm}>
                    Remove
                  </Button>
                </div>

                {(selected.offerings.length > 0 ||
                  selected.offices.length > 0 ||
                  selected.certifications.length > 0) && (
                  <div className="grid gap-3 text-xs text-slate-400 sm:grid-cols-3">
                    <div>
                      <p className={label}>Offerings</p>
                      <ul className="space-y-0.5">
                        {selected.offerings.map((o, i) => (
                          <li key={i}>
                            {o.name}
                            {o.category
                              ? ` · ${categoryName[o.category] ?? o.category}`
                              : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <p className={label}>Offices</p>
                      <ul className="space-y-0.5">
                        {selected.offices.map((o, i) => (
                          <li key={i}>
                            {[o.city, o.region || o.country]
                              .filter(Boolean)
                              .join(", ")}
                            {o.is_head_office ? " (head office)" : ""}
                          </li>
                        ))}
                      </ul>
                    </div>
                    <div>
                      <p className={label}>Certificates</p>
                      <ul className="space-y-0.5">
                        {selected.certifications.map((c, i) => (
                          <li key={i}>
                            {c.standard}
                            {c.verified ? " ✓" : " (unverified)"}
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>
                )}

                <div className="rounded-lg border border-slate-700 p-3 text-xs text-slate-400">
                  <div className="flex flex-wrap items-center gap-3">
                    <span>
                      {selected.mentions_trusted_at
                        ? `Matches trusted ${selected.mentions_trusted_at.slice(0, 10)}: new 0.8 mentions are confirmed as they are found.`
                        : "Matches not trusted yet: its mentions wait for review."}
                    </span>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        trustFirm(
                          selected.id,
                          selected.name,
                          !selected.mentions_trusted_at,
                        )
                      }
                    >
                      {selected.mentions_trusted_at
                        ? "Stop trusting"
                        : "Trust its matches"}
                    </Button>
                  </div>
                </div>

                <div>
                  <div className="flex flex-wrap items-center gap-3">
                    <p className={label}>
                      Its own posts ({selected.release_count})
                    </p>
                    <Button size="sm" variant="secondary" onClick={fetchPosts}>
                      Fetch its posts (24 months)
                    </Button>
                    <span className="text-xs text-slate-500">
                      {selected.releases_checked_at
                        ? `Checked ${selected.releases_checked_at.slice(0, 10)}`
                        : "Not checked yet"}
                    </span>
                  </div>
                  {selected.releases.length > 0 && (
                    <ul className="mt-2 space-y-1 text-xs">
                      {selected.releases.map((r) => (
                        <li key={r.id} className="text-slate-400">
                          <span className="text-slate-500">
                            {r.date ?? "undated"}
                          </span>{" "}
                          <a
                            href={r.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-slate-200 hover:underline"
                          >
                            {r.title}
                          </a>{" "}
                          · {r.chars.toLocaleString()} chars
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {selected.recent_mentions.length > 0 && (
                  <div>
                    <p className={label}>Recent mentions</p>
                    <ul className="space-y-2 text-xs">
                      {selected.recent_mentions.map((m) => (
                        <li key={m.id} className="text-slate-400">
                          <span className="text-slate-200">
                            {m.company.name}
                          </span>{" "}
                          · {m.role_label} · {m.mentioned_on} · {m.status}
                          <div className="text-slate-500">
                            <Highlighted text={m.evidence} alias={m.alias} />
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>
      )}

      {tab === "mentions" && mentionMode === "firms" && (
        <section className="mt-6 space-y-4">
          {queue && (
            <p className="text-sm text-slate-400">
              {queue.firms_to_decide} firms to decide · {queue.low_to_read}{" "}
              low-confidence sentences to read · {queue.trusted_firms} firms
              trusted. Read a firm&apos;s samples; if they are right, trust it
              and its {queue.threshold.toFixed(1)} matches are confirmed in one
              go.
            </p>
          )}
          {queue && queue.cards.length === 0 && (
            <p className="text-sm text-slate-500">Nothing left to decide.</p>
          )}
          {queue?.cards.map((c) => (
            <div
              key={c.id}
              className="rounded-2xl border border-slate-700/60 bg-slate-900/50 p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="font-display text-base font-semibold text-slate-100 hover:underline"
                  onClick={() => openFirm(c.id)}
                >
                  {c.name}
                </button>
                {c.trusted && <Badge variant="success">trusted</Badge>}
                <span className="text-xs text-slate-500">
                  {c.kind === "dealer" ? "Dealer" : "Service"} · {c.companies}{" "}
                  companies ·{" "}
                  {c.roles.map((r) => `${r.label} ${r.n}`).join(", ")} ·
                  aliases: {c.aliases.join(", ")}
                </span>
              </div>

              {!c.trusted && c.pending_high > 0 && (
                <>
                  <p className="mt-3 text-xs uppercase tracking-wide text-slate-500">
                    {Math.min(c.samples.length, c.pending_high)} of{" "}
                    {c.pending_high.toLocaleString()} matches, picked at random
                  </p>
                  <ul className="mt-1 space-y-2 text-sm">
                    {c.samples.map((m) => (
                      <li key={m.id} className="text-slate-300">
                        <span className="text-xs text-slate-500">
                          {m.company.name} · {m.role_label} · {m.mentioned_on}
                          {m.release?.url && (
                            <>
                              {" · "}
                              <a
                                href={m.release.url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="underline decoration-slate-600"
                              >
                                release
                              </a>
                            </>
                          )}
                        </span>
                        <div>
                          <Highlighted text={m.evidence} alias={m.alias} />
                        </div>
                      </li>
                    ))}
                  </ul>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      onClick={() => trustFirm(c.id, c.name, true)}
                    >
                      These are right: confirm all{" "}
                      {c.pending_high.toLocaleString()}
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        setMentionProvider(c.id);
                        setMentionStatus("pending");
                        setOffset(0);
                        setMentionMode("list");
                      }}
                    >
                      Review one by one
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => openFirm(c.id)}
                    >
                      Fix its aliases
                    </Button>
                  </div>
                </>
              )}

              {c.low.length > 0 && (
                <div className="mt-4">
                  <p className="text-xs uppercase tracking-wide text-slate-500">
                    {c.pending_low} low-confidence (the role is in a
                    neighbouring sentence): read each
                  </p>
                  <ul className="mt-1 space-y-2 text-sm">
                    {c.low.map((m) => (
                      <li key={m.id} className="flex gap-3 text-slate-300">
                        <div className="min-w-0 flex-1">
                          <span className="text-xs text-slate-500">
                            {m.company.name} · {m.role_label} · {m.mentioned_on}
                          </span>
                          <div>
                            <Highlighted text={m.evidence} alias={m.alias} />
                          </div>
                        </div>
                        <div className="flex shrink-0 gap-1">
                          <Button
                            size="sm"
                            onClick={() => review([m.id], "confirmed")}
                          >
                            Confirm
                          </Button>
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => review([m.id], "rejected")}
                          >
                            Reject
                          </Button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ))}
        </section>
      )}

      {tab === "mentions" && mentionMode === "list" && (
        <section className="mt-6 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="text-xs text-gold-400 hover:underline"
              onClick={() => {
                setMentionProvider(null);
                setOffset(0);
                setMentionMode("firms");
              }}
            >
              ← Back to firms
            </button>
            <select
              className={`${field} max-w-[10rem]`}
              value={mentionStatus}
              onChange={(e) => {
                setMentionStatus(e.target.value);
                setOffset(0);
              }}
            >
              <option value="pending">Pending</option>
              <option value="confirmed">Confirmed</option>
              <option value="rejected">Rejected</option>
            </select>
            {mentionProvider && (
              <button
                type="button"
                className="text-xs text-gold-400 hover:underline"
                onClick={() => {
                  setMentionProvider(null);
                  setOffset(0);
                }}
              >
                Showing one firm: show all
              </button>
            )}
            <span className="text-xs text-slate-500">
              {mentionTotal.toLocaleString()} mentions, least confident first
            </span>
            <div className="ml-auto flex gap-2">
              <Button
                size="sm"
                onClick={() => review([...ticked], "confirmed")}
                disabled={ticked.size === 0}
              >
                Confirm {ticked.size || ""}
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => review([...ticked], "rejected")}
                disabled={ticked.size === 0}
              >
                Reject {ticked.size || ""}
              </Button>
            </div>
          </div>

          <div className="space-y-2">
            {mentions.length > 0 && (
              <label className="flex items-center gap-2 text-xs text-slate-400">
                <input
                  type="checkbox"
                  checked={ticked.size === mentions.length}
                  onChange={(e) =>
                    setTicked(
                      e.target.checked
                        ? new Set(mentions.map((m) => m.id))
                        : new Set(),
                    )
                  }
                />
                Select this page
              </label>
            )}
            {mentions.map((m) => (
              <div
                key={m.id}
                className="flex gap-3 rounded-xl border border-slate-700/60 bg-slate-900/40 p-3"
              >
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={ticked.has(m.id)}
                  onChange={(e) => {
                    const next = new Set(ticked);
                    if (e.target.checked) next.add(m.id);
                    else next.delete(m.id);
                    setTicked(next);
                  }}
                />
                <div className="min-w-0 flex-1 text-sm">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
                    <button
                      type="button"
                      className="font-medium text-slate-100 hover:underline"
                      onClick={() => openFirm(m.provider_id)}
                    >
                      {m.provider_name}
                    </button>
                    <span>{m.role_label}</span>
                    <span>·</span>
                    <Link
                      href={m.company.path}
                      className="text-gold-400 hover:underline"
                    >
                      {m.company.name}
                    </Link>
                    <span>· {m.mentioned_on}</span>
                    <Badge variant={m.confidence >= 0.8 ? "info" : "warning"}>
                      {m.confidence.toFixed(1)}
                    </Badge>
                    {m.release?.url && (
                      <a
                        href={m.release.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="underline decoration-slate-600"
                      >
                        release
                      </a>
                    )}
                  </div>
                  <p className="mt-1 text-slate-300">
                    <Highlighted text={m.evidence} alias={m.alias} />
                  </p>
                </div>
                <div className="flex shrink-0 flex-col gap-1">
                  {m.status !== "confirmed" && (
                    <Button
                      size="sm"
                      onClick={() => review([m.id], "confirmed")}
                    >
                      Confirm
                    </Button>
                  )}
                  {m.status !== "rejected" && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => review([m.id], "rejected")}
                    >
                      Reject
                    </Button>
                  )}
                </div>
              </div>
            ))}
            {mentions.length === 0 && (
              <p className="text-sm text-slate-500">Nothing here.</p>
            )}
          </div>

          {mentionTotal > 50 && (
            <div className="flex items-center gap-3 text-sm">
              <Button
                size="sm"
                variant="secondary"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - 50))}
              >
                Previous
              </Button>
              <span className="text-slate-500">
                {offset + 1}–{Math.min(offset + 50, mentionTotal)} of{" "}
                {mentionTotal.toLocaleString()}
              </span>
              <Button
                size="sm"
                variant="secondary"
                disabled={offset + 50 >= mentionTotal}
                onClick={() => setOffset(offset + 50)}
              >
                Next
              </Button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
