import type { Metadata } from "next";
import Link from "next/link";
import SiteHeader from "@/components/SiteHeader";

const CANONICAL = "https://juniorminingintelligence.com/privacy";
const EFFECTIVE = "December 11, 2026";

export const metadata: Metadata = {
  title: "Privacy Policy",
  description:
    "What Junior Mining Intelligence collects, why, who it is shared with, how long it is kept, and how to reach us about your data.",
  alternates: { canonical: CANONICAL },
  openGraph: {
    title: "Privacy Policy | Junior Mining Intelligence",
    description:
      "What we collect, why, who it is shared with, and how to reach us about your data.",
    type: "website",
    url: CANONICAL,
  },
  robots: { index: true, follow: true },
};

/*
 * Written to describe what the platform actually does, not a template.
 * When a data flow changes (a new third party, a new field on sign-up, a new
 * tracking tag), change this page in the same commit.
 */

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

export default function PrivacyPolicyPage() {
  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader />
      <main className="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8 py-12">
        <nav className="text-sm mb-6">
          <Link href="/" className="text-slate-400 hover:text-gold-400">
            Home
          </Link>
          <span className="text-slate-600 mx-2">/</span>
          <span className="text-slate-300">Privacy Policy</span>
        </nav>

        <h1 className="font-display text-3xl sm:text-4xl font-semibold text-gold-400 mb-3 tracking-tight italic">
          Privacy Policy
        </h1>
        <p className="text-slate-400 mb-10">Effective {EFFECTIVE}</p>

        <article className="prose prose-invert prose-slate max-w-none text-slate-300 leading-relaxed">
          <p>
            Junior Mining Intelligence (&quot;we&quot;, &quot;the site&quot;) is
            a research platform for junior mining investors, operated from
            Canada at juniorminingintelligence.com. This policy explains what
            information we collect, why, who we share it with, how long we keep
            it, and the choices you have. It is written to describe what the
            site actually does. If a practice is not listed here, we do not do
            it.
          </p>

          <H2 id="what-we-collect">What we collect</H2>
          <p>
            <strong className="text-slate-100">If you only browse.</strong> Our
            servers record standard request logs: the page requested, your IP
            address, browser type, referring page and time. These are used for
            security, to block abusive traffic, and to fix errors. They are kept
            for a limited period and then rotated out.
          </p>
          <p>
            <strong className="text-slate-100">
              If you create an account.
            </strong>{" "}
            Your email address, a password (stored only as a hash, never in
            plain text), your chosen name, the type of user you say you are
            (investor, prospector, company representative), and optionally a
            phone number. We also keep your watchlist, your email preferences,
            and when you last viewed your briefing.
          </p>
          <p>
            <strong className="text-slate-100">
              If you use the AI research tools.
            </strong>{" "}
            The questions you type into Ask Socrates are sent to an AI provider
            to generate an answer (see Who we share with). We keep a record of
            your usage volume to apply plan limits. Signed-in conversations are
            saved to your account as dialogues so you can reopen them; you can
            delete any dialogue at any time. The text of a question (never the
            answer, never your identity) may appear in the Agora, the list of
            recent questions on the Ask Socrates page, unless you keep that
            dialogue out of it from its menu. Our editor may also publish a
            dialogue as a public answer page, but only one you have offered:
            each dialogue&apos;s menu has a switch, off unless you turn it on,
            that allows it. A published page shows the questions and
            Socrates&apos;s answers as they stood when it was published, never
            who asked. Switching the permission off, or deleting the dialogue,
            takes the page down. Our editor may read the questions asked of
            Socrates and his answers, to see what readers look for, to add
            companies that are asked about and not yet covered, and to fix
            answers that fell short. Reading a dialogue is not publishing it:
            that still needs the permission described here.
          </p>
          <p>
            <strong className="text-slate-100">
              If you use &quot;Message the Editor&quot;.
            </strong>{" "}
            Questions sent through the Message the Editor widget go to a person,
            our editor, not to an AI. They are tied to your account and kept as
            a conversation thread so the editor can reply and you can read the
            exchange later. They are not shared with any third party.
          </p>
          <p>
            <strong className="text-slate-100">
              If you buy something or subscribe.
            </strong>{" "}
            Payments are handled by Stripe. We never see or store your full card
            number. We receive from Stripe a customer reference, the last four
            digits of the card, the amount, and the status of the payment or
            subscription. For physical store orders we collect a shipping
            address.
          </p>
          <p>
            <strong className="text-slate-100">
              If you use the Placement Portal (formerly the Financial Hub).
            </strong>{" "}
            Completing an accredited-investor questionnaire means telling us
            which qualification criteria you meet. Signing a subscription
            agreement or requesting DRS documents involves the identity and
            financial details those documents require. This information is
            collected only when you choose to use those features, is visible
            only to you and to our administrators, and is never sold or used for
            advertising.
          </p>
          <p>
            <strong className="text-slate-100">
              If you list a property or a company.
            </strong>{" "}
            Prospector profiles, property listings and company submissions are
            published on the site by design. Information you enter there,
            including your display name, company name and any contact details
            you include in a listing, is public. Inquiries sent through a
            listing are delivered to the listing owner.
          </p>
          <p>
            <strong className="text-slate-100">
              If you claim a firm&apos;s directory profile.
            </strong>{" "}
            To check that you work at a firm, we ask for your work email address
            and job title, and send a confirmation link to that address. Our
            editor sees the request alongside the account you were signed in to.
            Once the claim is approved, what you add to the profile (its
            description, offices and contact details) is public. The request is
            kept as the record of who manages the profile.
          </p>

          <H2 id="directory">The service and dealer directory</H2>
          <p>
            The directory&apos;s profiles describe firms, not individuals. They
            are built from public sources: the sentences in mining
            companies&apos; own news releases that name a firm in a role (assay
            lab, driller, report author, lead agent and so on), the firm&apos;s
            own website and its published news. A release quoted on a profile
            may name people as it was published, for example a qualified person.
            A firm can claim its profile, correct it, or ask for it to be
            removed from the profile page or by email; a removed profile
            disappears from every page of the site and from Ask Socrates.
          </p>

          <H2 id="cookies">Cookies and local storage</H2>
          <p>
            When you sign in, we store your session tokens in your
            browser&apos;s local storage so you stay signed in. Signing out
            removes them.
          </p>
          <p>
            We use Google Analytics 4 to understand which pages are read and how
            visitors arrive. It sets its own cookies and collects your IP
            address, device information and pages viewed. When a Google Ads
            campaign is running, the same tag also records conversions (sign-ups
            and purchases) and may be used for remarketing on Google&apos;s
            network. You can block these cookies in your browser or with an
            extension such as Google&apos;s opt-out add-on without affecting the
            site.
          </p>
          <p>
            When we test two versions of a page, a cookie named
            jmi_ab_&lt;test&gt; records which version your browser is shown (the
            value is &quot;a&quot; or &quot;b&quot;), so it sees the same one on
            every visit. It holds nothing about you and expires after 90 days.
            If you open an account, the version is kept on the account so we can
            count sign-ups for each.
          </p>
          <p>We do not use any other tracking or advertising cookies.</p>

          <H2 id="why">Why we use it</H2>
          <ul className="list-disc pl-6 space-y-2">
            <li>
              To provide the service: accounts, watchlists, briefings, reports,
              purchases.
            </li>
            <li>
              To send email: a welcome message, receipts, the weekly industry
              report, the Saturday briefing and the evening alerts on the
              companies you watch (all three on for a new account; switch any of
              them off in your notification settings or with the link in the
              email), a reminder that your daily Ask Socrates questions are back
              if you asked for one when you reached the limit (we keep the
              question you could not ask until that email is sent), and notices
              about your account. We also send one note, two days after you sign
              up, to an account that has not yet asked Socrates anything. Every
              bulk email carries an unsubscribe link.
            </li>
            <li>
              To keep the site secure and working: rate limiting, abuse
              prevention (including refusing traffic from some countries by IP
              address, using IP geolocation data by{" "}
              <a
                href="https://db-ip.com"
                className="text-gold-400 hover:underline"
                rel="noopener"
              >
                DB-IP.com
              </a>
              ), error diagnosis.
            </li>
            <li>
              To understand how the site is used, in aggregate, so we can
              improve it.
            </li>
            <li>
              To meet legal obligations, such as tax records for purchases and
              securities-law requirements for the Placement Portal.
            </li>
          </ul>
          <p className="mt-4">
            We do not sell personal information, and we do not use it to build
            profiles for third parties.
          </p>

          <H2 id="sharing">Who we share with</H2>
          <p>
            We share personal information only with providers who process it on
            our behalf, each for one purpose:
          </p>
          <ul className="list-disc pl-6 space-y-2">
            <li>
              <strong className="text-slate-100">Stripe</strong>, for payments
              and subscriptions.
            </li>
            <li>
              <strong className="text-slate-100">SendGrid</strong> (Twilio), to
              deliver email.
            </li>
            <li>
              <strong className="text-slate-100">Anthropic</strong>, to answer
              questions typed into the AI research tools, and to group questions
              by subject so we can see what readers look for. Your question and
              the company data needed to answer it are sent; your account
              details are not.
            </li>
            <li>
              <strong className="text-slate-100">Google</strong>, for Analytics
              and, when running, Ads conversion tracking.
            </li>
            <li>
              <strong className="text-slate-100">DigitalOcean</strong>, which
              hosts our servers and database.
            </li>
          </ul>
          <p className="mt-4">
            Some of these providers operate in the United States, so your
            information may be processed there. We may also disclose information
            where the law requires it or to protect the site and its users from
            fraud or abuse.
          </p>

          <H2 id="retention">How long we keep it</H2>
          <ul className="list-disc pl-6 space-y-2">
            <li>
              Account information: for as long as your account exists, then
              deleted on request.
            </li>
            <li>
              Purchase and subscription records: seven years, as tax law
              requires.
            </li>
            <li>
              Placement Portal records: as long as securities regulations
              require us to keep them.
            </li>
            <li>
              Server logs: rotated on a short schedule, typically within weeks.
            </li>
            <li>
              AI chat questions: kept as usage records for plan limits; the
              content is not used to train models.
            </li>
            <li>
              Directory claim requests: kept as the record of who manages a
              firm&apos;s profile, and deleted on request.
            </li>
          </ul>

          <H2 id="your-choices">Your choices and rights</H2>
          <p>
            You can update your email preferences from your dashboard, and
            unsubscribe from any bulk email using the link in it. You can ask us
            to show you the personal information we hold about you, correct it,
            or delete your account and its data, subject to the retention rules
            above. Canadian residents have these rights under PIPEDA; residents
            of other jurisdictions have equivalent rights under their local law.
            To make a request, email us at the address below. We answer within
            thirty days.
          </p>

          <H2 id="security">Security</H2>
          <p>
            Connections to the site are encrypted. Passwords are hashed. Access
            to production systems is limited to the operator, and credentials
            for third-party services are rotated on a schedule. No system is
            perfectly secure; if we learn of a breach affecting your information
            we will tell you.
          </p>

          <H2 id="children">Children</H2>
          <p>
            The site is for adults making investment decisions and is not
            directed at anyone under 18. We do not knowingly collect information
            from children.
          </p>

          <H2 id="changes">Changes to this policy</H2>
          <p>
            When we change how the site handles data, we update this page and
            the effective date at the top. Material changes to what we collect
            or share will also be announced to account holders by email.
          </p>

          <H2 id="contact">Contact</H2>
          <p>
            Junior Mining Intelligence
            <br />
            <a
              href="mailto:info@juniorminingintelligence.com"
              className="text-gold-400 hover:underline"
            >
              info@juniorminingintelligence.com
            </a>
          </p>
        </article>
      </main>
    </div>
  );
}
