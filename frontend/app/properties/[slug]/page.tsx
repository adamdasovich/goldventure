import { Metadata } from "next";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { PropertyListing } from "@/types/property";

import PropertyDetailClient from "./PropertyDetailClient";
import { jsonLd } from "@/lib/jsonLd";

const API_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

// Listing slugs come from Django's slugify (lowercase letters, digits, "-"
// and "_"; SlugField max_length 255). Anything else is not a listing and
// never reaches the API.
const SLUG_RE = /^[a-z0-9][a-z0-9_-]{0,254}$/;

// null only on an API 404; a dropped connection throws (lib/apiFetch.ts) so
// a listing is never cached as "not found".
async function getProperty(slug: string) {
  if (!SLUG_RE.test(slug)) return null;
  return fetchJsonOr404<PropertyListing>(
    `${API_URL}/properties/listings/${encodeURIComponent(slug)}/`,
    {
      next: { revalidate: 1800 },
    },
  );
}

type Props = {
  params: Promise<{ slug: string }>;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const property = await getProperty(slug);

  if (!property) {
    return {
      title: "Property Not Found",
      description: "The requested property listing could not be found.",
      robots: { index: false, follow: false },
    };
  }

  const title = `${property.title} - ${property.province_state}, ${property.country_display}`;
  const description =
    property.summary ||
    property.description?.slice(0, 155) ||
    `${(property.listing_type || "").replace("_", " ")} property in ${property.province_state}, ${property.country_display}. ${property.total_hectares || "N/A"} hectares, ${property.primary_mineral_display || "mineral exploration"} project.`;

  // Prefer the listing's own hero image; fall back to a dynamic, branded
  // OG card that includes title, mineral, location, and acreage.
  const images = property.hero_image
    ? [`https://juniorminingintelligence.com${property.hero_image}`]
    : property.media?.[0]?.file_url
      ? [`https://juniorminingintelligence.com${property.media[0].file_url}`]
      : [`/og/property/${slug}`];

  return {
    title,
    description,
    openGraph: {
      title,
      description,
      type: "article",
      images,
      url: `https://juniorminingintelligence.com/properties/${slug}`,
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images,
    },
    alternates: {
      canonical: `https://juniorminingintelligence.com/properties/${slug}`,
    },
  };
}

export const revalidate = 1800; // ISR: refresh every 30 minutes

export default async function PropertyDetailPage({ params }: Props) {
  const { slug } = await params;
  const property = await getProperty(slug);

  if (!property) notFound();

  const canonicalUrl = `https://juniorminingintelligence.com/properties/${slug}`;
  const heroImageUrl = property.hero_image
    ? `https://juniorminingintelligence.com${property.hero_image}`
    : property.media?.[0]?.file_url
      ? `https://juniorminingintelligence.com${property.media[0].file_url}`
      : undefined;

  const productJsonLd = {
    "@context": "https://schema.org",
    "@type": "Product",
    name: property.title,
    description:
      property.summary || property.description?.slice(0, 300) || property.title,
    ...(heroImageUrl && { image: [heroImageUrl] }),
    category:
      property.primary_mineral_display || "Mineral Exploration Property",
    ...(property.asking_price && {
      offers: {
        "@type": "Offer",
        price: property.asking_price,
        // The field is price_currency (property.currency doesn't exist), and
        // the platform default is CAD — every listing was published to
        // search engines as a USD offer
        priceCurrency: property.price_currency || "CAD",
        availability:
          property.status === "active"
            ? "https://schema.org/InStock"
            : "https://schema.org/SoldOut",
        url: canonicalUrl,
      },
    }),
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
        name: "Prospector's Exchange",
        item: "https://juniorminingintelligence.com/properties",
      },
      {
        "@type": "ListItem",
        position: 3,
        name: property.title,
        item: canonicalUrl,
      },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(productJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      <PropertyDetailClient initialListing={property} />
    </>
  );
}
