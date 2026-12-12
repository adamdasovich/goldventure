/**
 * Ask Socrates: the client-side shape of a conversation, and the copy.
 *
 * The humour lives in the frame (labels, status lines, the empty state) and
 * never in a claim about an issuer. Every line here is a label; the answers
 * themselves come from the model under the persona in
 * backend/claude_integration/socrates.py.
 */

import type { SocratesReceipt } from "@/lib/receipts";
import type { ChatMode, SocratesSource } from "@/types/api";

export type { SocratesSource };

export interface SocratesMessage {
  /** Stable key for React; turn id when loaded from a saved dialogue. */
  id: string;
  role: "user" | "assistant";
  content: string;
  /** "recurring": a saved user turn the Saturday re-ask wrote ("Ask this
   *  every Saturday"); only ever loaded, never sent. */
  mode?: ChatMode | "recurring";
  sources?: SocratesSource[];
  /** Markers in `content`, by character offset (lib/receipts.ts). */
  receipts?: SocratesReceipt[];
  followUp?: string | null;
  toolsCalled?: string[];
  /** The answer could not be completed; rendered with the interruption. */
  error?: boolean;
  /** The server answered 402: the platform's AI account is out of credit.
   *  Rendered without the retry hint, since no retry can help. */
  paused?: boolean;
  /** False when the server said the question was given back (an answer
   *  that was never written, a failure before any text). Undefined when
   *  nothing is known: a dropped connection, an older server. */
  counted?: boolean;
  /** The failure came after a tool round had been announced. */
  afterTools?: boolean;
  /** Company names his tools could not find on the platform, from the
   *  answer's final event ("Email me when it is added"). Not stored with a
   *  saved dialogue, so a dialogue opened later has none. */
  notOnFile?: string[];
}

/** The message the Cross-examine button sends. Mirrors CROSS_EXAMINE_MESSAGE
 *  on the server; the server's directive does the work. */
export const CROSS_EXAMINE_MESSAGE = "Cross-examine that.";

/** The route of the full page. */
export const ASK_SOCRATES_PATH = "/ask-socrates";

/** The one description of him the site uses wherever it introduces him
 *  (item 11 of the engagement plan, 2026-11-27); written out in the pages'
 *  prose, and read from here by the structured data. */
export const SOCRATES_DESCRIPTION =
  "Ask Socrates is the site's research assistant. Ask about any junior miner and he answers from the releases, filings and insider reports, with his sources listed.";

/** The published-answers library. */
export const SOCRATES_ANSWERS_PATH = "/ask-socrates/answers";

/**
 * A link to the full page with a question prefilled and, optionally, the
 * dialogue scoped to a company. The page never sends a ?q= question by
 * itself (AskSocratesClient), so following one costs nothing until the
 * reader presses Ask.
 */
export function askSocratesHref(question: string, companyId?: number | null) {
  const params = new URLSearchParams({ q: question });
  if (companyId) params.set("company", String(companyId));
  return `${ASK_SOCRATES_PATH}?${params.toString()}`;
}

/** What the hero's "See what Socrates can do!" button prefills. */
export const CAPABILITIES_QUESTION = "What are your capabilities?";

/* The first-question offer a new account gets right after registering
   (lib/firstQuestion.ts picks the question). The pop-up opens on these two
   lines in place of the example chips; the box under it keeps its own
   hint. */
export const WELCOME_HEADLINE = "Your account is ready.";
export const WELCOME_SUBLINE = "Ask your first question.";
export const WELCOME_COMPOSER_HINT = "Or type your own question…";

/** A company a question is sent under: the modal's replayed question, the
 *  first-question offer on a company's page, Start here's watched company. */
export interface SocratesPromptScope {
  companyId: number;
  companyName: string;
}

/** What the pop-up needs to make the first-question offer. `kind` is the
 *  rule that chose the question (lib/firstQuestion.ts), for GA4. */
export interface SocratesWelcomeOffer {
  question: string;
  scope?: SocratesPromptScope;
  kind: string;
}

/** Fired on `window` when an answer has been saved to a dialogue, so the
 *  dashboard's "Start here" can tick its Socrates step without a reload. */
export const SOCRATES_ANSWERED_EVENT = "jmi:socrates-answered";

/**
 * The homepage mascot's link. The page opens with an empty box whose grey
 * hint suggests the capabilities question; nothing is typed for the visitor
 * (owner, 2026-11-22: until then the mascot typed the question into the
 * box). The hint's words are fixed here and the link carries only a flag, so
 * a crafted URL cannot put other text in the box.
 */
export const CAPABILITIES_HINT = `Try "${CAPABILITIES_QUESTION}"`;
export const ASK_SOCRATES_HINT_PARAM = "capabilities";
export const ASK_SOCRATES_HINT_HREF = `${ASK_SOCRATES_PATH}?hint=${ASK_SOCRATES_HINT_PARAM}`;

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

/* The wait, said under the typing bubble (2026-11-27, item 16 of the
   engagement plan). The one answer time the site states (item 11): reader
   answers took a median of 16 s and a p90 of 35 s, Oct 29 to Nov 25. */
export const READING_TIME_LINE =
  "Usually 10 to 40 seconds: he reads the filings first.";

/* Rows of the Evidence trail that are not sources: what a tool consulted
   (found or not), the investor-tool links, the Watch button. The server
   leaves the same out of its citation count (NOT_CITED in
   core/socrates_publishing.py). */
const NOT_SOURCES = new Set(["checked", "tool", "action"]);

/** How many sources he has read so far in the answer being written. */
export function sourcesSoFar(sources: { kind: string }[]): number {
  return sources.filter((s) => !NOT_SOURCES.has(s.kind)).length;
}

/** "1 source so far" / "4 sources so far"; "" for none. */
export function sourcesSoFarLine(n: number): string {
  if (n <= 0) return "";
  return `${n} source${n === 1 ? "" : "s"} so far`;
}

/* What a reader with no question left today is told is in lib/capCopy.ts
   (the cap panel). Until 2026-11-27 it was one line here, "Socrates has
   answered your three for today. He returns after midnight." */

/** "3 questions a day" / "Unlimited questions", from the offer payload. */
export function questionsADay(limit: number): string {
  return limit > 0
    ? `${limit} question${limit === 1 ? "" : "s"} a day`
    : "Unlimited questions";
}

/** A follow-up longer than this is shown whole in the "Next" chip, on as
 *  many lines as it takes; a shorter one keeps its single line. The long
 *  ones are counter-questions (backend core/socrates_wit.py): a figure from
 *  the platform's rows, then the question it raises, and a chip that cut
 *  the text at one line showed the figure and lost the question. The
 *  model's own follow-ups run 60 to 110 characters. */
export const LONG_FOLLOW_UP = 120;

/** The empty box's grey hint once a conversation is under way in the pop-up
 *  or a company's dock. One line at every width: the box is as tall as its
 *  hint, and the first-question hint ("Ask about a company, a financing, a
 *  report… (@ to scope to a company)") is four lines in a pop-up on a 320px
 *  phone, 84px taken from the answer above it. */
export const FOLLOW_UP_HINT = "Ask a follow-up…";

export const ERROR_LINE = "Socrates has been handed the hemlock.";
export const RETRY_HINT = "Try again in a moment.";
/** A failure after the tools ran: he had the material and no answer. */
export const LOST_THREAD_LINE = "Socrates lost his train of thought.";

const NUMBER_WORDS = [
  "zero",
  "one",
  "two",
  "three",
  "four",
  "five",
  "six",
  "seven",
  "eight",
  "nine",
  "ten",
];

/** "This one did not count against your three" for a reader with a daily
 *  cap of `limit`; "" for a reader with none (nothing to count against). */
export function notCountedClause(limit: number): string {
  if (!(limit > 0) || limit > 100) return "";
  return `This one did not count against your ${NUMBER_WORDS[limit] ?? limit}`;
}

/**
 * What the red bubble says (2026-12-04, the personality layer's error
 * states): what went wrong and what to do next, and nothing it cannot
 * know. "Did not count" is said only when the server said so (`counted`
 * false: the question was given back); a dropped connection or an older
 * server leaves it unknown and keeps the plain retry hint. The billing
 * pause gets no retry advice, since no retry can help.
 */
export function errorLine(o: {
  paused?: boolean;
  counted?: boolean;
  afterTools?: boolean;
  limit: number;
}): string {
  if (o.counted !== false) {
    return o.paused ? ERROR_LINE : `${ERROR_LINE} ${RETRY_HINT}`;
  }
  const free = notCountedClause(o.limit);
  if (o.paused) return free ? `${ERROR_LINE} ${free}.` : ERROR_LINE;
  const opening = o.afterTools ? LOST_THREAD_LINE : ERROR_LINE;
  return free
    ? `${opening} ${free}; ask again in a minute.`
    : `${opening} Ask again in a minute.`;
}

/** Under an answer that was never written (he ran out of room, or put
 *  nothing together): the question was given back, said only to a reader
 *  with a cap. */
export function notCountedNote(counted: boolean | undefined, limit: number) {
  const free = counted === false ? notCountedClause(limit) : "";
  return free ? `${free}.` : "";
}

export const SIGN_IN_LINE =
  "Socrates answers those he can recognise. Create a free account to get your answer.";

/* The account card's headline when the question the visitor pressed Ask on
   was kept for after sign-up (lib/pendingAction.ts): every time but an
   expired session, which keeps SIGN_IN_LINE. It leads with that because 27
   of the 38 visitors who saw the card in the 28 days to 2026-11-25 left
   without an account, and nothing on it said the question was not lost. */
export const QUESTION_SAVED_LINE =
  "Your question is saved. Create a free account and Socrates answers it straight away.";

/* The same card for a visit that came from one of our emails
   (lib/emailVisit.ts): the reader has an account, so the card leads with
   signing in and creating an account becomes the small link. */
export const QUESTION_SAVED_MEMBER_LINE =
  "Your question is saved. Sign in and Socrates answers it straight away.";
export const SIGN_IN_MEMBER_LINE =
  "Socrates answers those he can recognise. Sign in to get your answer.";
export const MEMBER_CARD_BODY =
  "You followed a link from one of our emails, so you already have an account. Sign in with the email address it was sent to.";

export const CITES_NOT_RECOMMENDS = "Socrates cites. He does not recommend.";

/** The line at the head of a published answer (/ask-socrates/q/<slug>): who
 *  wrote it, from what, who chose it, and what it is not (SEO plan of
 *  2026-12-09, trust elements: AI labelling on published answers). */
export const PUBLISHED_ANSWER_LABEL =
  "Written by Ask Socrates, this site's AI research assistant, from the sources listed with each answer. Chosen for publication by the editor. Not investment advice.";

export const MASCOT_TOOLTIP = "Ask Socrates. (Right-click at your own risk.)";

/** An example chip: its label, the question it sends and, for the full
 *  page's "What he can do" list (item 1 of the engagement plan, built
 *  2026-11-27), one line on what he does with it. */
export interface ExamplePrompt {
  label: string;
  prompt: string;
  does?: string;
}

/** Short label on the chip, full question sent.
 *  One chip per thing the consolidated tools (2026-10-14) answer in one
 *  call: a company's dossier, the screener, a named person, a release
 *  read in full, the index. The old chips ("unusual volume", "sector
 *  capital raised") leaned on tools that were retired. */
export const EXAMPLE_PROMPTS: ExamplePrompt[] = [
  {
    label: "Dossier on a company",
    does: "One company's projects, resource, cash, financings, insider trades and news, in one answer.",
    prompt:
      "Give me the dossier on Aston Bay Holdings: projects, resource, cash, financings, insider trades and latest news.",
  },
  {
    label: "Screen: copper juniors under C$50M",
    does: "Screens the database by commodity, region, stage and market value.",
    prompt:
      "Which copper juniors in British Columbia have a market cap under C$50 million?",
  },
  {
    label: "Who is buying their own stock?",
    does: "Reads the SEDI insider filings across the sector.",
    prompt:
      "Which companies had the most net insider buying in the last 90 days?",
  },
  {
    label: "Who is this person?",
    does: "Finds a director or financier: the companies, filings and rounds behind the name.",
    prompt:
      "Who is David Harquail, and which junior mining companies has he backed?",
  },
  {
    label: "Read a release",
    does: "Reads a press release in full and says what it actually states.",
    prompt:
      "What did Discovery Silver's most recent news release actually say?",
  },
  {
    label: "How are gold juniors doing?",
    does: "Reads the JMI indexes and the members that moved them.",
    prompt:
      "How is the JMI Gold index doing this month, and which members moved it?",
  },
];

/* Example chips by the role a reader chose at sign-up (2026-11-27, item 17
   of the engagement plan): of 176 accounts, 131 investors (who keep
   EXAMPLE_PROMPTS), 18 prospectors and 13 mining companies. Every question
   here had passed the preset check (fast, from the library, with a source)
   before it was put here; a new wording goes through `npm run presets` and
   `check_socrates_presets --new --ask` first. */
const PLACEMENTS_THIS_WEEK = {
  label: "Placements this week",
  does: "Lists the week's private placements and their price.",
  prompt:
    "What private placements were announced in the past 7 days, and at what price per share?",
};
const RAISING_NOW = {
  label: "Who is raising right now?",
  does: "Lists the financings open now, with their terms.",
  prompt:
    "Which junior miners have a financing open right now, and at what price?",
};
export const ROLE_EXAMPLE_PROMPTS: Record<string, ExamplePrompt[]> = {
  prospector: [
    {
      label: "What is a claim worth?",
      does: "Explains what drives the price of a mineral claim.",
      prompt:
        "What is a mineral claim worth per hectare, and what drives the price?",
    },
    {
      label: "Who is drilling now?",
      does: "Reads the releases for drill programs under way.",
      prompt: "Which junior miners have a drill program running right now?",
    },
    {
      label: "Best recent drill results",
      does: "Finds the month's drill results and their best intercepts.",
      prompt:
        "What were the most notable drill results announced by junior miners in the last 30 days?",
    },
    {
      label: "New resource estimates",
      does: "Finds the resource estimates published in the last 30 days.",
      prompt:
        "Which juniors published an updated resource estimate in the last 30 days?",
    },
    RAISING_NOW,
    {
      label: "Reading an NI 43-101",
      does: "Says what to check first in a technical report.",
      prompt:
        "What should I check first when reading an NI 43-101 technical report?",
    },
  ],
  mining_company: [
    PLACEMENTS_THIS_WEEK,
    RAISING_NOW,
    {
      label: "Studies this month",
      does: "Finds the PEAs and feasibility studies of the last 30 days.",
      prompt:
        "Which juniors announced a PEA, pre-feasibility or feasibility study in the last 30 days?",
    },
    EXAMPLE_PROMPTS[2],
    EXAMPLE_PROMPTS[5],
    EXAMPLE_PROMPTS[1],
  ],
  broker: [
    PLACEMENTS_THIS_WEEK,
    RAISING_NOW,
    {
      label: "Warrants near the money",
      does: "Measures warrant overhang against the share price.",
      prompt:
        "Which juniors have the most warrants close to their current share price?",
    },
    {
      label: "Thinly traded names",
      does: "Measures how long a position would take to sell.",
      prompt:
        "Which junior miners trade too thinly to sell a position quickly?",
    },
    EXAMPLE_PROMPTS[2],
    EXAMPLE_PROMPTS[1],
  ],
};

/** The example chips for a reader: their role's, else EXAMPLE_PROMPTS
 *  (investors, the roles with no set, and a visitor with no session). */
export function examplePromptsFor(userType?: string | null): ExamplePrompt[] {
  return (userType && ROLE_EXAMPLE_PROMPTS[userType]) || EXAMPLE_PROMPTS;
}

/* Cross-Examine My Thesis (2026-12-05; the personality doc, section 7). The
   profile's button opens the dock with this in the box and the reader
   writes their reasons after it; the server reads "I'm looking at X
   because ..." as a thesis (backend core/socrates_thesis.py), so the same
   words typed anywhere get the same answer. "The Confession Booth" is a
   nickname for copy, never the button. */
export const THESIS_BUTTON = "Cross-examine my thesis";
export function thesisPrefill(name: string): string {
  return `I'm looking at ${name} because `;
}
/** The chip under a thesis answer: his clarifying question, one tap away. */
export const THESIS_CHIP_LABEL = "One question back";
/** Over the reader's own message once the server answered it as a thesis. */
export const THESIS_TURN_LABEL = "Thesis, cross-examined";
/** On a public page whose owner kept the reasons private. */
export const THESIS_REASONS_HIDDEN = "The reader's reasons are not shown.";

/** "How it is funded": one of the profile's checked wordings, also the
 *  question on the profile's catalyst strip (A/B test prof1), which takes it
 *  from here so the two cannot part. */
export function fundingPrompt(name: string): string {
  return `How has ${name} been funding itself, and on what terms?`;
}

/** The questions about one company: the dock's chips and, the first four,
 *  the question box at the top of a profile's Overview tab. "Against its
 *  index" is for an index member only since 2026-12-06 (the owner: 119 of
 *  414 active companies are in no JMI index, and the answer for them is
 *  "not a constituent"); `inIndex` defaults to true so the presets list
 *  still holds the chip. */
export function companyPrompts(
  name: string,
  inIndex: boolean = true,
): { label: string; prompt: string }[] {
  const all = [
    {
      label: "Full dossier",
      prompt: `Give me the dossier on ${name}: projects, resource, cash, financings, insider trades and latest news.`,
    },
    {
      label: "Latest releases",
      prompt: `What has ${name} announced in its last five press releases?`,
    },
    {
      label: "How it is funded",
      prompt: fundingPrompt(name),
    },
    {
      label: "Insider buying",
      prompt: `Have ${name}'s insiders been buying or selling?`,
    },
    {
      label: "Resource over time",
      prompt: `Has ${name}'s resource grown over time, and in which category?`,
    },
    {
      label: "Technical report",
      prompt: `What does ${name}'s most recent technical report assume?`,
    },
    {
      label: "Against its index",
      prompt: `How has ${name} done against its JMI index?`,
    },
  ];
  return inIndex ? all : all.filter((c) => c.label !== "Against its index");
}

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
      // A button (kind "action") has no URL and the company's name for a
      // title, which a URL-less company row can share: key it apart.
      const key =
        s.kind === "action"
          ? `action:${s.action}:${s.company_id}`
          : (s.url || "").replace(/\/+$/, "") || s.title.toLowerCase();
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
  /* The investor tool showing the same data, filtered to the company
     (claude_integration/socrates.py tool_links). */
  tool: "Investor tool",
  /* A JMI index page, or a member on it (the indexes_* tools). */
  index: "JMI index",
  /* The site's own listings, weekly report and events (site_tools.py). */
  listing: "Property listing",
  weekly: "Weekly report",
  event: "Event",
  /* A button the reader presses (Watch), never an action Socrates takes. */
  action: "Watchlist",
  /* A page read off the web: a company's own site (company_web_read) or
     the allowlisted newswires, press and regulators (web_search/fetch). */
  web: "Web page",
  /* A service company or dealer in the directory (services_tools.py). */
  provider: "Service provider",
};
