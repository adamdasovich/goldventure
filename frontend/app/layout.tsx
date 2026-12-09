import type { Metadata, Viewport } from "next";
import { FLOORS } from "@/lib/countFloors";
import { Archivo, Inter, Geist_Mono } from "next/font/google";
import "./globals.css";
import ClientLayout from "./ClientLayout";
import GoogleAnalytics from "@/components/GoogleAnalytics";
import { jsonLd } from "@/lib/jsonLd";
import { SOCRATES_DESCRIPTION } from "@/lib/socrates";

/* Display face. Archivo is a grotesque with a width axis — set wide it reads
   like equipment signage, which suits a mining platform and is distinct from
   the Inter-everywhere default. */
const archivo = Archivo({
  subsets: ["latin"],
  variable: "--font-archivo",
  axes: ["wdth"],
  style: ["normal", "italic"],
});

/* Body and UI. High x-height, real tabular figures, excellent at 14-16px. */
const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

// One string for the search snippet and the Open Graph and Twitter cards;
// three hand-copied versions had drifted apart by 2026-10-05. Since
// 2026-11-27 it names the research assistant (item 15 of the engagement
// plan): nothing in a search result said one existed.
// The homepage's title and every page without one of its own (SEO plan,
// 2026-12-09). It was "Junior Mining Stocks & News: Gold, Silver &
// Critical Minerals", and the homepage then outranked /companies for
// "junior mining stocks" (11.1 against 35.9) and /news for "junior mining
// news": it keeps "junior mining" and the brand and leaves "stocks" and
// "news" to those pages. Judge the three together 28 days after it ships.
const SITE_TITLE =
  "Junior Mining Intelligence: Research on TSX-V, TSX & CSE Miners";

const SITE_DESCRIPTION =
  `${FLOORS.companies} junior mining stocks in one database, and a research assistant that answers from it with sources: insider trades, financings, NI 43-101 reports and news.`;

export const metadata: Metadata = {
  metadataBase: new URL("https://juniorminingintelligence.com"),
  title: {
    default: SITE_TITLE,
    template: "%s | Junior Mining Intelligence",
  },
  description: SITE_DESCRIPTION,
  authors: [{ name: "Junior Mining Intelligence" }],
  creator: "Junior Mining Intelligence",
  publisher: "Junior Mining Intelligence",
  formatDetection: {
    email: false,
    address: false,
    telephone: false,
  },
  openGraph: {
    type: "website",
    locale: "en_US",
    url: "https://juniorminingintelligence.com",
    siteName: "Junior Mining Intelligence",
    title: SITE_TITLE,
    description: SITE_DESCRIPTION,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Intelligence Platform",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: SITE_TITLE,
    description: SITE_DESCRIPTION,
    images: ["/og-image.png"],
    site: "@JuniorMini82636",
    creator: "@JuniorMini82636",
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      "max-video-preview": -1,
      "max-image-preview": "large",
      "max-snippet": -1,
    },
  },
  verification: {
    google: "Dl6Cet84N81hYfuQbcFr-CNUqfyv71gDQje7aOPqkqQ",
  },
  alternates: {
    canonical: "https://juniorminingintelligence.com",
    languages: {
      "x-default": "https://juniorminingintelligence.com",
      en: "https://juniorminingintelligence.com",
    },
  },
};

// `viewportFit: "cover"` makes env(safe-area-inset-*) resolve to real values.
// The manifest declares display: "standalone", so on a notched device there is
// no browser chrome under the floating buttons — without this they sit in the
// home-indicator strip.
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#D4AF37",
};

// JSON-LD structured data for rich snippets
const organizationJsonLd = {
  "@context": "https://schema.org",
  "@type": "Organization",
  "@id": "https://juniorminingintelligence.com/#organization",
  name: "Junior Mining Intelligence",
  alternateName: "JMI Platform",
  legalName: "Junior Mining Intelligence",
  url: "https://juniorminingintelligence.com",
  sameAs: [
    "https://twitter.com/JuniorMini82636",
    "https://www.facebook.com/profile.php?id=61586276247045",
    "https://share.google/g3J4e9SJfYf7jR0yp",
  ],
  logo: {
    "@type": "ImageObject",
    "@id": "https://juniorminingintelligence.com/#logo",
    url: "https://juniorminingintelligence.com/logo.png",
    contentUrl: "https://juniorminingintelligence.com/logo.png",
    width: "512",
    height: "512",
    caption: "Junior Mining Intelligence Logo",
  },
  image: {
    "@type": "ImageObject",
    url: "https://juniorminingintelligence.com/og-image.png",
    width: "1200",
    height: "630",
  },
  description:
    "AI-powered platform for junior mining company analysis covering gold, silver, lithium, copper, rare earths, and critical minerals. Investment research and market intelligence for precious metals and battery metals.",
  about: [
    {
      "@type": "Thing",
      "@id": "https://www.wikidata.org/wiki/Q44626",
      name: "Junior Mining",
    },
    {
      "@type": "Thing",
      "@id": "https://www.wikidata.org/wiki/Q897308",
      name: "Gold Mining",
    },
    {
      "@type": "Thing",
      "@id": "https://www.wikidata.org/wiki/Q568",
      name: "Lithium",
    },
    {
      "@type": "Thing",
      "@id": "https://www.wikidata.org/wiki/Q753",
      name: "Copper",
    },
    {
      "@type": "Thing",
      name: "TSXV Mining Stocks",
    },
    {
      "@type": "Thing",
      name: "Critical Minerals Exploration",
    },
    {
      "@type": "Thing",
      name: "Rare Earth Elements",
    },
  ],
  mentions: {
    "@type": "DefinedTerm",
    name: "NI 43-101",
    inDefinedTermSet: "Mining Industry Standards",
    description:
      "Canadian National Instrument 43-101 standards for mineral resource reporting",
  },
  contactPoint: [
    {
      "@type": "ContactPoint",
      contactType: "customer service",
      availableLanguage: ["English"],
      email: "info@juniorminingintelligence.com",
      contactOption: "TollFree",
      areaServed: ["CA", "US"],
    },
    {
      "@type": "ContactPoint",
      contactType: "technical support",
      availableLanguage: ["English"],
      email: "support@juniorminingintelligence.com",
      contactOption: "TollFree",
      areaServed: ["CA", "US"],
    },
  ],
  address: {
    "@type": "PostalAddress",
    addressCountry: "CA",
    addressRegion: "Canada",
  },
  foundingDate: "2024",
  slogan: "AI-Powered Mining Intelligence Platform",
  knowsAbout: [
    "Junior Mining Companies",
    "Gold & Silver Exploration",
    "Critical Minerals",
    "Lithium & Battery Metals",
    "Rare Earth Elements",
    "NI 43-101 Technical Reports",
    "TSXV Stock Analysis",
    "Mining Investment Research",
    "Precious Metals Markets",
    "Mineral Resource Estimates",
    "Mining Financings",
    "Battery Metals Exploration",
    "Precious Metals Analysis",
  ],
  areaServed: [
    {
      "@type": "Country",
      name: "Canada",
      "@id": "https://www.wikidata.org/wiki/Q16",
    },
    {
      "@type": "Country",
      name: "United States",
      "@id": "https://www.wikidata.org/wiki/Q30",
    },
    {
      "@type": "Country",
      name: "Australia",
      "@id": "https://www.wikidata.org/wiki/Q408",
    },
  ],
  hasOfferCatalog: {
    "@type": "OfferCatalog",
    name: "Mining Intelligence Services",
    itemListElement: [
      {
        "@type": "Offer",
        price: "0",
        priceCurrency: "CAD",
        itemOffered: {
          "@type": "Service",
          name: "Ask Socrates",
          url: "https://juniorminingintelligence.com/ask-socrates",
          description: SOCRATES_DESCRIPTION,
        },
      },
      {
        "@type": "Offer",
        itemOffered: {
          "@type": "Service",
          name: "Junior Mining Company Analysis",
          description:
            `Comprehensive analysis of ${FLOORS.companies} junior mining companies including gold, silver, lithium, copper, and critical minerals exploration`,
        },
      },
      {
        "@type": "Offer",
        itemOffered: {
          "@type": "Service",
          name: "NI 43-101 Report Database",
          description:
            "Access to technical reports and mineral resource estimates",
        },
      },
      {
        "@type": "Offer",
        itemOffered: {
          "@type": "Service",
          name: "Mining Market Intelligence",
          description:
            "Lightning-fast precious metals pricing, financing data, and exploration updates",
        },
      },
    ],
  },
};

const websiteJsonLd = {
  "@context": "https://schema.org",
  "@type": "WebSite",
  name: "Junior Mining Intelligence",
  url: "https://juniorminingintelligence.com",
  description:
    "Discover and analyze junior mining companies exploring gold, silver, lithium, copper, and critical minerals with AI-powered insights.",
  potentialAction: {
    "@type": "SearchAction",
    target: {
      "@type": "EntryPoint",
      urlTemplate:
        "https://juniorminingintelligence.com/companies?search={search_term_string}",
    },
    "query-input": "required name=search_term_string",
  },
};

const financeServiceJsonLd = {
  "@context": "https://schema.org",
  "@type": "FinancialService",
  name: "Junior Mining Intelligence",
  url: "https://juniorminingintelligence.com",
  description:
    "Mining investment research platform providing company analysis for gold, silver, lithium, copper, rare earths, and critical minerals. Includes precious metals pricing and investment qualification services.",
  address: {
    "@type": "PostalAddress",
    addressCountry: "CA",
  },
  areaServed: [
    {
      "@type": "Country",
      name: "Canada",
    },
    {
      "@type": "Country",
      name: "United States",
    },
  ],
  serviceType: ["Investment Research", "Market Analysis", "Investor Education"],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const gaId = process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID;

  return (
    <html lang="en">
      <head>
        <link rel="icon" href="/favicon.ico" sizes="32x32" />
        <link rel="icon" href="/favicon.svg" type="image/svg+xml" />
        <link rel="apple-touch-icon" href="/apple-touch-icon.png" />
        <link
          rel="icon"
          type="image/png"
          sizes="16x16"
          href="/favicon-16x16.png"
        />
        <link
          rel="icon"
          type="image/png"
          sizes="32x32"
          href="/favicon-32x32.png"
        />
        <link rel="manifest" href="/manifest.json" />
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{
            __html: jsonLd(organizationJsonLd),
          }}
        />
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: jsonLd(websiteJsonLd) }}
        />
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{
            __html: jsonLd(financeServiceJsonLd),
          }}
        />
        {gaId && <GoogleAnalytics measurementId={gaId} />}
      </head>
      <body
        className={`${archivo.variable} ${inter.variable} ${geistMono.variable} antialiased`}
      >
        <ClientLayout>{children}</ClientLayout>
      </body>
    </html>
  );
}
