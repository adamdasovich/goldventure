import Link from "next/link";
import type {
  DirectoryCard,
  DirectoryCategory,
  DirectoryList,
} from "@/lib/serviceDirectory";

/**
 * The directory's list view, shared by /services and the category pages:
 * filters (a plain GET form, no client script), the category list and one
 * card per firm. Firms are ordered by how many companies' releases named
 * them in the last 12 months; nothing is sold yet, so no card is promoted.
 */

const COMMODITY_FILTERS: { value: string; label: string }[] = [
  { value: "gold", label: "Gold" },
  { value: "silver", label: "Silver" },
  { value: "copper", label: "Copper" },
  { value: "lithium", label: "Lithium" },
  { value: "uranium", label: "Uranium" },
  { value: "nickel", label: "Nickel" },
  { value: "zinc", label: "Zinc" },
  { value: "rare_earths", label: "Rare earths" },
];

function topRoles(roles: Record<string, number>) {
  return Object.entries(roles)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 2)
    .map(([role, n]) => `${role} ${n}`)
    .join(" · ");
}

function Card({ c }: { c: DirectoryCard }) {
  return (
    <li className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4 transition-colors hover:border-gold-500/40">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link
            href={c.path}
            className="font-display text-lg font-semibold text-slate-100 hover:text-gold-300"
          >
            {c.name}
          </Link>
          <p className="mt-0.5 text-xs uppercase tracking-wide text-slate-500">
            {c.kind_label}
            {c.hq ? ` · ${c.hq}` : ""}
          </p>
        </div>
        {c.claimed && (
          <span className="shrink-0 rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300">
            Claimed
          </span>
        )}
      </div>
      {c.tagline && <p className="mt-2 text-sm text-slate-300">{c.tagline}</p>}
      {c.categories.length > 0 && (
        <p className="mt-2 text-xs text-slate-400">
          {c.categories.map((x) => x.name).join(", ")}
        </p>
      )}
      <p className="mt-3 text-sm text-slate-300">
        {c.companies_12m > 0 ? (
          <>
            Named in{" "}
            <span className="font-semibold tabular-nums text-gold-300">
              {c.named_12m}
            </span>{" "}
            release{c.named_12m === 1 ? "" : "s"} from{" "}
            <span className="font-semibold tabular-nums text-gold-300">
              {c.companies_12m}
            </span>{" "}
            compan{c.companies_12m === 1 ? "y" : "ies"} in the last 12 months
            {Object.keys(c.roles_12m).length > 0 && (
              <span className="block text-xs text-slate-500">
                {topRoles(c.roles_12m)}
              </span>
            )}
          </>
        ) : (
          <span className="text-slate-500">
            No release in the last 12 months names it in a role.
          </span>
        )}
      </p>
    </li>
  );
}

function CategoryList({
  categories,
  active,
}: {
  categories: DirectoryCategory[];
  active?: string;
}) {
  return (
    <nav aria-label="Categories" className="space-y-4 text-sm">
      {(["service", "dealer"] as const).map((kind) => {
        const group = categories.filter((c) => c.kind === kind && c.firms > 0);
        if (!group.length) return null;
        return (
          <div key={kind}>
            <p className="mb-1 text-xs uppercase tracking-wide text-slate-500">
              {kind === "dealer" ? "Investment dealers" : "Service companies"}
            </p>
            <ul className="space-y-0.5">
              {group.map((c) => (
                <li key={c.slug}>
                  <Link
                    href={`/services/${c.slug}`}
                    className={`flex min-h-9 items-center justify-between gap-2 rounded px-2 py-1 hover:bg-slate-800/60 ${
                      active === c.slug ? "text-gold-300" : "text-slate-300"
                    }`}
                  >
                    <span>{c.name}</span>
                    <span className="tabular-nums text-xs text-slate-500">
                      {c.firms}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </nav>
  );
}

export default function DirectoryListing({
  data,
  basePath,
  params,
}: {
  data: DirectoryList;
  basePath: string;
  params: Record<string, string | undefined>;
}) {
  const field =
    "rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 focus:border-gold-500 focus:outline-none";
  const pageHref = (page: number) => {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params))
      if (v && k !== "page") qs.set(k, v);
    if (page > 1) qs.set("page", String(page));
    const s = qs.toString();
    return `${basePath}${s ? `?${s}` : ""}`;
  };
  return (
    <div className="grid gap-8 lg:grid-cols-[220px_minmax(0,1fr)]">
      <aside className="order-2 lg:order-1">
        <CategoryList
          categories={data.categories}
          active={data.category?.slug}
        />
      </aside>
      <div className="order-1 min-w-0 lg:order-2">
        <form
          action={basePath}
          method="get"
          className="mb-5 flex flex-wrap items-end gap-2"
        >
          <label className="flex min-w-0 flex-1 basis-48 flex-col text-xs text-slate-400">
            Name or service
            <input
              name="q"
              defaultValue={params.q ?? ""}
              placeholder="e.g. fire assay, ALS"
              className={`${field} mt-1`}
            />
          </label>
          {!data.category && (
            <label className="flex flex-col text-xs text-slate-400">
              Kind
              <select
                name="kind"
                defaultValue={params.kind ?? ""}
                className={`${field} mt-1`}
              >
                <option value="">All</option>
                <option value="service">Service companies</option>
                <option value="dealer">Investment dealers</option>
              </select>
            </label>
          )}
          <label className="flex flex-col text-xs text-slate-400">
            Commodity
            <select
              name="commodity"
              defaultValue={params.commodity ?? ""}
              className={`${field} mt-1`}
            >
              <option value="">Any</option>
              {COMMODITY_FILTERS.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col text-xs text-slate-400">
            Region code
            <input
              name="region"
              defaultValue={params.region ?? ""}
              placeholder="CA-ON, PE"
              className={`${field} mt-1 w-28`}
            />
          </label>
          <button
            type="submit"
            className="min-h-10 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 text-sm font-semibold text-gold-300 hover:bg-gold-500/20"
          >
            Search
          </button>
        </form>

        <p className="mb-3 text-sm text-slate-400">
          {data.total} firm{data.total === 1 ? "" : "s"}
          {data.pages > 1 ? ` · page ${data.page} of ${data.pages}` : ""}
        </p>
        {data.results.length === 0 ? (
          <p className="rounded-xl border border-slate-700/60 p-6 text-sm text-slate-400">
            No firm in the directory matches. It is new and still growing.
          </p>
        ) : (
          <ul className="grid gap-3 md:grid-cols-2">
            {data.results.map((c) => (
              <Card key={c.id} c={c} />
            ))}
          </ul>
        )}
        {data.pages > 1 && (
          <nav
            aria-label="Pages"
            className="mt-5 flex items-center gap-3 text-sm"
          >
            {data.page > 1 && (
              <Link
                href={pageHref(data.page - 1)}
                className="text-gold-300 hover:underline"
              >
                Previous
              </Link>
            )}
            {data.page < data.pages && (
              <Link
                href={pageHref(data.page + 1)}
                className="text-gold-300 hover:underline"
              >
                Next
              </Link>
            )}
          </nav>
        )}
      </div>
    </div>
  );
}
