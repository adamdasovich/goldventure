import type { Metadata } from "next";
import SiteHeader from "@/components/SiteHeader";
import DirectoryListing from "@/components/services/DirectoryListing";
import { DIRECTORY_PUBLIC, directoryServer } from "@/lib/serviceDirectory";

const BASE = "https://juniorminingintelligence.com";

export const revalidate = 600;

export const metadata: Metadata = {
  title: {
    absolute: "Mining Service Companies and Investment Dealers | Directory",
  },
  description:
    "Assay labs, drillers, geophysical contractors, consultants and investment dealers, with how many junior miners' releases named each one in the last 12 months.",
  alternates: { canonical: `${BASE}/services` },
  ...(DIRECTORY_PUBLIC ? {} : { robots: { index: false, follow: false } }),
};

type SP = Promise<Record<string, string | string[] | undefined>>;

function one(v: string | string[] | undefined): string | undefined {
  const s = Array.isArray(v) ? v[0] : v;
  return s ? s.slice(0, 80) : undefined;
}

/**
 * /services: the directory of firms that work for junior miners, built from
 * the releases that name them (backend core/service_directory.py). Every
 * profile is free; the order is the release evidence, never payment.
 */
export default async function ServicesPage({
  searchParams,
}: {
  searchParams: SP;
}) {
  const sp = await searchParams;
  const params = {
    q: one(sp.q),
    kind: one(sp.kind),
    commodity: one(sp.commodity),
    region: one(sp.region),
    page: one(sp.page),
  };
  const data = await directoryServer.list(params);

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <header className="mb-8">
          <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
            Directory
          </p>
          <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            Service companies and dealers
          </h1>
          <p className="mt-3 max-w-3xl text-slate-300">
            The labs, drillers, geophysical contractors, consultants and
            investment dealers that junior miners work with, and the evidence:
            how many companies&apos; releases named each firm, in what role, in
            the last 12 months. Profiles are free and are not ordered by
            payment.
          </p>
        </header>
        {data ? (
          <DirectoryListing data={data} basePath="/services" params={params} />
        ) : (
          <p className="text-slate-400">
            The directory could not be loaded. Try again in a minute.
          </p>
        )}
        <p className="mt-10 max-w-3xl text-xs text-slate-500">
          Mentions come from the companies&apos; own news releases: the sentence
          that names the firm in a role. A profile&apos;s description, services
          and certificates are the firm&apos;s own words unless marked as
          checked. Is your firm listed? Open its page to claim it, correct it or
          ask for it to be removed.
        </p>
      </main>
    </div>
  );
}
