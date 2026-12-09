import { Metadata } from "next";
import { FLOORS } from "@/lib/countFloors";
import Link from "next/link";
import {
  GLOSSARY_CATEGORIES,
  fetchGlossaryTerms,
  termAnchor,
} from "@/lib/glossaryCategories";
import { hasTermPage } from "@/lib/glossaryTermExtras";
import { jsonLd } from "@/lib/jsonLd";

export const revalidate = 3600;

export const metadata: Metadata = {
  title: {
    absolute: "Junior Mining Glossary: Mining & Exploration Terms Explained",
  },
  description:
    `Glossary of ${FLOORS.glossary_terms} mining terms: gold, silver, lithium, rare earths, battery and critical minerals, NI 43-101, TSXV definitions, resource classes and investing.`,
  openGraph: {
    title:
      "Junior Mining Glossary - Gold, Silver, Lithium, REE & Critical Minerals",
    description:
      `${FLOORS.glossary_terms} mining terms covering gold, silver, lithium, rare earths, battery metals, critical minerals, NI 43-101 standards, and investment concepts.`,
    type: "website",
    url: "https://juniorminingintelligence.com/glossary",
  },
  alternates: {
    canonical: "https://juniorminingintelligence.com/glossary",
  },
};

const breadcrumbJsonLd = {
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  itemListElement: [
    {
      "@type": "ListItem",
      position: 1,
      name: "Home",
      item: "https://juniorminingintelligence.com",
    },
    {
      "@type": "ListItem",
      position: 2,
      name: "Glossary",
      item: "https://juniorminingintelligence.com/glossary",
    },
  ],
};

type IndexGroup = {
  slug: string;
  label: string;
  terms: { anchor: string; term: string }[];
};

/**
 * Every glossary term that has its own page, grouped by category.
 *
 * The hub itself is a client component: it renders its definitions inline and
 * linked to nothing but the six category pages, so the ~90 term pages were
 * reachable from the sitemap and from each other, and from nowhere else.
 * A hub that does not link to its own pages is not a hub. This is rendered on
 * the server, below the interactive glossary.
 *
 * A fetch failure renders nothing rather than failing the page: the hub is
 * still useful without the index, and fetchGlossaryTerms already retries.
 */
async function loadTermIndex(): Promise<IndexGroup[]> {
  try {
    const groups = await Promise.all(
      GLOSSARY_CATEGORIES.map(async (category) => {
        const terms = await fetchGlossaryTerms(category.apiCategory);
        return {
          slug: category.slug,
          label: category.label,
          terms: terms
            .map((t) => ({ anchor: termAnchor(t.term), term: t.term }))
            .filter((t) => hasTermPage(t.anchor)),
        };
      }),
    );
    return groups.filter((g) => g.terms.length > 0);
  } catch (error) {
    console.error("Glossary term index unavailable:", error);
    return [];
  }
}

export default async function GlossaryLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const index = await loadTermIndex();
  const total = index.reduce((n, g) => n + g.terms.length, 0);

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      {children}
      {total > 0 && (
        <section
          id="term-pages"
          className="bg-slate-900 border-t border-slate-800"
          aria-labelledby="term-pages-heading"
        >
          <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-14">
            <h2
              id="term-pages-heading"
              className="text-2xl font-bold text-gold-400 mb-2"
            >
              Terms explained in depth
            </h2>
            <p className="text-slate-400 mb-8 max-w-3xl">
              {total} terms have their own page: the definition, why it matters
              to an investor, where it shows up in practice, and the mistake
              people make with it.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-x-10 gap-y-10">
              {index.map((group) => (
                <div key={group.slug}>
                  <h3 className="text-sm uppercase tracking-wider text-slate-500 mb-3">
                    <Link
                      href={`/glossary/category/${group.slug}`}
                      className="hover:text-gold-300"
                    >
                      {group.label}
                    </Link>
                  </h3>
                  <ul className="flex flex-col gap-1.5 text-sm">
                    {group.terms.map((t) => (
                      <li key={t.anchor}>
                        <Link
                          href={`/glossary/${t.anchor}`}
                          className="text-slate-300 hover:text-gold-300 hover:underline"
                        >
                          {t.term}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        </section>
      )}
    </>
  );
}
