import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";
import { SITE_DISCLAIMER } from "@/lib/siteDisclaimer";
import { TERMS_IN_FORCE, TERMS_UPDATED } from "@/lib/terms";

const CANONICAL = "https://juniorminingintelligence.com/terms";

/*
 * In force since 2026-12-09 (SEO plan; the owner read the draft and had it
 * published as it stood). lib/terms.ts holds the switch. The site had no
 * terms page, and the store and the subscriptions need one. Written from
 * what the site does; a fact only the owner or a lawyer can supply is an
 * <Open> note, shown in amber only while the page is a draft and absent in
 * force, so those points are unsaid until he supplies them. The securities
 * paragraph (registering interest in a financing) is the lawyer's to word.
 */

export const metadata: Metadata = {
  title: "Terms of Use",
  description:
    "The terms for using Junior Mining Intelligence: information only, accounts, subscriptions and the store, Ask Socrates, the forums, and how the data may be reused.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Terms of Use | Junior Mining Intelligence",
    description:
      "Information only, not investment advice: the terms for accounts, subscriptions, the store, Ask Socrates, the forums and reusing the data.",
    type: "website",
    url: CANONICAL,
  },
  robots: { index: true, follow: true },
};

function H2({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <h2
      id={id}
      className="text-2xl font-bold text-gold-400 mt-12 mb-4 scroll-mt-24"
    >
      {children}
    </h2>
  );
}

/** A fact the draft does not have yet. Shown only while the page is a
 *  draft: the switch to TERMS_IN_FORCE waits until none is left. */
function Open({ children }: { children: React.ReactNode }) {
  if (TERMS_IN_FORCE) return null;
  return (
    <span className="block my-3 rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-200">
      [{children}]
    </span>
  );
}

const updated = new Date(`${TERMS_UPDATED}T12:00:00Z`).toLocaleDateString(
  "en-CA",
  { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" },
);

export default function TermsPage() {
  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader />
      <main className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
        <nav className="text-sm mb-6">
          <Link href="/" className="text-slate-400 hover:text-gold-400">
            Home
          </Link>
          <span className="text-slate-600 mx-2">/</span>
          <span className="text-slate-300">Terms of Use</span>
        </nav>

        {!TERMS_IN_FORCE && (
          <p
            data-testid="terms-draft"
            className="mb-8 rounded-lg border border-amber-500/50 bg-amber-500/10 px-4 py-3 text-amber-200"
          >
            Draft for review. These terms are not yet in force.
          </p>
        )}

        <h1 className="font-display text-3xl sm:text-4xl font-semibold text-gold-400 mb-3 tracking-tight italic">
          Terms of Use
        </h1>
        <p className="text-slate-400 mb-10">Last updated {updated}</p>

        <article className="prose prose-invert prose-slate max-w-none text-slate-300 leading-relaxed">
          <p>
            Junior Mining Intelligence (&quot;we&quot;, &quot;the site&quot;) is
            an independent publication based in Cobourg, Ontario, Canada, at
            juniorminingintelligence.com. These terms apply to anyone who uses
            the site. Using it means accepting them. Questions go to{" "}
            <a
              href="mailto:info@juniorminingintelligence.com"
              className="text-gold-400 hover:underline"
            >
              info@juniorminingintelligence.com
            </a>
            .
          </p>

          <H2 id="information-only">Information only</H2>
          <p>{SITE_DISCLAIMER}</p>
          <p>
            Nothing on the site is a recommendation to buy, sell or hold a
            security, and nothing on it takes account of your circumstances.
            Company figures (resources, financings, share counts, insider
            trades) are read from the companies&apos; own releases and filings
            and from SEDI; each page links its source, and the source governs
            where the two differ. Junior mining companies are high-risk
            investments, and you can lose all of what you put in.
          </p>

          <H2 id="open-financings">Open financings</H2>
          <p>
            The site lists financing rounds that companies have announced. A
            member can register an interest in a round: the number of shares,
            the amount and contact details.
          </p>
          <Open>
            For legal review: what registering an interest is and is not in
            securities terms (who receives it, whether it is a subscription, who
            may participate, and that the site is not a dealer or an adviser).
          </Open>

          <H2 id="accounts">Accounts</H2>
          <p>
            Some features need a free account: a name, an email address and a
            password. Keep the password to yourself; what is done under your
            account is your responsibility. We may suspend or close an account
            used to break these terms.
          </p>

          <H2 id="subscriptions-and-store">Subscriptions and the store</H2>
          <p>
            Paid plans and store orders are charged in Canadian dollars through
            Stripe, which holds the card details; we never see them. A plan
            renews at the end of each billing period until it is cancelled in
            the Stripe billing portal (linked from the pricing page); access
            runs to the end of the period paid for.
          </p>
          <Open>
            Owner: refunds on a plan (none, or pro rata), and the store&apos;s
            shipping, returns and damaged-item terms.
          </Open>

          <H2 id="paid-placements">Paid placements and advertising</H2>
          <p>
            The Core Shack is the site&apos;s one paid placement: a company pays
            to be featured on the homepage for a week, and the card is labelled
            &ldquo;Paid placement&rdquo; wherever it appears. Its figures are
            the platform&apos;s own and the company cannot remove them. A
            company that pays is read by the same rules as every other.
          </p>

          <H2 id="ask-socrates">Ask Socrates</H2>
          <p>
            Ask Socrates is the site&apos;s research assistant, an AI model that
            answers from the releases, filings and data on file and lists its
            sources. An answer can be wrong or incomplete: check it against the
            sources before relying on it. It does not recommend securities.
            Questions are sent to Anthropic, the model&apos;s provider, to be
            answered, as the{" "}
            <Link href="/privacy" className="text-gold-400 hover:underline">
              privacy policy
            </Link>{" "}
            describes. An answer is published on the site only when the editor
            chooses it, and a reader&apos;s dialogue only with its owner&apos;s
            consent.
          </p>

          <H2 id="forums">Forums and what you post</H2>
          <p>
            What you post in a company forum is public and yours. You give us
            the right to show it on the site. Do not post anything false or
            misleading about a company, another person&apos;s private
            information, or promotion of a security you are paid to promote
            without saying so.
          </p>
          <Open>
            Owner: whether posts are moderated before or after they appear, and
            who removes them.
          </Open>

          <H2 id="reusing-data">Reusing the data</H2>
          <p>
            The JMI index levels and the summary figures the site computes are
            licensed under{" "}
            <a
              href="https://creativecommons.org/licenses/by/4.0/"
              className="text-gold-400 hover:underline"
              rel="license noopener noreferrer"
              target="_blank"
            >
              Creative Commons Attribution 4.0 (CC BY 4.0)
            </a>
            : republish them with a link to the page they came from. The licence
            does not cover the closing prices behind the indexes, which come
            from data feeds, nor the companies&apos; own documents. Everything
            else on the site (text, guides, design, the database as a whole) is
            ours, and may be quoted in part with a link.
          </p>
          <Open>
            Owner: whether automated collection of the site (scraping, bulk
            downloads outside the CSV exports) is permitted.
          </Open>

          <H2 id="liability">Liability</H2>
          <p>
            The site is provided as it is. We do not warrant that it is
            complete, current or free of errors, and we are not liable for
            losses from relying on it or from it being unavailable.
          </p>
          <Open>
            For legal review: the liability limit and the governing law (Ontario
            is assumed).
          </Open>

          <H2 id="changes">Changes</H2>
          <p>
            When these terms change, the date at the top of this page changes
            with them.
          </p>
        </article>
      </main>
    </div>
  );
}
