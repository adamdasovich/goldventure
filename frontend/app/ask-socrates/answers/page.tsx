import type { Metadata } from "next";
import { Suspense } from "react";
import Link from "next/link";
import Image from "next/image";
import SiteHeader from "@/components/SiteHeader";
import { jsonLd } from "@/lib/jsonLd";
import { ASK_SOCRATES_PATH, SOCRATES_ANSWERS_PATH } from "@/lib/socrates";
import type { SocratesPublicRow } from "@/lib/api";
import AnswersList from "./AnswersList";
import AnswerRowList from "./AnswerRowList";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// The list endpoint caches five minutes; publishing revalidates the answer
// page itself, and a new one appears here within this window.
export const revalidate = 300;

export const metadata: Metadata = {
  title: "Published Answers · Ask Socrates",
  description:
    "Questions about junior mining companies, financings, insider trades and technical reports, answered by Ask Socrates from the Junior Mining Intelligence library, with the filings each answer drew on.",
  alternates: { canonical: `${BASE}${SOCRATES_ANSWERS_PATH}` },
  openGraph: {
    title: "Published Answers · Ask Socrates",
    description:
      "Junior mining questions answered from the filings, with every source listed.",
    url: `${BASE}${SOCRATES_ANSWERS_PATH}`,
    type: "website",
  },
};

const breadcrumbJsonLd = {
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  itemListElement: [
    { "@type": "ListItem", position: 1, name: "Home", item: BASE },
    {
      "@type": "ListItem",
      position: 2,
      name: "Ask Socrates",
      item: `${BASE}${ASK_SOCRATES_PATH}`,
    },
    {
      "@type": "ListItem",
      position: 3,
      name: "Published Answers",
      item: `${BASE}${SOCRATES_ANSWERS_PATH}`,
    },
  ],
};

/* An empty list on any failure: the page then says nothing is published
   yet and points at the composer, which is true enough for a reader and
   is replaced at the next revalidation. */
async function fetchAnswers(): Promise<SocratesPublicRow[]> {
  try {
    const res = await fetch(`${API_BASE_URL}/socrates/public/`, {
      next: { revalidate: 300 },
    });
    if (!res.ok) return [];
    const data = (await res.json()) as { results?: SocratesPublicRow[] };
    return data.results ?? [];
  } catch {
    return [];
  }
}

/**
 * /ask-socrates/answers — every dialogue the editor has published, newest
 * first. Socrates needs a free account to ask; these need none to read, so
 * a visitor can see what an answer looks like (the passages, the sources,
 * the follow-up) before spending a question. ?company=<id> keeps one
 * company's answers (the company dock links here that way).
 */
export default async function PublishedAnswersPage() {
  const rows = await fetchAnswers();

  return (
    <div className="min-h-screen">
      <SiteHeader active={ASK_SOCRATES_PATH} />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
        <nav className="mb-6 text-xs text-slate-500" aria-label="Breadcrumb">
          <Link href="/" className="hover:text-gold-300">
            Home
          </Link>
          <span className="mx-1.5">/</span>
          <Link href={ASK_SOCRATES_PATH} className="hover:text-gold-300">
            Ask Socrates
          </Link>
          <span className="mx-1.5">/</span>
          <span className="text-slate-400">Published answers</span>
        </nav>

        <header className="mb-8 flex items-start gap-4">
          <Image
            src="/images/socrates-miner.png"
            alt="Socrates, the Junior Mining Intelligence mascot"
            width={72}
            height={72}
            className="h-16 w-16 shrink-0 rounded-full bg-slate-800/60 object-cover sm:h-[72px] sm:w-[72px]"
          />
          <div className="min-w-0">
            <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
              Ask Socrates
            </p>
            <h1 className="mt-1 font-display text-2xl font-semibold italic tracking-tight text-gold-400 sm:text-3xl text-balance">
              Published answers
            </h1>
            <p className="mt-2 text-sm leading-relaxed text-slate-300">
              Questions readers asked, answered from the library of press
              releases, financings, filings and technical reports. Each answer
              lists the sources it drew on, so you can check it. Figures are as
              of the date of the answer.
            </p>
          </div>
        </header>

        {/* The fallback is the static HTML (AnswerRowList): the list reads
            the URL's filter in the browser, so the server renders up to
            here only. */}
        <Suspense
          fallback={rows.length > 0 ? <AnswerRowList rows={rows} /> : null}
        >
          <AnswersList rows={rows} />
        </Suspense>

        <div className="mt-10 rounded-2xl border border-gold-500/30 bg-slate-800/40 p-5 text-center">
          <p className="text-sm text-slate-300">
            Ask your own question. A free account gives you three a day.
          </p>
          <Link
            href={ASK_SOCRATES_PATH}
            className="mt-3 inline-flex min-h-11 items-center rounded-lg border border-gold-500/60 bg-gold-500/10 px-5 py-2.5 text-sm font-semibold text-gold-200 transition-colors hover:bg-gold-500/20"
          >
            Ask Socrates →
          </Link>
        </div>
      </div>
    </div>
  );
}
