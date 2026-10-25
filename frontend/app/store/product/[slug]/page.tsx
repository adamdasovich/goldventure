import { Metadata } from "next";
import { notFound } from "next/navigation";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { StoreProductDetail, StoreProductList } from "@/types/api";

import ProductPageClient from "./ProductPageClient";
import { jsonLd } from "@/lib/jsonLd";

const API_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/** The detail row plus the optional fields the JSON-LD below reads off it. */
type ProductRecord = StoreProductDetail & {
  price?: string | number | null;
  currency?: string | null;
  stock_quantity?: number | null;
  inventory?: number | null;
};

// null only on an API 404; a dropped connection throws (lib/apiFetch.ts).
async function getProduct(slug: string) {
  return fetchJsonOr404<ProductRecord>(`${API_URL}/store/products/${slug}/`, {
    next: { revalidate: 1800 },
  });
}

type Props = {
  params: Promise<{ slug: string }>;
};

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const product = await getProduct(slug);

  if (!product) {
    return {
      title: "Product Not Found",
    };
  }

  const title = `${product.name} — Mining Specimens & Field Gear`;
  // The product page renders client-side (ProductPageClient), so a crawler
  // sees a 37-word shell, and the store is hidden from navigation until it
  // launches. Keep these out of the index until both change.
  const robots = { index: false, follow: true };
  const description =
    product.short_description ||
    product.description?.slice(0, 155) ||
    `${product.name} - premium mining specimen available at Junior Mining Intelligence Store.`;

  const images = product.primary_image?.image_url
    ? [product.primary_image.image_url]
    : product.images?.[0]?.image_url
      ? [product.images[0].image_url]
      : ["/og-image.png"];

  return {
    title,
    description,
    openGraph: {
      title,
      description,
      type: "website",
      images,
      url: `https://juniorminingintelligence.com/store/product/${slug}`,
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images,
    },
    robots,
    alternates: {
      canonical: `https://juniorminingintelligence.com/store/product/${slug}`,
    },
  };
}

export default async function ProductPage({ params }: Props) {
  const { slug } = await params;
  const product = await getProduct(slug);

  if (!product) {
    notFound();
  }

  // Related products from the same category, so the whole page is server
  // rendered. A failure here is not worth failing the page over.
  let related: StoreProductList[] = [];
  if (product.category?.slug) {
    try {
      const res = await fetch(
        `${API_URL}/store/products/?category=${encodeURIComponent(product.category.slug)}`,
        { next: { revalidate: 1800 } },
      );
      if (res.ok) {
        const data = await res.json();
        related = (data.results || [])
          .filter((p: StoreProductList) => p.id !== product.id)
          .slice(0, 4);
      }
    } catch {
      related = [];
    }
  }

  const canonicalUrl = `https://juniorminingintelligence.com/store/product/${slug}`;
  const image =
    product.primary_image?.image_url || product.images?.[0]?.image_url;
  const inStock = (product.stock_quantity ?? product.inventory ?? 1) > 0;

  const productJsonLd = {
    "@context": "https://schema.org",
    "@type": "Product",
    name: product.name,
    description:
      product.short_description ||
      product.description?.slice(0, 300) ||
      product.name,
    ...(image && { image: [image] }),
    sku: product.sku || product.slug,
    ...(product.category?.name && { category: product.category.name }),
    brand: {
      "@type": "Brand",
      name: "Junior Mining Intelligence Store",
    },
    ...(product.price && {
      offers: {
        "@type": "Offer",
        price: product.price,
        priceCurrency: product.currency || "USD",
        availability: inStock
          ? "https://schema.org/InStock"
          : "https://schema.org/OutOfStock",
        url: canonicalUrl,
        seller: {
          "@type": "Organization",
          name: "Junior Mining Intelligence",
        },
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
        name: "Store",
        item: "https://juniorminingintelligence.com/store",
      },
      {
        "@type": "ListItem",
        position: 3,
        name: product.name,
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
      <ProductPageClient initialProduct={product} initialRelated={related} />
    </>
  );
}
