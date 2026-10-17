/**
 * Ask Socrates: the client-side shape of a conversation, and the copy.
 *
 * The humour lives in the frame (labels, status lines, the empty state) and
 * never in a claim about an issuer. Every line here is a label; the answers
 * themselves come from the model under the persona in
 * backend/claude_integration/socrates.py.
 */

import type { ChatMode, SocratesSource } from "@/types/api";

export type { SocratesSource };

export interface SocratesMessage {
  /** Stable key for React; turn id when loaded from a saved dialogue. */
  id: string;
  role: "user" | "assistant";
  content: string;
  mode?: ChatMode;
  sources?: SocratesSource[];
  followUp?: string | null;
  toolsCalled?: string[];
  /** The answer could not be completed; rendered with the interruption. */
  error?: boolean;
}

/** The message the Cross-examine button sends. Mirrors CROSS_EXAMINE_MESSAGE
 *  on the server; the server's directive does the work. */
export const CROSS_EXAMINE_MESSAGE = "Cross-examine that.";

/** The route of the full page. */
export const ASK_SOCRATES_PATH = "/ask-socrates";

/* Empty-state aphorisms. One is picked per mount; they rotate on reload. */
export const APHORISMS: string[] = [
  "The unexamined drill hole is not worth buying.",
  "I know that I know nothing. I have, however, read four thousand technical reports.",
  "Know thy issuer.",
  "A grade without a width is a rumour with a decimal point.",
  "Every resource is inferred until someone pays to prove otherwise.",
  "The press release says what the company wants you to notice. The filing says the rest.",
  "Ask who sold the shares before you ask who bought them.",
  "Wisdom begins with the cut-off grade.",
];

/* Status lines shown while a tool runs come from the server
   (_TOOL_STATUS_LABELS). These cover the moments before the first tool. */
export const THINKING_LINES: string[] = [
  "Thinking. It is what I do.",
  "Considering the question. Properly.",
  "Weighing the evidence before speaking.",
];

export const LIMIT_REACHED_LINE =
  "Socrates has answered your three for today. He returns after midnight.";

/** "3 questions a day" / "Unlimited questions", from the offer payload. */
export function questionsADay(limit: number): string {
  return limit > 0
    ? `${limit} question${limit === 1 ? "" : "s"} a day`
    : "Unlimited questions";
}

export const ERROR_LINE =
  "Socrates has been handed the hemlock. Try again in a moment.";

export const SIGN_IN_LINE =
  "Socrates answers those he can recognise. Create a free account to get your answer.";

export const CITES_NOT_RECOMMENDS = "Socrates cites. He does not recommend.";

export const MASCOT_TOOLTIP = "Ask Socrates. (Right-click at your own risk.)";

/** Short label on the chip, full question sent. */
export const EXAMPLE_PROMPTS: { label: string; prompt: string }[] = [
  {
    label: "Compare two companies",
    prompt: "Compare Aftermath Silver and Aston Bay stock over 6 months",
  },
  {
    label: "Sector capital raised",
    prompt: "How much capital has the mining sector raised this year?",
  },
  {
    label: "Resource growth",
    prompt: "Has Aston Bay's gold resource grown over time?",
  },
  {
    label: "Who is buying their own stock?",
    prompt: "Which companies had the most insider buying in the last 90 days?",
  },
  {
    label: "Unusual volume",
    prompt: "Find unusual trading volume in Aftermath Silver",
  },
  {
    label: "Who explores lithium?",
    prompt: "What companies are exploring lithium?",
  },
];

export function pickOne<T>(items: T[], seed?: number): T {
  const n = items.length;
  const i =
    typeof seed === "number"
      ? Math.abs(seed) % n
      : Math.floor(Math.random() * n);
  return items[i];
}

/**
 * 'Checked the news archive, technical reports and SEDI filings.' — the
 * Evidence panel's receipt, from the tool names an answer used. Mirrors
 * receipt() on the server so a loaded dialogue reads the same.
 */
export function receiptLine(toolsCalled: string[] | undefined): string {
  // Specific needles first: "reports_financials_*" is a financial statement,
  // not a technical report; "industry_search_news" is the trade press, not
  // the company news archive. First match wins.
  const labels: [string, string][] = [
    ["reports_financials", "the financial statements"],
    ["industry", "metal prices and trade press"],
    ["news", "the news archive"],
    ["reports", "technical reports"],
    ["search_documents", "the document library"],
    ["get_document_context", "the document library"],
    ["insiders", "SEDI insider filings"],
    ["financial", "the market and financing tables"],
    ["insights", "the analytics tools"],
    ["mining", "the company directory"],
    ["glossary", "the glossary"],
    ["guides", "the guides"],
  ];
  const seen: string[] = [];
  for (const t of toolsCalled ?? []) {
    if (!t) continue;
    for (const [needle, label] of labels) {
      if (t.includes(needle)) {
        if (!seen.includes(label)) seen.push(label);
        break;
      }
    }
  }
  if (seen.length === 0) return "";
  if (seen.length === 1) return `Checked ${seen[0]}.`;
  return `Checked ${seen.slice(0, -1).join(", ")} and ${seen[seen.length - 1]}.`;
}

/** De-duplicate sources by url (else title), first seen wins. */
export function mergeSources(groups: SocratesSource[][]): SocratesSource[] {
  const seen = new Set<string>();
  const out: SocratesSource[] = [];
  for (const group of groups) {
    for (const s of group) {
      const key = (s.url || "").replace(/\/+$/, "") || s.title.toLowerCase();
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push(s);
    }
  }
  return out;
}

export const SOURCE_KIND_LABEL: Record<string, string> = {
  release: "News release",
  article: "Trade press",
  report: "Technical report",
  insiders: "Insider filings",
  guide: "Guide",
  glossary: "Glossary",
  company: "Company",
  link: "Link",
  checked: "Checked",
};
