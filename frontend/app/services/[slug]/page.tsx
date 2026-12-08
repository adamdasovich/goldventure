import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import ClaimPanel from "@/components/services/ClaimPanel";
import DirectoryListing from "@/components/services/DirectoryListing";
import {
  DIRECTORY_PUBLIC,
  directoryServer,
  fmtDay,
  providerIdFromSlug,
  type DirectoryProvider,
} from "@/lib/serviceDirectory";
import { endSentence, fitDescription } from "@/lib/metaDescription";

const BASE = "https://juniorminingintelligence.com";

// Rendered per request: the category pages read the query string (filters,
// page), which an ISR render cannot (DYNAMIC_SERVER_USAGE, a 500). The API
// calls stay cached ten minutes in the fetch cache.
export const dynamic = "force-dynamic";

type Params = Promise<{ slug: string }>;
type SP = Promise<Record<string, string | string[] | undefined>>;

const NOINDEX = DIRECTORY_PUBLIC
  ? {}
  : { robots: { index: false, follow: false } };

function one(v: string | string[] | undefined): string | undefined {
  const s = Array.isArray(v) ? v[0] : v;
  return s ? s.slice(0, 80) : undefined;
}

export async function generateMetadata({
  params,
}: {
  params: Params;
}): Promise<Metadata> {
  const { slug } = await params;
  const id = providerIdFromSlug(slug);
  if (id !== null) {
    const p = await directoryServer.provider(id);
    if (!p) return { title: "Not found", robots: { index: false } };
    // A tagline that does not name the firm is led by its name, and every
    // piece ends a sentence: "Precision & Accuracy Assured Named in 71
    // releases" ran together on 2026-12-08 (lib/metaDescription.ts).
    const m = p.mentions;
    const lead = p.tagline
      ? endSentence(
          p.tagline.toLowerCase().includes(p.name.toLowerCase())
            ? p.tagline
            : `${p.name}: ${p.tagline}`,
        )
      : `${p.name}, ${p.kind_label.toLowerCase()} working with junior miners.`;
    const evidence =
      m.companies_12m > 0
        ? `Named in ${m.named_12m} ${m.named_12m === 1 ? "release" : "releases"} from ${m.companies_12m} ${m.companies_12m === 1 ? "junior miner" : "junior miners"} in the last 12 months.`
        : "";
    const services = p.categories.map((c) => c.name);
    return {
      title: { absolute: `${p.name}: ${p.kind_label} | Directory` },
      description: fitDescription(lead, [
        evidence,
        [
          services.length > 1
            ? `Services: ${services.slice(0, 3).join("; ")}.`
            : "",
          services.length ? `Services: ${services[0]}.` : "",
        ],
        p.hq ? `Based in ${p.hq}.` : "",
        // The firm's own posts the page lists (Ausenco's description was
        // 118 on 2026-12-08 with six of them on the page).
        p.posts.length > 0
          ? `${p.posts.length} of its own ${p.posts.length === 1 ? "post is" : "posts are"} listed.`
          : "",
      ]),
      alternates: { canonical: `${BASE}${p.path}` },
      ...NOINDEX,
    };
  }
  const data = await directoryServer.list({ category: slug });
  if (!data?.category) return { title: "Not found", robots: { index: false } };
  return {
    title: {
      absolute: `${data.category.name}: firms working with junior miners`,
    },
    // The category line alone ran 86 to 112 characters: the count and the
    // firms named most often follow it while there is room.
    description: fitDescription(
      data.category.description ||
        `${data.category.name} that junior miners work with, by how many companies' releases named each one.`,
      [
        data.total > 0
          ? `${data.total} ${data.total === 1 ? "firm" : "firms"} listed.`
          : "",
        [3, 2, 1].map((n) => {
          const names = data.results.slice(0, n).map((r) => r.name);
          if (names.length < n) return "";
          return names.length > 1
            ? `Including ${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}.`
            : `Including ${names[0]}.`;
        }),
      ],
    ),
    alternates: { canonical: `${BASE}/services/${data.category.slug}` },
    ...NOINDEX,
  };
}

function Profile({ p }: { p: DirectoryProvider }) {
  const m = p.mentions;
  const roles = Object.entries(m.by_role_12m).sort((a, b) => b[1] - a[1]);
  return (
    <>
      <nav aria-label="Breadcrumb" className="mb-4 text-sm text-slate-400">
        <Link href="/services" className="hover:text-gold-300">
          Directory
        </Link>
        {p.categories[0] && (
          <>
            {" / "}
            <Link
              href={`/services/${p.categories[0].slug}`}
              className="hover:text-gold-300"
            >
              {p.categories[0].name}
            </Link>
          </>
        )}
      </nav>
      <header className="mb-8">
        <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
          {p.kind_label}
          {p.claimed ? " · claimed by the firm" : ""}
        </p>
        <h1 className="mt-1 font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
          {p.name}
        </h1>
        {p.tagline && (
          <p className="mt-2 max-w-3xl text-lg text-slate-300">{p.tagline}</p>
        )}
        <p className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-400">
          {p.hq && <span>{p.hq}</span>}
          {p.website && (
            <a
              href={p.website}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="text-gold-300 hover:underline"
            >
              {p.domain || p.website}
            </a>
          )}
          {p.founded_year && <span>Founded {p.founded_year}</span>}
          {p.employee_band && <span>{p.employee_band} people</span>}
          {p.listed && <span>Listed {p.listed}</span>}
        </p>
      </header>

      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-10">
          <section aria-labelledby="evidence-heading">
            <h2
              id="evidence-heading"
              className="font-display text-xl font-semibold text-slate-100"
            >
              Named in junior miners&apos; releases
            </h2>
            {m.companies_12m > 0 ? (
              <>
                <p className="mt-2 text-slate-300">
                  <span className="font-semibold tabular-nums text-gold-300">
                    {m.named_12m}
                  </span>{" "}
                  release{m.named_12m === 1 ? "" : "s"} from{" "}
                  <span className="font-semibold tabular-nums text-gold-300">
                    {m.companies_12m}
                  </span>{" "}
                  compan{m.companies_12m === 1 ? "y" : "ies"} named {p.name} in
                  the last 12 months
                  {roles.length > 0 &&
                    `: ${roles.map(([r, n]) => `${r.toLowerCase()} ${n}`).join(", ")}`}
                  .
                </p>
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full min-w-[420px] text-sm">
                    <thead>
                      <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
                        <th className="py-1.5 pr-3 font-medium">Company</th>
                        <th className="py-1.5 pr-3 text-right font-medium">
                          Releases
                        </th>
                        <th className="py-1.5 text-right font-medium">
                          Latest
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {m.companies.map((c) => (
                        <tr key={c.id} className="border-t border-slate-800">
                          <td className="py-1.5 pr-3">
                            <Link
                              href={c.path}
                              className="text-slate-100 hover:text-gold-300"
                            >
                              {c.name}
                            </Link>
                            {c.ticker && (
                              <span className="ml-1 font-mono text-xs text-slate-500">
                                {c.ticker}
                              </span>
                            )}
                          </td>
                          <td className="py-1.5 pr-3 text-right tabular-nums text-slate-300">
                            {c.times}
                          </td>
                          <td className="py-1.5 text-right tabular-nums text-slate-400">
                            {fmtDay(c.last)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <p className="mt-2 text-slate-400">
                No release in the last 12 months names {p.name} in a role yet.
              </p>
            )}
          </section>

          {m.recent.length > 0 && (
            <section aria-labelledby="recent-heading">
              <h2
                id="recent-heading"
                className="font-display text-xl font-semibold text-slate-100"
              >
                What the releases say
              </h2>
              <ul className="mt-3 space-y-3">
                {m.recent.map((r, i) => (
                  <li
                    key={`${r.company_path}-${r.date}-${i}`}
                    className="rounded-lg border border-slate-800 bg-slate-900/40 p-3 text-sm"
                  >
                    <p className="flex flex-wrap gap-x-2 text-xs text-slate-500">
                      <span className="tabular-nums">{fmtDay(r.date)}</span>
                      <span>{r.role}</span>
                      <Link
                        href={r.company_path}
                        className="text-slate-300 hover:text-gold-300"
                      >
                        {r.company}
                      </Link>
                      {r.project && <span>{r.project}</span>}
                    </p>
                    <blockquote className="mt-1 text-slate-300">
                      &ldquo;{r.evidence}&rdquo;
                    </blockquote>
                    {r.release && r.release_url && (
                      <a
                        href={r.release_url}
                        target="_blank"
                        rel="noopener noreferrer nofollow"
                        className="mt-1 inline-block text-xs text-gold-300 hover:underline"
                      >
                        {r.release}
                      </a>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {(p.description || p.offerings.length > 0) && (
            <section aria-labelledby="about-heading">
              <h2
                id="about-heading"
                className="font-display text-xl font-semibold text-slate-100"
              >
                In the firm&apos;s words
              </h2>
              {p.description && (
                <div className="mt-2 space-y-2 whitespace-pre-line text-slate-300">
                  {p.description}
                </div>
              )}
              {p.offerings.length > 0 && (
                <ul className="mt-4 grid gap-2 sm:grid-cols-2">
                  {p.offerings.map((o) => (
                    <li
                      key={o.name}
                      className="rounded-lg border border-slate-800 p-3 text-sm"
                    >
                      <p className="font-medium text-slate-100">{o.name}</p>
                      {o.description && (
                        <p className="mt-0.5 text-slate-400">{o.description}</p>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          {p.posts.length > 0 && (
            <section aria-labelledby="posts-heading">
              <h2
                id="posts-heading"
                className="font-display text-xl font-semibold text-slate-100"
              >
                The firm&apos;s own news
              </h2>
              <ul className="mt-3 space-y-1.5 text-sm">
                {p.posts.map((x) => (
                  <li key={x.url} className="flex gap-3">
                    <span className="w-24 shrink-0 tabular-nums text-slate-500">
                      {fmtDay(x.date)}
                    </span>
                    <a
                      href={x.url}
                      target="_blank"
                      rel="noopener noreferrer nofollow"
                      className="text-slate-200 hover:text-gold-300"
                    >
                      {x.title}
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>

        <aside className="space-y-6">
          {p.categories.length > 0 && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Categories
              </h2>
              <ul className="mt-1 flex flex-wrap gap-1.5">
                {p.categories.map((c) => (
                  <li key={c.slug}>
                    <Link
                      href={`/services/${c.slug}`}
                      className="inline-flex min-h-8 items-center rounded-full border border-slate-700 px-3 text-xs text-slate-300 hover:border-gold-500/40"
                    >
                      {c.name}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {p.commodities.length > 0 && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Commodities
              </h2>
              <p className="mt-1 text-sm text-slate-300">
                {p.commodities.join(", ")}
              </p>
            </div>
          )}
          {(p.serves_worldwide || p.regions.length > 0) && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Works in
              </h2>
              <p className="mt-1 text-sm text-slate-300">
                {p.serves_worldwide ? "Worldwide" : p.regions.join(", ")}
              </p>
            </div>
          )}
          {p.offices.length > 0 && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Offices
              </h2>
              <ul className="mt-1 space-y-0.5 text-sm text-slate-300">
                {p.offices.map((o, i) => (
                  <li key={`${o.city}-${i}`}>
                    {[o.city, o.region || o.country].filter(Boolean).join(", ")}
                    {o.head_office ? " (head office)" : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {p.certifications.length > 0 && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Certificates
              </h2>
              <ul className="mt-1 space-y-1 text-sm text-slate-300">
                {p.certifications.map((c, i) => (
                  <li key={`${c.standard}-${i}`}>
                    {c.standard}
                    {c.scope ? `: ${c.scope}` : ""}
                    <span className="block text-xs text-slate-500">
                      {c.checked
                        ? "Checked by Junior Mining Intelligence"
                        : "As stated by the firm"}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {p.registration && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Registration
              </h2>
              <p className="mt-1 text-sm text-slate-300">{p.registration}</p>
            </div>
          )}
          {(p.contacts.email || p.contacts.phone || p.contacts.linkedin) && (
            <div>
              <h2 className="text-xs uppercase tracking-wide text-slate-500">
                Contact
              </h2>
              <ul className="mt-1 space-y-0.5 text-sm">
                {p.contacts.email && (
                  <li>
                    <a
                      href={`mailto:${p.contacts.email}`}
                      className="text-gold-300 hover:underline"
                    >
                      {p.contacts.email}
                    </a>
                  </li>
                )}
                {p.contacts.phone && (
                  <li className="text-slate-300">{p.contacts.phone}</li>
                )}
                {p.contacts.linkedin && (
                  <li>
                    <a
                      href={p.contacts.linkedin}
                      target="_blank"
                      rel="noopener noreferrer nofollow"
                      className="text-gold-300 hover:underline"
                    >
                      LinkedIn
                    </a>
                  </li>
                )}
              </ul>
            </div>
          )}
          <ClaimPanel
            providerId={p.id}
            name={p.name}
            domain={p.domain}
            claimed={p.claimed}
          />
        </aside>
      </div>
    </>
  );
}

/**
 * /services/<id>-<slug>: one firm. /services/<category-slug>: the firms in
 * a category. Both answer a real 404 for anything the API does not know.
 */
export default async function ServicesSlugPage({
  params,
  searchParams,
}: {
  params: Params;
  searchParams: SP;
}) {
  const { slug } = await params;
  const id = providerIdFromSlug(slug);

  if (id !== null) {
    const p = await directoryServer.provider(id);
    if (!p) notFound();
    if (`/services/${slug}` !== p.path) permanentRedirect(p.path);
    return (
      <div className="min-h-screen">
        <SiteHeader />
        <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
          <Profile p={p} />
        </main>
      </div>
    );
  }

  const sp = await searchParams;
  const listParams = {
    q: one(sp.q),
    commodity: one(sp.commodity),
    region: one(sp.region),
    page: one(sp.page),
  };
  const data = await directoryServer.list({ ...listParams, category: slug });
  if (!data?.category) notFound();
  const c = data.category;
  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <nav aria-label="Breadcrumb" className="mb-4 text-sm text-slate-400">
          <Link href="/services" className="hover:text-gold-300">
            Directory
          </Link>
          {c.parent && (
            <>
              {" / "}
              <Link
                href={`/services/${c.parent.slug}`}
                className="hover:text-gold-300"
              >
                {c.parent.name}
              </Link>
            </>
          )}
        </nav>
        <header className="mb-8">
          <h1 className="font-display text-3xl font-semibold tracking-tight text-gold-400 sm:text-4xl">
            {c.name}
          </h1>
          {c.description && (
            <p className="mt-3 max-w-3xl text-slate-300">{c.description}</p>
          )}
        </header>
        <DirectoryListing
          data={data}
          basePath={`/services/${c.slug}`}
          params={listParams}
        />
      </main>
    </div>
  );
}
