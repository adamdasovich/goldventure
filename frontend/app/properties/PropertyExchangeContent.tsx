import Link from "next/link";
import type { PropertyChoices } from "@/types/property";

/**
 * Server-rendered explanation of the Prospector's Property Exchange.
 *
 * Shown to everyone, signed in or not. The listing grid above is the
 * interactive part; this is the part a search engine, or a prospector
 * deciding whether to list, can read without an account. Everything here
 * describes how the exchange actually works: free listings, direct
 * inquiries, the fields a listing carries, and the categories the filters
 * use, which come from the same API the filters do.
 */
export default function PropertyExchangeContent({
  choices,
  listingCount,
}: {
  choices: PropertyChoices | null;
  listingCount: number;
}) {
  const labels = (rows?: Array<{ label: string }>) =>
    (rows || []).map((r) => r.label).filter(Boolean);
  const propertyTypes = labels(choices?.property_types);
  const minerals = labels(choices?.mineral_types);
  const stages = labels(choices?.exploration_stages);
  const listingTypes = labels(choices?.listing_types);
  const countries = labels(choices?.countries);

  return (
    <section className="bg-slate-900 border-t border-slate-800">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 py-14 flex flex-col gap-12 text-slate-300 leading-relaxed">
        <div>
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            What the Prospector&apos;s Property Exchange is
          </h2>
          <p className="mb-4">
            The exchange is a listing board where prospectors and small property
            holders offer mineral claims, leases and exploration properties
            directly to the people who fund and develop them: junior mining
            companies, private investors and other prospectors. There is no
            broker in the middle. A listing shows the property, the terms the
            owner is open to, and the technical work done so far; an interested
            party sends an inquiry and the two sides deal with each other
            directly.
          </p>
          <p>
            Listing is free for prospectors, with no limit on the number of
            properties. Browsing is open to everyone. Sending an inquiry or
            posting a listing needs a free account, which is how inquiries reach
            a real person rather than a spam filter.
            {listingCount > 0
              ? ` There ${listingCount === 1 ? "is" : "are"} ${listingCount} active listing${listingCount === 1 ? "" : "s"} right now.`
              : ""}
          </p>
        </div>

        <div>
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            What can be listed
          </h2>
          <p className="mb-4">
            A listing describes the ground and the deal. The board accepts
            {propertyTypes.length > 0
              ? ` ${propertyTypes.slice(0, -1).join(", ")}${propertyTypes.length > 1 ? " and " : ""}${propertyTypes.slice(-1)}`
              : " mineral claims, mining leases, fee-simple ground, option agreements and exploration permits"}
            , offered
            {listingTypes.length > 0
              ? ` as ${listingTypes.map((l) => l.toLowerCase()).join(", ")}`
              : " for sale, for option, or for joint venture"}
            . Each listing carries the location down to the province or state,
            the size in hectares, the primary mineral, the exploration stage,
            access, whether a technical report exists, the asking price or an
            &quot;open to offers&quot; flag, and any maps, assay results and
            photographs the owner uploads.
          </p>
          {minerals.length > 0 && (
            <p className="mb-4">
              <span className="text-slate-100 font-medium">Minerals:</span>{" "}
              {minerals.join(", ")}.
            </p>
          )}
          {stages.length > 0 && (
            <p className="mb-4">
              <span className="text-slate-100 font-medium">
                Exploration stages:
              </span>{" "}
              {stages.join(", ")}.
            </p>
          )}
          {countries.length > 0 && (
            <p>
              <span className="text-slate-100 font-medium">Countries:</span>{" "}
              {countries.join(", ")}.
            </p>
          )}
        </div>

        <div>
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            How a listing works
          </h2>
          <ol className="list-decimal pl-6 space-y-3">
            <li>
              <span className="text-slate-100 font-medium">
                Create a prospector profile.
              </span>{" "}
              Your name or company, experience, regions you work and any
              certifications. Buyers see it alongside every listing you post.
            </li>
            <li>
              <span className="text-slate-100 font-medium">
                Post the property.
              </span>{" "}
              Location, size, minerals, stage, the work done, the documents you
              hold, and the terms you are open to. Listings are reviewed before
              they go live so the board stays free of duplicates and spam.
            </li>
            <li>
              <span className="text-slate-100 font-medium">
                Field inquiries.
              </span>{" "}
              Interested parties write to you through the listing. Messages land
              in your inbox on the site and by email; you decide who to answer
              and on what terms.
            </li>
            <li>
              <span className="text-slate-100 font-medium">
                Close the deal yourselves.
              </span>{" "}
              The exchange introduces the parties. Purchase, option or
              joint-venture agreements are between you and the buyer, with your
              own lawyers.
            </li>
          </ol>
        </div>

        <div>
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            Before you buy or option a property
          </h2>
          <p className="mb-4">
            A claim is only worth what the ground under it holds and what it
            costs to find out. Check the claim status and expiry with the
            provincial or state registry, confirm who holds surface and mineral
            rights, read any historical assessment reports, and treat sampling
            results as a reason to drill rather than a resource. The guides
            below cover what drill results and resource categories do and do not
            tell you.
          </p>
          <div className="flex flex-wrap gap-3">
            <Link
              href="/guides/how-to-interpret-mining-drill-results"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              How to read drill results →
            </Link>
            <Link
              href="/guides/inferred-vs-indicated-vs-measured-resources"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Inferred vs indicated vs measured →
            </Link>
            <Link
              href="/glossary/category/geology"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Geology terms →
            </Link>
            <Link
              href="/companies"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Junior mining companies →
            </Link>
          </div>
        </div>
      </div>
    </section>
  );
}
