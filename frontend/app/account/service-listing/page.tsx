"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { SignInRequired } from "@/components/auth";
import { ApiError } from "@/lib/api";
import {
  directoryAPI,
  type MyListing,
  type MyListings,
} from "@/lib/serviceDirectory";

/**
 * /account/service-listing: the directory profiles a firm's member manages
 * (backend account/service-listings/). Members edit the basics; the
 * categories and the release mentions stay with the editors.
 */

type Form = Pick<
  MyListing,
  | "tagline"
  | "description"
  | "hq_city"
  | "hq_region"
  | "hq_country"
  | "phone"
  | "general_email"
  | "linkedin_url"
  | "employee_band"
  | "commodities"
  | "serves_worldwide"
> & { founded_year: string; service_regions: string };

function toForm(l: MyListing): Form {
  return {
    tagline: l.tagline,
    description: l.description,
    hq_city: l.hq_city,
    hq_region: l.hq_region,
    hq_country: l.hq_country,
    phone: l.phone,
    general_email: l.general_email,
    linkedin_url: l.linkedin_url,
    employee_band: l.employee_band,
    commodities: l.commodities,
    serves_worldwide: l.serves_worldwide,
    founded_year: l.founded_year ? String(l.founded_year) : "",
    service_regions: l.service_regions.join(", "),
  };
}

const field =
  "mt-1 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 focus:border-gold-500 focus:outline-none";

function ListingEditor({
  listing,
  commodityChoices,
}: {
  listing: MyListing;
  commodityChoices: MyListings["commodity_choices"];
}) {
  const [saved, setSaved] = useState(listing);
  const [form, setForm] = useState<Form>(toForm(listing));
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const set = <K extends keyof Form>(k: K, v: Form[K]) =>
    setForm((f) => ({ ...f, [k]: v }));

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    setErrors({});
    try {
      const r = await directoryAPI.updateListing(listing.id, {
        ...form,
        founded_year: form.founded_year ? Number(form.founded_year) : null,
        service_regions: form.service_regions as unknown as string[],
      });
      setSaved(r);
      setForm(toForm(r));
      setMsg("Saved. The public page shows it within a few minutes.");
    } catch (err) {
      const body = err instanceof ApiError ? err.body : null;
      const errs =
        body && typeof body === "object" && "errors" in body
          ? ((body as { errors: Record<string, string> }).errors ?? {})
          : {};
      setErrors(errs);
      setMsg(
        Object.keys(errs).length
          ? "Not saved: fix the fields marked below."
          : err instanceof Error
            ? err.message
            : "Save failed",
      );
    } finally {
      setBusy(false);
    }
  };

  const text = (
    k: keyof Form,
    label: string,
    opts: { max?: number; placeholder?: string; type?: string } = {},
  ) => (
    <label className="block text-xs text-slate-400">
      {label}
      <input
        type={opts.type ?? "text"}
        maxLength={opts.max}
        placeholder={opts.placeholder}
        value={String(form[k] ?? "")}
        onChange={(e) => set(k, e.target.value as never)}
        className={field}
      />
      {errors[k] && (
        <span className="mt-1 block text-red-400">{errors[k]}</span>
      )}
    </label>
  );

  return (
    <form
      onSubmit={save}
      className="space-y-5 rounded-xl border border-slate-700/60 bg-slate-800/40 p-5"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-display text-xl font-semibold text-slate-100">
          {saved.name}
        </h2>
        <Link href={saved.path} className="text-sm text-gold-300 underline">
          View the public page
        </Link>
      </div>
      <p className="text-xs text-slate-500">
        Website {saved.website || "not on record"} · categories{" "}
        {saved.categories.join(", ") || "none"} (editors set these; write to us
        to change them).
      </p>
      {text("tagline", "One line about the firm (120 characters)", {
        max: 120,
      })}
      <label className="block text-xs text-slate-400">
        Description (2,000 characters)
        <textarea
          rows={6}
          maxLength={2000}
          value={form.description}
          onChange={(e) => set("description", e.target.value)}
          className={field}
        />
        {errors.description && (
          <span className="mt-1 block text-red-400">{errors.description}</span>
        )}
      </label>
      <div className="grid gap-4 sm:grid-cols-3">
        {text("hq_city", "Head office city", { max: 100 })}
        {text("hq_region", "Province or state code", {
          max: 10,
          placeholder: "CA-ON",
        })}
        {text("hq_country", "Country", { max: 100 })}
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        {text("general_email", "General email", { type: "email" })}
        {text("phone", "Phone", { max: 40 })}
        {text("linkedin_url", "LinkedIn page", {
          placeholder: "https://www.linkedin.com/company/…",
        })}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {text("founded_year", "Year founded", { placeholder: "1998" })}
        <label className="block text-xs text-slate-400">
          People
          <select
            value={form.employee_band}
            onChange={(e) => set("employee_band", e.target.value)}
            className={field}
          >
            <option value="">Not stated</option>
            {saved.employee_bands.map((b) => (
              <option key={b.value} value={b.value}>
                {b.label}
              </option>
            ))}
          </select>
          {errors.employee_band && (
            <span className="mt-1 block text-red-400">
              {errors.employee_band}
            </span>
          )}
        </label>
      </div>
      <div>
        {text(
          "service_regions",
          "Where you work: region codes, comma-separated",
          { placeholder: "CA-ON, CA-QC, US-NV, PE" },
        )}
        <label className="mt-2 flex min-h-10 items-center gap-2 text-sm text-slate-300">
          <input
            type="checkbox"
            checked={form.serves_worldwide}
            onChange={(e) => set("serves_worldwide", e.target.checked)}
          />
          We work worldwide
        </label>
      </div>
      <fieldset>
        <legend className="text-xs text-slate-400">Commodities</legend>
        <div className="mt-1 flex flex-wrap gap-1.5">
          {commodityChoices.map((c) => {
            const on = form.commodities.includes(c.value);
            return (
              <button
                key={c.value}
                type="button"
                aria-pressed={on}
                onClick={() =>
                  set(
                    "commodities",
                    on
                      ? form.commodities.filter((x) => x !== c.value)
                      : [...form.commodities, c.value],
                  )
                }
                className={`min-h-8 rounded-full border px-3 text-xs ${
                  on
                    ? "border-gold-500/60 bg-gold-500/15 text-gold-200"
                    : "border-slate-700 text-slate-400 hover:border-slate-500"
                }`}
              >
                {c.label}
              </button>
            );
          })}
        </div>
        {errors.commodities && (
          <span className="mt-1 block text-xs text-red-400">
            {errors.commodities}
          </span>
        )}
      </fieldset>
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={busy}
          className="min-h-10 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 text-sm font-semibold text-gold-300 hover:bg-gold-500/20 disabled:opacity-50"
        >
          {busy ? "Saving…" : "Save"}
        </button>
        {msg && <span className="text-sm text-slate-300">{msg}</span>}
      </div>
      <p className="text-[11px] text-slate-500">
        The release mentions on the page come from the companies&apos; own
        releases and cannot be edited here. Something wrong in them? Write to
        info@juniorminingintelligence.com.
      </p>
    </form>
  );
}

export default function ServiceListingPage() {
  const { user } = useAuth();
  const [data, setData] = useState<MyListings | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      directoryAPI
        .myListings()
        .then(setData)
        .catch((e) =>
          setError(e instanceof Error ? e.message : "Could not load"),
        ),
    [],
  );

  useEffect(() => {
    if (user) load();
  }, [user, load]);

  if (!user) {
    return (
      <SignInRequired
        title="Sign in to manage your firm's profile"
        destination="your directory listing"
      />
    );
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="font-display text-2xl font-semibold text-gold-400">
          Your directory listing
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          The firms whose profile you manage in the{" "}
          <Link href="/services" className="text-gold-300 underline">
            directory
          </Link>
          .
        </p>
      </div>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {data && data.listings.length === 0 && (
        <p className="rounded-xl border border-slate-700/60 p-5 text-sm text-slate-400">
          You do not manage a profile yet. Find your firm in the{" "}
          <Link href="/services" className="text-gold-300 underline">
            directory
          </Link>{" "}
          and claim it from its page.
        </p>
      )}
      {data?.listings.map((l) => (
        <ListingEditor
          key={l.id}
          listing={l}
          commodityChoices={data.commodity_choices}
        />
      ))}
      {data && data.requests.length > 0 && (
        <section>
          <h2 className="mb-2 text-sm font-semibold text-slate-300">
            Your requests
          </h2>
          <ul className="space-y-1 text-sm text-slate-400">
            {data.requests.map((r) => (
              <li key={r.id}>
                {r.intent === "claim" ? "Claim" : "Removal"} of{" "}
                <Link href={r.path} className="text-slate-200 hover:underline">
                  {r.provider}
                </Link>
                : {r.status_label}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
