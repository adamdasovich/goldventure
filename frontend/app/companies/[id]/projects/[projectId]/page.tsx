import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import { companyHref, parseCompanyIdParam } from "@/lib/companyUrl";
import { tickerLine } from "@/lib/companySeo";
import { titleCase } from "@/lib/companyFormat";
import { STAGE_LABELS } from "@/lib/projectStages";
import { releaseHref } from "@/lib/newsReleases";
import {
  projectHref,
  projectPageIndexable,
  type ProjectDisclosures,
} from "@/lib/companyExtrasApi";
import type { ResourceRow } from "../../CompanyProfileContent";
import {
  BASE,
  fetchCompany,
  fetchDisclosures,
  fetchProject,
  fetchNearbyProjects,
  fetchSiblingProjects,
  parseProjectIdParam,
  projectCompanyId,
  type EconomicStudyRow,
  type ProjectCompany,
  type ProjectDetail,
} from "./projectData";
import { fmtDate, num } from "@/lib/format";
import ServiceProvidersPanel from "@/components/services/ServiceProvidersPanel";
import { toolLiteralNote, toolTitle } from "@/app/investor-tools/tools";
import { projectTitle } from "@/lib/metaDescription";

/**
 * /companies/{id}-{slug}/projects/{projectId}: one mineral project, with
 * everything the platform files under it: location and stage, resource
 * estimates, economic studies, the releases linked to it
 * (NewsRelease.project) and its documents.
 *
 * WHY: 1,359 projects sat behind one row each in the profile's projects
 * table, and a search for a project's name ("Storm copper project") had no
 * page to land on. Resource tables and studies are the platform's own
 * extraction work, so this is content no other page carries.
 *
 * Rendered on demand and cached like the profile (ISR, an hour). proxy.ts
 * answers a real 404 for a project id that does not exist or belongs to
 * another company before this route runs; notFound() below is the fallback.
 */

type Props = { params: Promise<{ id: string; projectId: string }> };

export const revalidate = 3600;

// No project is prerendered: there are ~1,400 and they change rarely. An
// empty list (not a missing export) is what keeps the route ISR rather than
// rendered on every request.
export async function generateStaticParams() {
  return [];
}
export const dynamicParams = true;

const CATEGORY_LABELS: Record<string, string> = {
  proven: "Proven reserve",
  probable: "Probable reserve",
  measured: "Measured",
  mni: "Measured & indicated",
  indicated: "Indicated",
  inferred: "Inferred",
};
const CATEGORY_ORDER = [
  "proven",
  "probable",
  "measured",
  "mni",
  "indicated",
  "inferred",
];
const STANDARD_LABELS: Record<string, string> = {
  ni43101: "NI 43-101",
  jorc: "JORC",
  samrec: "SAMREC",
};
const STUDY_LABELS: Record<string, string> = {
  pea: "Preliminary economic assessment",
  pfs: "Pre-feasibility study",
  fs: "Feasibility study",
  updated_fs: "Updated feasibility study",
};
const RELEASE_TYPE_LABELS: Record<string, string> = {
  drill_results: "Drill results",
  financing: "Financing",
  resource_update: "Resource update",
  study_results: "Study results",
  corporate: "Corporate",
  acquisition: "Acquisition",
  management: "Management",
  other: "News",
};

function fmtTonnes(v?: string | number | null) {
  const n = num(v);
  if (n === null || n <= 0) return null;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)} Mt`;
  if (n >= 1_000) return `${Math.round(n / 1_000)} kt`;
  return `${Math.round(n)} t`;
}
function fmtOunces(v?: string | number | null) {
  const n = num(v);
  if (n === null || n <= 0) return null;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)} Moz`;
  if (n >= 1_000) return `${Math.round(n / 1_000)} koz`;
  return `${Math.round(n)} oz`;
}
function fmtGrade(v?: string | number | null, unit = "g/t") {
  const n = num(v);
  if (n === null || n <= 0) return null;
  return `${n >= 10 ? n.toFixed(1) : n.toFixed(2)} ${unit}`;
}

/** "gold", "rare earths", "multi-metal"; "" for the catch-all "other". */
function commodityWord(key?: string | null): string {
  const k = (key || "").toLowerCase();
  if (!k || k === "other") return "";
  if (k === "multi_metal") return "multi-metal";
  return k.replace(/_/g, " ");
}

function location(p: ProjectDetail): string {
  return [p.province_state, p.country].filter(Boolean).join(", ");
}

function ownership(p: ProjectDetail): number | null {
  const n = num(p.ownership_percentage);
  return n !== null && n > 0 && n < 100 ? n : null;
}

/** Identical (category, tonnes, date, grades) rows are one estimate stored
 *  twice by repeated ingestion; shown once, reserves first. */
function resourceRows(rows: ResourceRow[]): ResourceRow[] {
  const seen = new Set<string>();
  return (
    rows
      .filter((r) => num(r.tonnes))
      .filter((r) => {
        const key = [
          r.category,
          num(r.tonnes),
          r.effective_date,
          num(r.gold_grade_gpt),
          num(r.silver_grade_gpt),
          num(r.copper_grade_pct),
        ].join("|");
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      // Newest estimate first; within one date, reserves before resources in
      // CATEGORY_ORDER. localeCompare returns 0 for equal dates, so the
      // category tie-break runs (a `< ? 1 : -1` never did).
      .sort(
        (a, b) =>
          (b.effective_date || "").localeCompare(a.effective_date || "") ||
          CATEGORY_ORDER.indexOf(a.category || "") -
            CATEGORY_ORDER.indexOf(b.category || ""),
      )
  );
}

// A name that already says what the place is keeps its words (SEO plan of
// 2026-12-09: no "{Metal} Project" after Mine, Project, Property, Deposit).
const NAMED_TAIL =
  /\b(projects?|propert(y|ies)|mines?|deposits?|claims?|area|complex|district|belt|camp|plant|mill|prospects?)$/i;

/** "Plata Silver Project": the page's title and h1. The metal is left out
 *  when the name already holds it ("Eliza Silver" is "Eliza Silver
 *  Project"). */
function projectNamed(p: ProjectDetail): string {
  const name = p.name.trim();
  if (NAMED_TAIL.test(name)) return name;
  const word = commodityWord(p.primary_commodity);
  const metal =
    word && !name.toLowerCase().includes(word.toLowerCase())
      ? ` ${titleCase(word)}`
      : "";
  return `${name}${metal} Project`;
}

/** The province a title may name: only one the location check verified
 *  (Project.location_verified; backend core/project_locations.py). */
function verifiedPlace(p: ProjectDetail): string {
  return p.location_verified && p.province_state ? p.province_state.trim() : "";
}

function pageTitle(p: ProjectDetail, c: ProjectCompany): string {
  return projectTitle(projectNamed(p), c.name, tickerLine(c), verifiedPlace(p));
}

// The commodity pages (lib/commodityFacets.ts) by the project's metal.
const COMMODITY_PAGE: Record<string, [string, string]> = {
  gold: ["gold", "Junior gold companies"],
  silver: ["silver", "Junior silver companies"],
  copper: ["copper", "Junior copper companies"],
  lithium: ["lithium", "Junior lithium companies"],
  nickel: ["nickel", "Junior nickel companies"],
  cobalt: ["cobalt", "Junior cobalt companies"],
  uranium: ["uranium", "Junior uranium companies"],
  rare_earths: ["rare-earths", "Junior rare earth companies"],
  graphite: ["graphite", "Junior graphite companies"],
};
const CRITICAL = new Set([
  "lithium",
  "nickel",
  "cobalt",
  "graphite",
  "rare_earths",
  "copper",
  "uranium",
  "vanadium",
  "manganese",
  "tin",
]);
const STAGE_TERM: Record<string, [string, string]> = {
  grassroots: ["greenfield-exploration", "Greenfield exploration"],
  early_exploration: ["greenfield-exploration", "Greenfield exploration"],
  advanced_exploration: ["drill-program", "Drill program"],
  resource: ["mineral-resource", "Mineral resource"],
  pea: [
    "preliminary-economic-assessment-pea",
    "Preliminary economic assessment (PEA)",
  ],
  pfs: ["feasibility-study", "Feasibility study"],
  fs: ["feasibility-study", "Feasibility study"],
};
const METAL_TERM: Record<string, [string, string]> = {
  gold: ["grade-g-t", "Grade (g/t)"],
  silver: ["silver-grade-g-t", "Silver grade (g/t)"],
  uranium: ["uranium-u3o8", "Uranium (U3O8)"],
  rare_earths: ["ree-rare-earth-elements", "Rare earth elements"],
  lithium: ["battery-grade-lithium", "Battery-grade lithium"],
  nickel: ["class-1-nickel", "Class 1 nickel"],
  graphite: ["graphite-natural-vs-synthetic", "Natural vs synthetic graphite"],
  copper: ["copper-equivalent-cueq", "Copper equivalent (CuEq)"],
};

/** Guides and glossary terms for this project's metal, stage and what is
 *  filed under it (SEO plan of 2026-12-09: a project page carried one guide
 *  link against about ten on a profile). */
function readFurther(
  p: ProjectDetail,
  counts: { resources: number; releases: number; documents: number },
): { href: string; text: string }[] {
  const metal = (p.primary_commodity || "").toLowerCase();
  const out: { href: string; text: string }[] = [];
  const page = COMMODITY_PAGE[metal];
  if (page)
    out.push({ href: `/companies/commodity/${page[0]}`, text: page[1] });
  out.push({
    href: "/guides/how-to-read-ni-43-101-report",
    text: "NI 43-101 explained: how to read a technical report",
  });
  if (
    counts.resources > 0 ||
    ["resource", "pea", "pfs", "fs"].includes(p.project_stage || "")
  )
    out.push({
      href: "/guides/inferred-vs-indicated-vs-measured-resources",
      text: "Inferred vs indicated vs measured resources",
    });
  if (counts.releases > 0)
    out.push({
      href: "/guides/how-to-interpret-mining-drill-results",
      text: "How to read mining drill results",
    });
  if (metal === "gold" || metal === "silver")
    out.push({
      href: "/guides/gold-grade-explained",
      text: "Gold grade explained",
    });
  if (metal === "uranium")
    out.push({
      href: "/guides/junior-uranium-stocks",
      text: "Junior uranium stocks",
    });
  else if (CRITICAL.has(metal))
    out.push({
      href: "/guides/critical-minerals-guide",
      text: "Critical minerals guide",
    });
  const stage = STAGE_TERM[p.project_stage || ""];
  if (stage) out.push({ href: `/glossary/${stage[0]}`, text: stage[1] });
  const term = METAL_TERM[metal];
  if (term) out.push({ href: `/glossary/${term[0]}`, text: term[1] });
  if (counts.documents > 0)
    out.push({ href: "/glossary/qualified-person", text: "Qualified person" });
  return out;
}

/** Two sentences from fields we hold; nothing asserted that is not stored. */
function summary(
  p: ProjectDetail,
  c: ProjectCompany,
  counts: {
    resources: number;
    studies: number;
    releases: number;
    documents: number;
  },
): string[] {
  const ticker = tickerLine(c);
  const commodity = commodityWord(p.primary_commodity);
  const where = location(p);
  const stage = p.project_stage
    ? STAGE_LABELS[p.project_stage] || p.project_stage.replace(/_/g, " ")
    : "";
  const article = /^[aeio]/i.test(commodity || "mineral") ? "an" : "a";
  let s1 = `${p.name} is ${article} ${commodity || "mineral"} project`;
  if (where) s1 += ` in ${where}`;
  if (stage) s1 += `, at the ${stage} stage`;
  const own = ownership(p);
  s1 += own
    ? `. ${c.name}${ticker ? ` (${ticker})` : ""} holds ${own}% of it`
    : `, held by ${c.name}${ticker ? ` (${ticker})` : ""}`;

  return [`${s1}.`, filedSentence(counts)];
}

/** "2 resource estimates and 14 news releases are filed under it here.",
 *  naming the first `limit` kinds on file (all of them by default).
 *  `compact` gives "On file here: 2 resource estimates." for a description
 *  with less room, and "" when nothing is on file. */
function filedSentence(
  counts: {
    resources: number;
    studies: number;
    releases: number;
    documents: number;
  },
  limit = 4,
  compact = false,
): string {
  const parts: string[] = [];
  const add = (n: number, one: string, many: string) => {
    if (n > 0) parts.push(`${n} ${n === 1 ? one : many}`);
  };
  add(counts.resources, "resource estimate", "resource estimates");
  add(counts.studies, "economic study", "economic studies");
  add(counts.releases, "news release", "news releases");
  add(counts.documents, "document", "documents");
  const shown = parts.slice(0, limit);
  const listed =
    shown.length > 1
      ? `${shown.slice(0, -1).join(", ")} and ${shown[shown.length - 1]}`
      : shown[0];
  const singular = shown.length === 1 && shown[0].startsWith("1 ");
  if (compact) return listed ? `On file here: ${listed}.` : "";
  return listed
    ? `${listed} ${singular ? "is" : "are"} filed under it here.`
    : "No resource estimate, study or release is filed under it here yet.";
}

function contentCounts(
  project: ProjectDetail,
  disclosures: ProjectDisclosures | null,
) {
  return {
    resources: resourceRows(project.resources || []).length,
    studies: (project.economic_studies || []).length,
    releases: disclosures?.release_count ?? 0,
    documents: disclosures?.document_count ?? 0,
  };
}

/** company + project, or null when either is missing or they do not match. */
async function load(rawSegment: string, rawProject: string) {
  const companyId = parseCompanyIdParam(rawSegment);
  const projectId = parseProjectIdParam(rawProject);
  if (companyId === null || projectId === null) return null;
  const [company, project] = await Promise.all([
    fetchCompany(companyId),
    fetchProject(projectId),
  ]);
  if (!company || !project || projectCompanyId(project) !== company.id)
    return null;
  return { company, project };
}

const NOT_FOUND_METADATA: Metadata = {
  title: "Project Not Found",
  robots: { index: false, follow: true },
  alternates: { canonical: `${BASE}/companies` },
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { id: rawSegment, projectId: rawProject } = await params;
  const loaded = await load(rawSegment, rawProject);
  if (!loaded) return NOT_FOUND_METADATA;
  const { company, project } = loaded;

  // Only a fetched list can be judged thin; a failed fetch leaves the page
  // indexable (the body throws, so ISR keeps the last good render).
  let disclosures: ProjectDisclosures | null = null;
  let judged = true;
  try {
    disclosures = await fetchDisclosures(company.id, project.id);
  } catch {
    judged = false;
  }
  if (judged && !disclosures) return NOT_FOUND_METADATA;
  const counts = contentCounts(project, disclosures);
  const indexable = !judged || projectPageIndexable(counts);

  const canonicalUrl = `${BASE}${projectHref(company, project.id)}`;
  const title = pageTitle(project, company);
  const [s1] = summary(project, company, counts);
  // The whole "filed under it here" sentence, else as many of its kinds as
  // fit: dropped whole, the description was s1 alone, about 110 characters
  // (Bing reports those as short, 2026-12-08). Then the compact "On file
  // here: ..." form: 18 of 658 pages read on 2026-12-08 had an s1 of 115 to
  // 119 characters that no full sentence fitted after.
  const description =
    s1.length <= 160
      ? ([4, 3, 2, 1]
          .map((n) => `${s1} ${filedSentence(counts, n)}`)
          .concat(
            [4, 3, 2, 1]
              .map((n) => filedSentence(counts, n, true))
              .filter(Boolean)
              .map((f) => `${s1} ${f}`),
          )
          .find((d) => d.length <= 160) ?? s1)
      : `${s1.slice(0, 157).replace(/\s+\S*$/, "")}…`;

  // `robots` is set either way: the parent layout's thin-profile rule would
  // otherwise noindex every project of a company without a description.
  return {
    title: { absolute: title },
    description,
    robots: indexable
      ? { index: true, follow: true }
      : { index: false, follow: true },
    alternates: { canonical: canonicalUrl },
    openGraph: {
      title,
      description,
      type: "website",
      url: canonicalUrl,
      siteName: "Junior Mining Intelligence",
      images: [
        {
          url: `/og/company/${rawSegment}`,
          width: 1200,
          height: 630,
          alt: `${project.name}, ${company.name}`,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [`/og/company/${rawSegment}`],
    },
  };
}

function ResourceTable({ rows }: { rows: ResourceRow[] }) {
  const showGold = rows.some(
    (r) => num(r.gold_grade_gpt) || num(r.gold_ounces),
  );
  const showSilver = rows.some(
    (r) => num(r.silver_grade_gpt) || num(r.silver_ounces),
  );
  const showCopper = rows.some((r) => num(r.copper_grade_pct));
  const th = "text-right font-medium px-4 py-2.5";
  const td =
    "px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap";
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
        <thead>
          <tr className="bg-slate-800/60 text-slate-400">
            <th className="text-left font-medium px-4 py-2.5">Category</th>
            <th className={th}>Tonnes</th>
            {showGold && (
              <>
                <th className={th}>Au g/t</th>
                <th className={th}>Au oz</th>
              </>
            )}
            {showSilver && (
              <>
                <th className={th}>Ag g/t</th>
                <th className={th}>Ag oz</th>
              </>
            )}
            {showCopper && <th className={th}>Cu %</th>}
            <th className="text-left font-medium px-4 py-2.5">Effective</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-t border-slate-800">
              <td className="px-4 py-2.5 text-slate-200">
                {CATEGORY_LABELS[r.category || ""] ||
                  titleCase(r.category) ||
                  "—"}
                {r.standard && STANDARD_LABELS[r.standard] && (
                  <span className="ml-2 text-[10px] uppercase tracking-wider text-slate-500">
                    {STANDARD_LABELS[r.standard]}
                  </span>
                )}
              </td>
              <td className={`${td} text-slate-200`}>
                {fmtTonnes(r.tonnes) || "—"}
              </td>
              {showGold && (
                <>
                  <td className={td}>{fmtGrade(r.gold_grade_gpt) || "—"}</td>
                  <td className={td}>{fmtOunces(r.gold_ounces) || "—"}</td>
                </>
              )}
              {showSilver && (
                <>
                  <td className={td}>{fmtGrade(r.silver_grade_gpt) || "—"}</td>
                  <td className={td}>{fmtOunces(r.silver_ounces) || "—"}</td>
                </>
              )}
              {showCopper && (
                <td className={td}>
                  {fmtGrade(r.copper_grade_pct, "%") || "—"}
                </td>
              )}
              <td className="px-4 py-2.5 text-slate-300 whitespace-nowrap">
                {fmtDate(r.effective_date) || "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Study figures as stored: NPV and capex in millions of the study's own
 * currency (C$ for a study recorded in Canadian dollars, else US$), AISC in
 * US$/oz. */
function StudyCard({ s }: { s: EconomicStudyRow }) {
  const prefix = s.currency === "CAD" ? "C$" : "US$";
  const moneyM = (v?: string | number | null) => {
    const n = num(v);
    return n === null
      ? null
      : `${prefix}${n >= 100 ? n.toFixed(0) : n.toFixed(1)}M`;
  };
  const figures: [string, string | null][] = [
    ["NPV (5%)", moneyM(s.npv_5_usd)],
    ["IRR", num(s.irr_percent) !== null ? `${num(s.irr_percent)}%` : null],
    [
      "Payback",
      num(s.payback_years) !== null ? `${num(s.payback_years)} years` : null,
    ],
    ["Initial capex", moneyM(s.initial_capex_usd)],
    [
      "AISC",
      num(s.aisc_per_oz) !== null
        ? `US$${Math.round(num(s.aisc_per_oz)!).toLocaleString("en-US")}/oz`
        : null,
    ],
    [
      "Mine life",
      num(s.mine_life_years) !== null
        ? `${num(s.mine_life_years)} years`
        : null,
    ],
    [
      "Annual production",
      s.annual_production_oz
        ? `${s.annual_production_oz.toLocaleString("en-US")} oz`
        : null,
    ],
    [
      "Gold price assumed",
      num(s.gold_price_assumption) !== null
        ? `US$${Math.round(num(s.gold_price_assumption)!).toLocaleString("en-US")}/oz`
        : null,
    ],
  ];
  const shown = figures.filter(([, v]) => v);
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h3 className="font-semibold text-slate-100">
          {STUDY_LABELS[s.study_type] || titleCase(s.study_type)}
        </h3>
        <span className="text-xs text-slate-500">
          {fmtDate(s.release_date)}
          {s.report_url && /^https?:\/\//i.test(s.report_url) && (
            <>
              {" · "}
              <a
                href={s.report_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-gold-400 hover:text-gold-300 hover:underline"
              >
                Report ↗
              </a>
            </>
          )}
        </span>
      </div>
      {shown.length > 0 ? (
        <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {shown.map(([k, v]) => (
            <div key={k} className="rounded-lg bg-slate-800/40 px-3 py-2">
              <dt className="text-xs text-slate-500">{k}</dt>
              <dd className="text-sm font-semibold text-white tabular-nums">
                {v}
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="text-sm text-slate-500">
          No figures were extracted from this study.
        </p>
      )}
    </div>
  );
}

export default async function ProjectPage({ params }: Props) {
  const { id: rawSegment, projectId: rawProject } = await params;
  const loaded = await load(rawSegment, rawProject);
  if (!loaded) notFound();
  const { company, project } = loaded;

  const [disclosures, siblings, nearby] = await Promise.all([
    fetchDisclosures(company.id, project.id),
    fetchSiblingProjects(company.id),
    fetchNearbyProjects(project.id),
  ]);
  if (!disclosures) notFound();

  const profileHref = companyHref(company);
  const ticker = tickerLine(company);
  const resources = resourceRows(project.resources || []);
  const studies = (project.economic_studies || [])
    .slice()
    .sort((a, b) => ((a.release_date || "") < (b.release_date || "") ? 1 : -1));
  const counts = contentCounts(project, disclosures);
  const intro = summary(project, company, counts);
  const others = siblings.filter((p) => p.id !== project.id);
  const lat = num(project.latitude);
  const lon = num(project.longitude);
  const own = ownership(project);

  const facts: [string, React.ReactNode][] = [
    [
      "Company",
      <Link
        key="c"
        href={profileHref}
        className="text-gold-400 hover:underline"
      >
        {company.name}
        {ticker ? ` (${ticker})` : ""}
      </Link>,
    ],
  ];
  if (commodityWord(project.primary_commodity))
    facts.push([
      "Commodity",
      titleCase(commodityWord(project.primary_commodity)),
    ]);
  if (location(project)) facts.push(["Location", location(project)]);
  if (project.project_stage)
    facts.push([
      "Stage",
      titleCase(
        STAGE_LABELS[project.project_stage] ||
          project.project_stage.replace(/_/g, " "),
      ),
    ]);
  if (own) facts.push(["Ownership", `${own}%`]);
  if (project.is_flagship) facts.push(["Flagship", "Yes"]);
  if (lat !== null && lon !== null)
    facts.push(["Coordinates", `${lat.toFixed(4)}, ${lon.toFixed(4)}`]);
  if (project.last_drill_program)
    facts.push(["Last drill program", fmtDate(project.last_drill_program)]);
  if (project.acquisition_date)
    facts.push(["Acquired", fmtDate(project.acquisition_date)]);

  return (
    <>
      <SiteHeader active="/companies" />

      <div className="min-h-screen bg-slate-900">
        <div className="bg-gradient-to-b from-slate-800 to-slate-900 border-b border-slate-700">
          <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
            <nav className="text-sm mb-6" aria-label="Breadcrumb">
              <ol className="flex flex-wrap items-center gap-x-2 text-slate-400">
                <li>
                  <Link href="/" className="hover:text-gold-400">
                    Home
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href="/companies" className="hover:text-gold-400">
                    Companies
                  </Link>
                </li>
                <li>/</li>
                <li>
                  <Link href={profileHref} className="hover:text-gold-400">
                    {company.name}
                  </Link>
                </li>
                <li>/</li>
                <li className="text-slate-300">{project.name}</li>
              </ol>
            </nav>

            <h1 className="font-display text-2xl sm:text-3xl md:text-4xl font-semibold text-gold-400 tracking-tight italic break-words">
              {projectNamed(project)}
            </h1>
            <p className="text-slate-400 mt-1 text-sm">
              {[
                location(project),
                project.project_stage
                  ? titleCase(
                      STAGE_LABELS[project.project_stage] ||
                        project.project_stage.replace(/_/g, " "),
                    )
                  : "",
                `${company.name}${ticker ? ` (${ticker})` : ""}`,
                project.is_flagship ? "Flagship project" : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>

            <div className="mt-6 flex flex-col gap-3 text-lg text-slate-300 max-w-3xl leading-relaxed">
              {intro.map((s, i) => (
                <p key={i}>{s}</p>
              ))}
            </div>

            <div className="flex flex-wrap gap-3 mt-6">
              <Link
                href={profileHref}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                &larr; {company.name} profile
              </Link>
              {company.website && (
                <a
                  href={company.website}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                  className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
                >
                  Company website &nearr;
                </a>
              )}
            </div>
          </div>
        </div>

        <main className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-12 flex flex-col gap-12">
          <section id="project-facts">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Key facts</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
                <tbody>
                  {facts.map(([k, v]) => (
                    <tr
                      key={k}
                      className="border-b border-slate-800 last:border-0"
                    >
                      <th
                        scope="row"
                        className="text-left font-medium text-slate-400 px-4 py-2.5 w-40 sm:w-56 align-top"
                      >
                        {k}
                      </th>
                      <td className="text-slate-200 px-4 py-2.5 tabular-nums">
                        {v}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {project.description && (
            <section id="project-description">
              <h2 className="text-2xl font-bold text-gold-400 mb-4">
                About {project.name}
              </h2>
              <p className="text-slate-300 leading-relaxed whitespace-pre-line">
                {project.description}
              </p>
            </section>
          )}

          {resources.length > 0 && (
            <section id="project-resources">
              <h2 className="text-2xl font-bold text-gold-400 mb-4">
                Mineral resource estimates
              </h2>
              <p className="text-slate-400 text-sm mb-4">
                {resources.length} reported estimate
                {resources.length === 1 ? "" : "s"}, newest first. Categories
                are as disclosed by {company.name}; inferred material carries
                the lowest confidence and cannot support a reserve.
              </p>
              <ResourceTable rows={resources} />
              <p className="text-slate-400 text-sm mt-3">
                How the categories differ:{" "}
                <Link
                  href="/guides/inferred-vs-indicated-vs-measured-resources"
                  className="text-gold-400 hover:underline"
                >
                  Inferred vs Indicated vs Measured
                </Link>
                . Compare reports over time with{" "}
                <Link
                  href={`/investor-tools/resource-growth?company_id=${company.id}`}
                  className="text-gold-400 hover:underline"
                >
                  {toolTitle("resource-growth")}
                </Link>
                {toolLiteralNote("resource-growth")}.
              </p>
            </section>
          )}

          {studies.length > 0 && (
            <section id="project-studies">
              <h2 className="text-2xl font-bold text-gold-400 mb-4">
                Economic studies
              </h2>
              <div className="flex flex-col gap-4">
                {studies.map((s) => (
                  <StudyCard key={s.id} s={s} />
                ))}
              </div>
              <p className="text-slate-500 text-xs mt-3">
                Figures as extracted from each study, in US dollars as the
                studies report them. Open the report before relying on one.
              </p>
            </section>
          )}

          {disclosures.releases.length > 0 && (
            <section id="project-news">
              <h2 className="text-2xl font-bold text-gold-400 mb-5 flex items-baseline gap-3">
                News releases
                <span className="text-sm font-normal text-slate-500">
                  {disclosures.release_count} on file
                </span>
              </h2>
              <ol className="flex flex-col divide-y divide-slate-800 border-y border-slate-800">
                {disclosures.releases.map((r) => {
                  const href = releaseHref(r.url, company.website);
                  return (
                    <li
                      key={r.id}
                      className="py-4 flex flex-col sm:flex-row sm:gap-6"
                    >
                      <time
                        dateTime={r.release_date || undefined}
                        className="text-slate-500 text-sm whitespace-nowrap sm:w-28 shrink-0 sm:pt-0.5"
                      >
                        {fmtDate(r.release_date) || "Undated"}
                      </time>
                      <div className="min-w-0 flex-1">
                        <h3 className="text-slate-200 leading-snug font-medium">
                          {href ? (
                            <a
                              href={href}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="hover:text-gold-400"
                            >
                              {r.title}
                            </a>
                          ) : (
                            r.title
                          )}
                        </h3>
                        {r.summary && (
                          <p className="text-slate-400 text-sm mt-1 leading-relaxed">
                            {r.summary}
                          </p>
                        )}
                        <span className="inline-block mt-2 text-[11px] uppercase tracking-wide px-2 py-0.5 rounded border border-slate-700 text-slate-400">
                          {RELEASE_TYPE_LABELS[r.release_type] ||
                            RELEASE_TYPE_LABELS.other}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ol>
              {disclosures.release_count > disclosures.releases.length && (
                <p className="mt-5">
                  <Link
                    href={`${profileHref}/news`}
                    className="text-gold-400 hover:text-gold-300 text-sm font-medium"
                  >
                    All {company.name} news releases →
                  </Link>
                </p>
              )}
            </section>
          )}

          {disclosures.documents.length > 0 && (
            <section id="project-documents">
              <h2 className="text-2xl font-bold text-gold-400 mb-4">
                Documents
              </h2>
              <ul className="divide-y divide-slate-800 border-y border-slate-800">
                {disclosures.documents.map((d) => (
                  <li key={d.id} className="py-3">
                    {/^https?:\/\//i.test(d.url) ? (
                      <a
                        href={d.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-slate-200 hover:text-gold-400 leading-snug break-words"
                      >
                        {d.title}
                      </a>
                    ) : (
                      <span className="text-slate-200 leading-snug break-words">
                        {d.title}
                      </span>
                    )}
                    <div className="mt-1 text-xs text-slate-500">
                      {d.document_type_label}
                      {d.document_date ? ` · ${fmtDate(d.document_date)}` : ""}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <ServiceProvidersPanel projectId={project.id} name={company.name} />

          <section id="read-further">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">
              Read further
            </h2>
            <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-2 text-sm">
              {readFurther(project, counts).map((l) => (
                <li key={l.href}>
                  <Link href={l.href} className="text-gold-300 hover:underline">
                    {l.text}
                  </Link>
                </li>
              ))}
            </ul>
          </section>

          <section id="related">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Related</h2>
            {nearby.length > 0 && (
              <div className="mb-8">
                <h3 className="text-lg font-semibold text-slate-200 mb-3">
                  Other {commodityWord(project.primary_commodity)} projects in{" "}
                  {verifiedPlace(project)}
                </h3>
                <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-2 text-sm">
                  {nearby.map((p) => (
                    <li key={p.id}>
                      <Link
                        href={projectHref(p.company, p.id)}
                        className="text-gold-300 hover:underline"
                      >
                        {p.name}
                      </Link>
                      <span className="text-slate-500">
                        {" "}
                        · {p.company.name}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {others.length > 0 && (
              <div className="mb-8">
                <h3 className="text-lg font-semibold text-slate-200 mb-3">
                  Other {company.name} projects
                </h3>
                <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-2 text-sm">
                  {others.map((p) => {
                    const meta = [
                      titleCase(commodityWord(p.primary_commodity)),
                      p.country,
                    ].filter(Boolean);
                    return (
                      <li key={p.id}>
                        <Link
                          href={projectHref(company, p.id)}
                          className="text-gold-300 hover:underline"
                        >
                          {p.name}
                        </Link>
                        {meta.length > 0 && (
                          <span className="text-slate-500">
                            {" "}
                            · {meta.join(" · ")}
                          </span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
            <div className="flex flex-wrap gap-3">
              <Link
                href={profileHref}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
              >
                {company.name} profile &rarr;
              </Link>
              <Link
                href={`${profileHref}/news`}
                className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
              >
                {company.name} news &rarr;
              </Link>
            </div>
          </section>
        </main>
      </div>
    </>
  );
}
