import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import AskSocratesClient from "./AskSocratesClient";
import AnswerExcerpt, {
  type AnswerExcerptData,
} from "@/components/socrates/AnswerExcerpt";
import { fetchPublicAnswers } from "@/lib/publicAnswers";
import { jsonLd } from "@/lib/jsonLd";
import { SOCRATES_DESCRIPTION } from "@/lib/socrates";
import { CAPABILITY_SECTIONS } from "@/lib/socratesCapabilities";
import { SIGNUP_OFFER_FALLBACK } from "@/lib/signupOffer";

const BASE = "https://juniorminingintelligence.com";

// The task first (2026-11-27, item 15 of the engagement plan): "Ask Socrates"
// as a search belongs to another product (137 impressions in 90 days, no
// click), and nobody searches for him by name yet.
export const metadata: Metadata = {
  title: {
    absolute: "Junior Mining Research Assistant: Ask Socrates",
  },
  // 160 characters (2026-12-08): at 207 the snippet was cut before its end.
  description:
    "Ask Socrates, the research assistant of Junior Mining Intelligence, about any junior miner. He answers from releases, filings and insider reports, with sources.",
  openGraph: {
    title: "Ask Socrates - Junior Mining Intelligence",
    description:
      "A research assistant that reads the filings and shows its sources. Ask about a company, a financing, a resource or a technical report.",
    url: `${BASE}/ask-socrates`,
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Ask Socrates - Junior Mining Intelligence",
      },
    ],
  },
  alternates: { canonical: `${BASE}/ask-socrates` },
};

/* Three published answers for the introduction (2026-11-27, item 14 of the
   engagement plan), one of each kind of question he is asked most: a study's
   assumptions, a raise and the insiders around it, drill results against
   earlier holes. Chosen from the editor's published answers; one taken down
   simply drops out. */
const INTRO_ANSWERS = [
  "what-assumptions-sit-under-the-economics-koryx-copper-just-published-134",
  "athena-gold-corporation-is-raising-money-on-what-terms-and-were-insiders-buying-before-it-115",
  "what-did-red-canyon-resources-just-report-from-the-drill-bit-and-how-does-it-compare-with-its-earlie-150",
];

/**
 * The home of the assistant. The client component reads the query string
 * (?q, ?company, ?dialogue), which is what the Suspense boundary is for.
 */
export default async function AskSocratesPage() {
  const published = await fetchPublicAnswers();
  const answers = INTRO_ANSWERS.map((slug) =>
    published.find((a) => a.slug === slug),
  ).filter((a): a is AnswerExcerptData => Boolean(a));
  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(SOCRATES_JSON_LD) }}
      />
      <Suspense fallback={<AskSocratesIntro answers={answers} />}>
        <AskSocratesClient />
      </Suspense>
    </>
  );
}

/* Who he is, for search engines (2026-11-27, item 15 of the engagement plan):
   the one description the site uses for him, the free offer and the
   publisher (the Organization node in app/layout.tsx). */
const SOCRATES_JSON_LD = {
  "@context": "https://schema.org",
  "@type": "WebApplication",
  "@id": `${BASE}/ask-socrates#app`,
  name: "Ask Socrates",
  url: `${BASE}/ask-socrates`,
  description: SOCRATES_DESCRIPTION,
  // What he can do, from the list the header's button shows
  // (lib/socratesCapabilities.ts), so search engines and the assistants
  // built on them read the same capabilities a reader does (2026-12-08).
  featureList: CAPABILITY_SECTIONS.flatMap((s) => s.items),
  applicationCategory: "BusinessApplication",
  operatingSystem: "Any (web browser)",
  isAccessibleForFree: true,
  offers: {
    "@type": "Offer",
    price: "0",
    priceCurrency: "CAD",
    description: `Free account: ${SIGNUP_OFFER_FALLBACK.fallback_chat_limit} questions a day.`,
  },
  publisher: { "@id": `${BASE}/#organization` },
};

/**
 * What the server sends before the client mounts. The client reads the
 * query string, so without this the HTML of the page was an empty div:
 * 13 words and no h1 (crawl of 2026-11-17). A reader sees it for the
 * moment the assistant takes to load.
 */
function AskSocratesIntro({ answers }: { answers: AnswerExcerptData[] }) {
  return (
    <div className="min-h-screen bg-slate-900">
      <div className="mx-auto max-w-3xl px-4 py-16 sm:px-6">
        <h1 className="font-display text-2xl font-semibold italic tracking-tight text-gold-400 sm:text-3xl">
          Ask Socrates
        </h1>
        <p className="mt-4 text-lg leading-relaxed text-slate-300">
          Socrates is the research assistant of Junior Mining Intelligence. Ask
          about any junior mining company on the TSX, TSXV or CSE and he reads
          the record before answering: news releases, financings, insider
          filings, financial statements and NI 43-101 technical reports.
        </p>
        <p className="mt-4 leading-relaxed text-slate-300">
          Every answer lists the sources it was built from, so you can open the
          release or the filing and check it. He can pull one company&apos;s
          full dossier, screen the database by commodity, stage or market value,
          compare a stock with its JMI index, and read a release or a report in
          full.
        </p>
        <p className="mt-4 leading-relaxed text-slate-300">
          See{" "}
          <Link
            href="/ask-socrates/answers"
            className="text-gold-400 hover:underline"
          >
            answers Socrates has published
          </Link>
          , or browse the{" "}
          <Link href="/companies" className="text-gold-400 hover:underline">
            company database
          </Link>{" "}
          he reads from.
        </p>
        {/* What he can do (2026-12-08): the list the header's "See what
            Socrates can do" opens in the pop-up, which no crawler sees.
            Until then this HTML named five of his abilities in one
            sentence. */}
        <section className="mt-8">
          <h2 className="text-lg font-semibold text-slate-100">
            What he can do
          </h2>
          {CAPABILITY_SECTIONS.map((section) => (
            <div key={section.title} className="mt-4">
              <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-400">
                {section.title}
              </h3>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-slate-300">
                {section.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          ))}
          <p className="mt-4 leading-relaxed text-slate-300">
            <strong className="text-slate-100">What he won&apos;t do:</strong>{" "}
            recommend buying or selling, give price targets, or pass judgment
            (cheap, distressed, a takeover target). He reports the figures and
            the filings&apos; own language, and leaves the conclusions to you.
          </p>
        </section>
        {answers.length > 0 && (
          <section className="mt-8">
            <h2 className="text-lg font-semibold text-slate-100">
              Answers he has given
            </h2>
            <div className="mt-3 space-y-3">
              {answers.map((a) => (
                <AnswerExcerpt key={a.slug} answer={a} via="page_intro" />
              ))}
            </div>
          </section>
        )}
        <p className="mt-8 text-sm text-slate-500">Loading the assistant…</p>
      </div>
    </div>
  );
}
