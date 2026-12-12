import Link from "next/link";
import AskSocratesLink from "@/components/socrates/AskSocratesLink";
import { companyHref } from "@/lib/companyUrl";
import {
  RECORD_API_BASE,
  RECORD_REVALIDATE,
  cadAmount,
  cadPrice,
  listingNote,
  longDate,
  type RecordCompany,
} from "./recordFormat";

/**
 * The guides' A/B arm B (lib/experiments.ts, guide1; the A/B roadmap's
 * Experiment 4): the guide's own record, its three newest rows, inside the
 * "Try it on a real company" block, each with a question for Socrates. The
 * rows come from the endpoints the guide's "in the record" section already
 * reads (technical reports, LIFE rounds, flow-through rounds); the record
 * section further down is unchanged in both arms.
 *
 * The questions are wordings that already pass the preset check, so a row
 * asks nothing new: a report's is the profile's "What does {report}
 * assume?" (row.report), a round's the financing cards' "How do these terms
 * compare with {company}'s previous raises?" (row.financing).
 *
 * A server component, passed to the client block as a node and shown by
 * GuideFeedSlot to arm B only. Nothing when the API does not answer.
 */

export type GuideFeedKind = "reports" | "life" | "flow_through";

type ReportRow = {
  document_id: number;
  title: string;
  type_label: string;
  project: string | null;
  date: string;
  company: RecordCompany;
};

type LifeRow = {
  financing_id: number;
  company: RecordCompany;
  announced_date: string | null;
  closing_date: string | null;
  amount: number;
  price: number | null;
};

type FlowRow = {
  financing_id: number;
  company: RecordCompany;
  closing_date: string;
  ft_amount: number;
  ft_price: number | null;
};

type Row = {
  key: string;
  company: RecordCompany;
  what: string;
  question: string;
  ask: string;
};

const PATHS: Record<GuideFeedKind, string> = {
  reports: "report-stats/technical-reports/",
  life: "financing-stats/life/",
  flow_through: "financing-stats/flow-through/",
};

const HEADINGS: Record<GuideFeedKind, string> = {
  reports: "The newest reports on file",
  life: "The newest LIFE rounds on file",
  flow_through: "The newest flow-through rounds on file",
};

function roundQuestion(name: string, terms: (string | null)[]): string {
  return `How do these terms compare with ${name}'s previous raises? The round: ${terms
    .filter(Boolean)
    .join(", ")}.`;
}

function rows(kind: GuideFeedKind, data: Record<string, unknown>): Row[] {
  if (kind === "reports") {
    return ((data.recent as ReportRow[]) || []).slice(0, 3).map((r) => ({
      key: `d${r.document_id}`,
      company: r.company,
      what: `${r.type_label}${r.project ? ` on the ${r.project}` : ""}, dated ${longDate(r.date)}`,
      question: `What does ${r.title} assume?`,
      ask: "What does it assume?",
    }));
  }
  if (kind === "life") {
    const open = (data.open as LifeRow[]) || [];
    const recent = (data.recent as LifeRow[]) || [];
    const seen = new Set<number>();
    return [...open, ...recent]
      .filter((r) => !seen.has(r.financing_id) && seen.add(r.financing_id))
      .slice(0, 3)
      .map((r) => {
        const isOpen = open.includes(r);
        const price = r.price ? ` at ${cadPrice(r.price)}` : "";
        const day = isOpen ? r.announced_date : r.closing_date;
        return {
          key: `f${r.financing_id}`,
          company: r.company,
          what: `LIFE offering of ${cadAmount(r.amount)}${price}, ${isOpen ? "announced" : "closed"}${day ? ` ${longDate(day)}` : ""}`,
          question: roundQuestion(r.company.name, [
            "LIFE offering",
            cadAmount(r.amount),
            r.price ? `at $${Number(r.price).toFixed(3)} a share` : null,
            r.announced_date ? `announced ${r.announced_date}` : null,
          ]),
          ask: "Compare with its past raises",
        };
      });
  }
  return ((data.recent as FlowRow[]) || []).slice(0, 3).map((r) => ({
    key: `f${r.financing_id}`,
    company: r.company,
    what: `Flow-through ${cadAmount(r.ft_amount)}${r.ft_price ? ` at ${cadPrice(r.ft_price)}` : ""}, closed ${longDate(r.closing_date)}`,
    question: roundQuestion(r.company.name, [
      "Flow-through placement",
      cadAmount(r.ft_amount),
      r.ft_price ? `at $${Number(r.ft_price).toFixed(3)} a share` : null,
      `closed ${r.closing_date}`,
    ]),
    ask: "Compare with its past raises",
  }));
}

export default async function GuideFeed({ kind }: { kind: GuideFeedKind }) {
  let data: Record<string, unknown> | null = null;
  try {
    const r = await fetch(`${RECORD_API_BASE}/${PATHS[kind]}`, {
      next: { revalidate: RECORD_REVALIDATE },
    });
    if (r.ok) data = (await r.json()) as Record<string, unknown>;
  } catch {
    data = null;
  }
  const list = data ? rows(kind, data) : [];
  if (list.length === 0) return null;
  return (
    <div className="mb-5" data-testid="guide-feed">
      <p className="mb-2 text-sm font-semibold text-slate-200">
        {HEADINGS[kind]}
      </p>
      <ul className="list-none space-y-2 pl-0">
        {list.map((r) => (
          <li
            key={r.key}
            className="flex flex-col gap-2 rounded-lg border border-slate-700 bg-slate-900/40 px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between"
          >
            <p className="m-0 min-w-0 text-sm leading-snug text-slate-300">
              <Link
                href={companyHref(r.company)}
                className="font-semibold text-gold-400 hover:underline"
              >
                {r.company.name}
              </Link>
              {listingNote(r.company)}: {r.what}.
            </p>
            <AskSocratesLink
              question={r.question}
              companyId={r.company.id}
              companyName={r.company.name}
              via="guide_feed"
              className="self-start shrink-0 sm:self-center"
            >
              {r.ask}
            </AskSocratesLink>
          </li>
        ))}
      </ul>
    </div>
  );
}
