"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowUpRight,
  Calendar,
  Eye,
  FileText,
  Landmark,
  Mountain,
  Newspaper,
  Users,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { watchlistAPI } from "@/lib/api";
import { exchangeLabel } from "@/lib/companySeo";
import {
  SHACK_EYEBROW,
  SHACK_FRAME_LINES,
  fmtDate,
  type CoreShackCard as CoreShackCardData,
} from "@/lib/coreShack";
import { trackCoreShack } from "@/lib/analytics";
import { isInternalHref } from "@/lib/internalHref";

interface CoreShackCardProps {
  card: CoreShackCardData;
  surface: "home" | "page" | "preview" | "modal";
}

function DossierRow({
  icon: Icon,
  label,
  children,
  href,
  onClick,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  children: React.ReactNode;
  href?: string | null;
  onClick?: () => void;
}) {
  const body = (
    <>
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-gold-400/80" />
      <span className="min-w-0 flex-1">
        <span className="block font-mono text-[10px] uppercase tracking-widest text-slate-500">
          {label}
        </span>
        <span className="block text-sm leading-snug text-slate-200">
          {children}
        </span>
      </span>
      {href && (
        <ArrowUpRight className="mt-1 h-3.5 w-3.5 shrink-0 text-slate-600" />
      )}
    </>
  );
  const cls =
    "flex items-start gap-2.5 rounded-lg px-2 py-1.5 transition-colors hover:bg-slate-800/60";
  if (!href) return <li className={cls}>{body}</li>;
  return (
    <li>
      {isInternalHref(href) ? (
        <Link href={href} className={cls} onClick={onClick}>
          {body}
        </Link>
      ) : (
        <a
          href={href}
          target="_blank"
          rel="noopener noreferrer"
          className={cls}
          onClick={onClick}
        >
          {body}
        </a>
      )}
    </li>
  );
}

/**
 * The Core Shack card: the company's headline and pitch beside the
 * platform's own rows for it. The buyer chose to stand next to its own
 * filings; the reader can check every row with one click, including the
 * ones the company would rather were not there.
 */
export default function CoreShackCard({ card, surface }: CoreShackCardProps) {
  const { accessToken } = useAuth();
  const [watched, setWatched] = useState<boolean | null>(null);
  const [watching, setWatching] = useState(false);
  const frame = useMemo(
    () => SHACK_FRAME_LINES[card.id % SHACK_FRAME_LINES.length],
    [card.id],
  );
  const c = card.company;
  const exch = exchangeLabel(c.exchange);
  const tickerLine = c.ticker ? (exch ? `${exch}: ${c.ticker}` : c.ticker) : "";
  const d = card.dossier;

  useEffect(() => {
    if (surface !== "preview") {
      trackCoreShack("impression", {
        feature_id: card.id,
        company: c.name,
        surface,
      });
    }
  }, [card.id, c.name, surface]);

  // The endpoint is a toggle, so the button must know whether the reader
  // already watches the company before its first click.
  useEffect(() => {
    if (!accessToken || surface === "preview") return;
    let cancelled = false;
    watchlistAPI
      .get(accessToken)
      .then((r: { companies?: { id: number }[] }) => {
        if (!cancelled)
          setWatched((r.companies ?? []).some((x) => x.id === c.id));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [accessToken, c.id, surface]);

  const toggleWatch = async () => {
    if (!accessToken || watching || watched === null) return;
    setWatching(true);
    try {
      const r = await watchlistAPI.toggle(c.id, accessToken);
      setWatched(Boolean((r as { watched?: boolean }).watched));
      trackCoreShack("watch", { feature_id: card.id, company: c.name });
    } catch {
      /* leave the button as it was */
    } finally {
      setWatching(false);
    }
  };

  const profileUrl = card.profile_url || c.url;
  const extra = card.cta && card.cta.url ? card.cta : null;
  const extraExternal = !!extra && !extra.url.startsWith("/");
  const onCta = () =>
    trackCoreShack("cta_click", {
      feature_id: card.id,
      company: c.name,
      surface,
    });

  return (
    <article className="overflow-hidden rounded-2xl border border-gold-500/50 bg-slate-900/80 shadow-[0_0_60px_-20px_rgba(212,161,42,0.35)]">
      {/* ── Label strip: the disclosure is the brand ── */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gold-500/20 bg-gold-500/[0.06] px-4 py-2 sm:px-5">
        <span className="font-mono text-[11px] font-semibold uppercase tracking-[0.18em] text-gold-400">
          {SHACK_EYEBROW}
        </span>
        <span className="text-[11px] text-slate-500">
          Week of {fmtDate(card.start_date)}
          {surface === "page" ? (
            ""
          ) : (
            <>
              {" "}
              ·{" "}
              <Link
                href="/core-shack"
                className="underline-offset-2 hover:text-gold-300 hover:underline"
              >
                about the shack
              </Link>
            </>
          )}
        </span>
      </div>

      <div className="grid gap-0 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
        {/* ── Left: the company and its words ── */}
        <div className="flex flex-col p-4 sm:p-5">
          {card.image_url && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={card.image_url}
              alt={`${c.name} project photo`}
              className="mb-4 aspect-video w-full rounded-xl object-cover"
              loading="lazy"
            />
          )}
          <div className="flex items-center gap-3">
            {c.logo ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={c.logo}
                alt=""
                className="h-12 w-12 shrink-0 rounded-lg bg-white/90 object-contain p-1"
                loading="lazy"
              />
            ) : (
              <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-linear-to-br from-gold-500 to-copper-600 font-display text-xl font-bold text-black">
                {c.name.charAt(0)}
              </div>
            )}
            <div className="min-w-0">
              <Link
                href={c.url}
                onClick={() =>
                  trackCoreShack("profile", {
                    feature_id: card.id,
                    company: c.name,
                  })
                }
                className="block truncate text-lg font-semibold text-white hover:text-gold-300"
              >
                {c.name}
              </Link>
              <div className="flex flex-wrap items-center gap-x-2 text-xs text-slate-400">
                {tickerLine && <span className="font-mono">{tickerLine}</span>}
                {card.price.close !== null && (
                  <span className="font-mono">
                    {card.price.currency} {card.price.close.toFixed(2)}
                    {card.price.change_percent !== null && (
                      <span
                        className={
                          card.price.change_percent >= 0
                            ? "text-emerald-400"
                            : "text-red-400"
                        }
                      >
                        {" "}
                        {card.price.change_percent >= 0 ? "▲" : "▼"}{" "}
                        {Math.abs(card.price.change_percent).toFixed(1)}%
                      </span>
                    )}
                  </span>
                )}
              </div>
            </div>
          </div>

          <h2 className="mt-4 font-display text-xl font-semibold italic leading-tight tracking-tight text-gold-400 text-balance sm:text-2xl">
            {card.headline}
          </h2>
          <p className="mt-2 text-[15px] leading-relaxed text-slate-300">
            {card.pitch}
          </p>
          {card.filings && (
            <p className="mt-2 text-sm leading-relaxed text-slate-400">
              <span className="font-mono text-[10px] uppercase tracking-widest text-slate-500">
                From the company:{" "}
              </span>
              {card.filings.url ? (
                <Link
                  href={card.filings.url}
                  className="underline decoration-slate-600 underline-offset-2 hover:text-gold-300"
                >
                  {card.filings.note}
                </Link>
              ) : (
                card.filings.note
              )}
            </p>
          )}

          <div className="mt-4 flex flex-wrap items-center gap-2">
            {/* Primary: the profile page. The website is one click from there. */}
            <Link
              href={profileUrl}
              onClick={() =>
                trackCoreShack("profile", {
                  feature_id: card.id,
                  company: c.name,
                  via: "button",
                })
              }
              className="inline-flex min-h-11 items-center gap-1.5 rounded-lg gradient-gold px-5 py-2.5 text-sm font-semibold text-white shadow-gold transition-transform active:scale-95"
            >
              View the company
            </Link>
            <Link
              href={card.ask_socrates_url}
              onClick={() =>
                trackCoreShack("ask_socrates", {
                  feature_id: card.id,
                  company: c.name,
                })
              }
              className="inline-flex min-h-11 items-center rounded-lg border border-gold-500/50 bg-gold-500/10 px-4 py-2.5 text-sm font-semibold text-gold-200 transition-colors hover:bg-gold-500/20"
            >
              Ask Socrates about {c.name.split(" ")[0]}
            </Link>
            {extra &&
              (extraExternal ? (
                <a
                  href={extra.url}
                  target="_blank"
                  rel="noopener noreferrer sponsored"
                  onClick={onCta}
                  className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-slate-600 px-3 py-2 text-sm text-slate-300 transition-colors hover:border-gold-500/50 hover:text-gold-300"
                >
                  {extra.label}
                  <ArrowUpRight className="h-4 w-4" />
                </a>
              ) : (
                <Link
                  href={extra.url}
                  onClick={onCta}
                  className="inline-flex min-h-11 items-center rounded-lg border border-slate-600 px-3 py-2 text-sm text-slate-300 transition-colors hover:border-gold-500/50 hover:text-gold-300"
                >
                  {extra.label}
                </Link>
              ))}
            {accessToken && (
              <button
                type="button"
                onClick={toggleWatch}
                disabled={watching || watched === null}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-slate-600 px-3 py-2 text-sm text-slate-300 transition-colors hover:border-gold-500/50 hover:text-gold-300 disabled:opacity-50"
              >
                <Eye className="h-4 w-4" />
                {watched === null ? "Watch" : watched ? "Watching" : "Watch"}
              </button>
            )}
          </div>

          {/* The three chips: live figures the company cannot edit. */}
          {card.stats.length > 0 && (
            <dl className="mt-5 grid grid-cols-3 gap-2">
              {card.stats.map((s) => (
                <div
                  key={s.key}
                  className="rounded-lg border border-slate-700/60 bg-slate-800/40 px-2.5 py-2"
                >
                  <dt className="truncate font-mono text-[10px] uppercase tracking-widest text-slate-500">
                    {s.label}
                  </dt>
                  <dd className="truncate text-base font-semibold text-slate-100">
                    {s.value}
                  </dd>
                  {s.note && (
                    <dd className="truncate text-[11px] text-slate-500">
                      {s.note}
                    </dd>
                  )}
                </div>
              ))}
            </dl>
          )}
        </div>

        {/* ── Right: the dossier ── */}
        <div className="border-t border-slate-700/60 bg-slate-900/60 p-4 sm:p-5 lg:border-l lg:border-t-0">
          <p className="mb-2 font-mono text-[10px] uppercase tracking-widest text-slate-500">
            What the platform shows
          </p>
          <ul className="space-y-0.5">
            <DossierRow
              icon={Newspaper}
              label="Latest release"
              href={d.latest_release?.url}
              onClick={() =>
                trackCoreShack("source_click", { kind: "release" })
              }
            >
              {d.latest_release ? (
                <>
                  {d.latest_release.title}
                  <span className="text-slate-500">
                    {" "}
                    · {fmtDate(d.latest_release.date)}
                  </span>
                </>
              ) : (
                <span className="text-slate-500">No release on record.</span>
              )}
            </DossierRow>
            <DossierRow
              icon={Landmark}
              label="Last financing"
              href={d.last_financing?.url}
              onClick={() =>
                trackCoreShack("source_click", { kind: "financing" })
              }
            >
              {d.last_financing ? (
                <>
                  {d.last_financing.amount_text || "Amount not stated"}{" "}
                  {d.last_financing.type.toLowerCase()}
                  {d.last_financing.price_per_share
                    ? ` at $${d.last_financing.price_per_share.toFixed(2)}`
                    : ""}
                  <span className="text-slate-500">
                    {" "}
                    ·{" "}
                    {d.last_financing.is_closed
                      ? "closed"
                      : d.last_financing.status}
                    {d.last_financing.announced_date
                      ? `, announced ${fmtDate(d.last_financing.announced_date)}`
                      : ""}
                  </span>
                </>
              ) : (
                <span className="text-slate-500">No financing on record.</span>
              )}
            </DossierRow>
            <DossierRow
              icon={Mountain}
              label="Flagship project"
              href={d.flagship?.url}
              onClick={() =>
                trackCoreShack("source_click", { kind: "project" })
              }
            >
              {d.flagship ? (
                <>
                  {d.flagship.name}
                  <span className="text-slate-500">
                    {d.flagship.commodity ? ` · ${d.flagship.commodity}` : ""}
                    {d.flagship.stage ? ` · ${d.flagship.stage}` : ""}
                  </span>
                </>
              ) : (
                <span className="text-slate-500">No project on record.</span>
              )}
            </DossierRow>
            <DossierRow
              icon={Users}
              label="Insiders, 90 days (SEDI)"
              href={d.insiders.url}
              onClick={() =>
                trackCoreShack("source_click", { kind: "insiders" })
              }
            >
              {d.insiders.filings_count ? (
                <>
                  {d.insiders.buy_count} buy
                  {d.insiders.buy_count === 1 ? "" : "s"},{" "}
                  {d.insiders.sell_count} sell
                  {d.insiders.sell_count === 1 ? "" : "s"}
                  {d.insiders.net_value ? (
                    <span
                      className={
                        d.insiders.net_value > 0
                          ? "text-emerald-400"
                          : "text-red-400"
                      }
                    >
                      {" "}
                      · net {d.insiders.net_value > 0 ? "+" : "−"}$
                      {Math.abs(d.insiders.net_value).toLocaleString(
                        undefined,
                        { maximumFractionDigits: 0 },
                      )}
                    </span>
                  ) : (
                    <span className="text-slate-500"> · quiet</span>
                  )}
                </>
              ) : (
                <span className="text-slate-500">No filings on record.</span>
              )}
            </DossierRow>
            <DossierRow
              icon={Calendar}
              label="Next event"
              href={d.next_event?.url}
            >
              {d.next_event ? (
                <>
                  {d.next_event.label}
                  <span className="text-slate-500">
                    {" "}
                    · {fmtDate(d.next_event.date)}
                  </span>
                </>
              ) : (
                <span className="text-slate-500">Nothing scheduled.</span>
              )}
            </DossierRow>
            <DossierRow icon={FileText} label="Releases, 90 days">
              {d.releases_90d} press release{d.releases_90d === 1 ? "" : "s"}
            </DossierRow>
          </ul>
        </div>
      </div>

      {/* ── Footer: the frame, then the disclosure ── */}
      <div className="flex flex-col gap-1 border-t border-gold-500/20 px-4 py-2.5 text-[11px] leading-relaxed text-slate-500 sm:flex-row sm:items-center sm:justify-between sm:px-5">
        <span className="italic">{frame}</span>
        <span className="font-medium text-gold-500/90">{card.disclosure}</span>
      </div>
    </article>
  );
}
