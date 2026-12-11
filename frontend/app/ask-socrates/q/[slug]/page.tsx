import type { Metadata } from "next";
import Link from "next/link";
import Image from "next/image";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import SiteHeader from "@/components/SiteHeader";
import SocratesMarkdown from "@/components/socrates/SocratesMarkdown";
import EvidencePanel from "@/components/socrates/EvidencePanel";
import { AskQuestionLink } from "@/components/socrates/AskSocratesLink";
import AnswerShareRow from "@/components/socrates/AnswerShareRow";
import {
  CITES_NOT_RECOMMENDS,
  PUBLISHED_ANSWER_LABEL,
  THESIS_REASONS_HIDDEN,
  THESIS_TURN_LABEL,
  receiptLine,
} from "@/lib/socrates";
import type { SocratesSource } from "@/types/api";
import { jsonLd } from "@/lib/jsonLd";
import { companyHref } from "@/lib/companyUrl";
import { fmtDayToronto } from "@/lib/format";
import { DESCRIPTION_MAX, TITLE_MAX, cutAtWord } from "@/lib/metaDescription";

const ASK_SUFFIX = " · Ask Socrates";

const BASE = "https://juniorminingintelligence.com";
const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// How long a page taken down can still be served. Unpublish and delete call
// revalidatePath (app/ask-socrates/actions.ts), but that reaches only the
// pm2 instance that ran it (Next 16 keeps invalidations in process memory),
// and the editor's queue calls none: on 2026-11-22 ten of the 44 pages taken
// down still answered minutes later. A minute, since 2026-11-23 (was ten);
// at a few dozen pages the extra renders cost nothing worth counting.
export const revalidate = 60;

/* An answer is public only once the superuser publishes it on
   /admin/socrates-answers, so there is nothing to prerender at build time;
   an empty list keeps the route on ISR. */
export function generateStaticParams() {
  return [];
}

interface PublicTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  mode: string;
  sources: SocratesSource[];
  follow_up: string | null;
  tools_called: string[];
  created_at: string;
  /** A thesis whose owner kept the reasons private: no text (Cross-Examine
   *  My Thesis, backend core/socrates_thesis.py). */
  reasons_hidden?: boolean;
}

interface CompanyBrief {
  id: number;
  name: string;
  slug?: string | null;
}

interface RelatedAnswer {
  slug: string;
  title: string;
  asked_at: string | null;
}

interface PublicDialogue {
  slug: string;
  title: string;
  company: CompanyBrief | null;
  /** The one live company the answer is about (its own, else the one its
   *  question names), for the profile link (2026-12-11). Absent from an API
   *  older than that day. */
  about_company?: CompanyBrief | null;
  /** Other published answers: the same company's first, then the same
   *  subject (backend reader_questions.answers_related_to). */
  related?: RelatedAnswer[];
  /** When the first question was put. Absent from an API older than
   *  2026-11-22; the first turn's own date stands in. */
  asked_at?: string;
  /** The first answer's opening, as the answers list shows it. */
  excerpt?: string | null;
  published_at: string | null;
  updated_at: string;
  turns: PublicTurn[];
}

// Toronto's day, not the UTC server's: an evening question read as the next
// day here while the answers list showed the day it was asked.
function longDate(iso: string) {
  return fmtDayToronto(iso, "long");
}

// null only on an API 404 (an unknown or unpublished slug). Anything else
// throws (lib/apiFetch.ts), so a dropped connection is never cached as a
// 404 page for the ISR window.
async function fetchDialogue(slug: string): Promise<PublicDialogue | null> {
  return fetchJsonOr404<PublicDialogue>(
    `${API_BASE_URL}/socrates/public/${encodeURIComponent(slug)}/`,
    { next: { revalidate } },
  );
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const d = await fetchDialogue(slug);
  if (!d) return { title: "Ask Socrates" };
  const first = d.turns.find((t) => t.role === "assistant");
  // Cut at a word (2026-12-08): sliced at 160, every snippet ended mid-word.
  const description = cutAtWord(
    (first?.content || d.title).replace(/[*_`#>|]/g, ""),
    DESCRIPTION_MAX,
  );
  // A page that sets `openGraph` replaces the root's, image included, and
  // inherits the root's generic `twitter` block: until 2026-12-02 a link to
  // an answer showed on X as the site's title with no picture. Both carry
  // the answer's own card now (app/og/answer/[slug]/route.tsx).
  const card = `/og/answer/${encodeURIComponent(d.slug)}`;
  return {
    // The question cut to fit 70 characters with " · Ask Socrates" kept, and
    // no site name after it (2026-12-08): 23 of 26 titles ran 73 to 163 and
    // the results page cut "Ask Socrates" off. The h1 keeps the question.
    title: {
      absolute: `${cutAtWord(d.title, TITLE_MAX - ASK_SUFFIX.length)}${ASK_SUFFIX}`,
    },
    description,
    alternates: { canonical: `${BASE}/ask-socrates/q/${d.slug}` },
    openGraph: {
      title: d.title,
      description,
      url: `${BASE}/ask-socrates/q/${d.slug}`,
      type: "article",
      images: [{ url: card, width: 1200, height: 630, alt: d.title }],
    },
    twitter: {
      card: "summary_large_image",
      // A page's `twitter` replaces the root's whole, so the handle too.
      site: "@JuniorMini82636",
      title: d.title,
      description,
      images: [card],
    },
  };
}

function plain(md: string) {
  return md
    .replace(/[*_`#>|]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * A published dialogue: the question, Socrates' answer with its sources,
 * and the exchange that followed. Static-ish (ISR), indexable, and a
 * canonical home for an answer worth linking to.
 */
export default async function PublicAnswerPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const d = await fetchDialogue(slug);
  if (!d) notFound();

  const firstQ = d.turns.find((t) => t.role === "user");
  const firstA = d.turns.find((t) => t.role === "assistant");
  const askedAt = d.asked_at ?? firstQ?.created_at ?? null;
  const pageUrl = `${BASE}/ask-socrates/q/${d.slug}`;
  const profileCompany = d.about_company ?? d.company ?? null;
  const related = d.related ?? [];
  // Article, not QAPage (SEO plan, 2026-12-09; the plan's own confidence
  // was medium). QAPage is for a page where readers post answers to a
  // question; this answer is written by the site's assistant and chosen for
  // publication by the editor, which is a site-written piece. In the 90
  // days to 2026-12-06 the Q&A appearance earned 36 impressions and no
  // click. The visible label (PUBLISHED_ANSWER_LABEL) says who wrote it.
  const articleJsonLd =
    firstQ && firstA
      ? {
          "@context": "https://schema.org",
          "@type": "Article",
          headline: cutAtWord(plain(d.title), 110),
          description: cutAtWord(plain(d.excerpt || firstA.content), 300),
          articleBody: plain(firstA.content),
          dateCreated: firstQ.created_at,
          datePublished: d.published_at || firstA.created_at,
          dateModified: d.published_at || firstA.created_at,
          author: {
            "@type": "Organization",
            name: "Junior Mining Intelligence",
            url: BASE,
          },
          publisher: {
            "@type": "Organization",
            name: "Junior Mining Intelligence",
            logo: { "@type": "ImageObject", url: `${BASE}/logo.png` },
          },
          image: `${BASE}/og/answer/${encodeURIComponent(d.slug)}`,
          mainEntityOfPage: { "@type": "WebPage", "@id": pageUrl },
          isAccessibleForFree: true,
          ...(profileCompany
            ? {
                about: {
                  "@type": "Corporation",
                  name: profileCompany.name,
                  url: `${BASE}${companyHref(profileCompany)}`,
                },
              }
            : {}),
        }
      : null;

  return (
    <div className="min-h-screen">
      <SiteHeader />
      {articleJsonLd && (
        <script
          type="application/ld+json"
          /* The question is user-typed and the answer model-written: a
             literal "</script>" in either would end the block; jsonLd()
             escapes it. */
          dangerouslySetInnerHTML={{ __html: jsonLd(articleJsonLd) }}
        />
      )}
      <article className="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
        <nav className="mb-6 text-xs text-slate-500" aria-label="Breadcrumb">
          <Link href="/" className="hover:text-gold-300">
            Home
          </Link>
          <span className="mx-1.5">/</span>
          <Link href="/ask-socrates" className="hover:text-gold-300">
            Ask Socrates
          </Link>
          <span className="mx-1.5">/</span>
          <Link href="/ask-socrates/answers" className="hover:text-gold-300">
            Published answers
          </Link>
        </nav>

        <header className="mb-8 flex items-start gap-4">
          <Image
            src="/images/socrates-miner.png"
            alt="Socrates, the Junior Mining Intelligence mascot"
            width={72}
            height={72}
            className="h-16 w-16 shrink-0 rounded-full bg-slate-800/60 object-cover sm:h-[72px] sm:w-[72px]"
          />
          <div>
            <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
              A dialogue with Socrates
              {d.company ? ` · ${d.company.name}` : ""}
            </p>
            <h1 className="mt-1 font-display text-2xl font-semibold italic tracking-tight text-gold-400 sm:text-3xl text-balance">
              {d.title}
            </h1>
            {/* The day it was asked comes first: a dialogue can be published
                weeks after, and "figures are as of the date of the answer"
                named a date the page never showed. */}
            {(askedAt || d.published_at) && (
              <p className="mt-1 text-xs text-slate-500">
                {askedAt && `Asked and answered ${longDate(askedAt)}. `}
                {d.published_at && `Published ${longDate(d.published_at)}. `}
                Figures are as of the day of the answer.
              </p>
            )}
            <p
              data-testid="answer-ai-label"
              className="mt-2 text-xs text-slate-400"
            >
              {PUBLISHED_ANSWER_LABEL}
            </p>
          </div>
        </header>

        <div className="space-y-6">
          {d.turns.map((t) =>
            t.role === "user" ? (
              <div key={t.id} className="flex justify-end">
                <div className="max-w-[85%] rounded-[var(--radius-md)] gradient-gold px-4 py-2.5 text-white">
                  {t.mode === "cross_examine" && (
                    <div className="mb-0.5 text-[11px] font-semibold uppercase tracking-wide text-white/80">
                      Cross-examination
                    </div>
                  )}
                  {t.mode === "recurring" && (
                    <div className="mb-0.5 text-[11px] font-semibold uppercase tracking-wide text-white/80">
                      Asked again on Saturday
                    </div>
                  )}
                  {t.mode === "thesis" && (
                    <div className="mb-0.5 text-[11px] font-semibold uppercase tracking-wide text-white/80">
                      {THESIS_TURN_LABEL}
                    </div>
                  )}
                  {t.reasons_hidden ? (
                    <p className="text-[15px] italic leading-relaxed text-white/85">
                      {THESIS_REASONS_HIDDEN}
                    </p>
                  ) : (
                    <p className="whitespace-pre-wrap text-[15px] leading-relaxed">
                      {t.content}
                    </p>
                  )}
                </div>
              </div>
            ) : (
              <div key={t.id}>
                <div className="mb-1 text-xs font-medium text-slate-400">
                  Socrates
                </div>
                <div className="glass rounded-[var(--radius-md)] border border-slate-700 px-4 py-3">
                  <SocratesMarkdown text={t.content} glossaryLinks={false} />
                  {t.tools_called?.length > 0 && (
                    <p className="mt-3 text-[11px] text-slate-500">
                      {receiptLine(t.tools_called)}
                    </p>
                  )}
                  {t.sources?.length > 0 && (
                    <>
                      <h2 className="mt-3 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Sources
                      </h2>
                      <EvidencePanel
                        compact
                        sources={t.sources}
                        className="mt-1 rounded-lg border border-slate-800 bg-slate-900/60 p-1"
                      />
                    </>
                  )}
                </div>
                {t.follow_up && (
                  /* A member goes to /ask-socrates with the question in the
                     box, as before; a visitor with no session, which is
                     most readers of a published answer, gets it asked in the
                     pop-up here, with the account card (2026-11-26). */
                  <AskQuestionLink
                    question={t.follow_up}
                    via="answer_follow_up"
                    className="mt-2 inline-flex max-w-full items-start gap-2 rounded-xl border border-gold-500/50 bg-gold-500/10 px-3.5 py-2 text-left text-sm text-gold-200 transition-colors hover:bg-gold-500/20"
                  >
                    <span className="mt-0.5 shrink-0 font-mono text-[10px] uppercase tracking-widest text-gold-500">
                      Socrates asks
                    </span>
                    <span>{t.follow_up}</span>
                  </AskQuestionLink>
                )}
              </div>
            ),
          )}
        </div>

        <AnswerShareRow
          slug={d.slug}
          url={`${BASE}/ask-socrates/q/${d.slug}`}
          title={d.title}
          excerpt={d.excerpt}
        />

        {/* Where to go next, in the server HTML (2026-12-11): the company's
            profile, which only a source row such as "?tab=insiders" linked,
            and other published answers. Nothing when there is neither. */}
        {(profileCompany || related.length > 0) && (
          <section
            aria-labelledby="more-on-this"
            data-testid="answer-more"
            className="mt-8 border-t border-slate-800 pt-6"
          >
            <h2
              id="more-on-this"
              className="font-display text-lg font-semibold text-gold-400"
            >
              More on this
            </h2>
            {profileCompany && (
              <p className="mt-2 text-sm text-slate-300">
                <Link
                  href={companyHref(profileCompany)}
                  className="inline-flex min-h-11 items-center text-gold-300 underline-offset-2 hover:underline md:min-h-6 lg:min-h-0"
                >
                  {profileCompany.name}: releases, financings, insider filings
                  and reports →
                </Link>
              </p>
            )}
            {related.length > 0 && (
              <>
                <h3 className="mt-4 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Related answers
                </h3>
                <ul className="mt-1 space-y-1 text-sm">
                  {related.map((r) => (
                    <li key={r.slug}>
                      <Link
                        href={`/ask-socrates/q/${r.slug}`}
                        className="inline-flex min-h-11 items-center text-slate-200 underline-offset-2 hover:text-gold-300 hover:underline md:min-h-6 lg:min-h-0"
                      >
                        {r.title}
                      </Link>
                      {r.asked_at && (
                        <span className="ml-2 text-xs text-slate-500">
                          {longDate(r.asked_at)}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        )}

        <footer className="mt-10 rounded-2xl border border-gold-500/30 bg-slate-800/40 p-5 text-center">
          <p className="text-sm italic text-slate-400">
            {CITES_NOT_RECOMMENDS}
          </p>
          <Link
            href={
              d.company
                ? `/ask-socrates?company=${d.company.id}`
                : "/ask-socrates"
            }
            className="mt-3 inline-flex min-h-11 items-center rounded-lg border border-gold-500/40 bg-gold-500/10 px-5 py-2.5 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/20"
          >
            Ask Socrates your own question →
          </Link>
        </footer>
      </article>
    </div>
  );
}
