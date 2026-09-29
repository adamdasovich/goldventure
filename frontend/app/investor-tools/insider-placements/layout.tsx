import { Metadata } from "next";

// Every other tool has a layout like this one. Without it the page inherited
// the /investor-tools hub's title, description and canonical, so it told
// Google it was a duplicate of the hub.
const url =
  "https://juniorminingintelligence.com/investor-tools/insider-placements";
const description =
  "Which junior mining financings insiders put their own money into, and how much of each round they took, from the SEDI filings they make when they buy into a placement.";

export const metadata: Metadata = {
  title: "Insider Placement Tracker - Junior Mining Financings",
  description,
  keywords: [
    "insider participation private placement",
    "insiders buying financing",
    "junior mining private placements",
    "SEDI insider filings",
    "insider placement tracker",
  ],
  openGraph: {
    title:
      "Insider Placement Tracker - Junior Mining Financings | Junior Mining Intelligence",
    description,
    type: "website",
    url,
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Insider Placement Tracker",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Insider Placement Tracker - Junior Mining Financings",
    description,
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: url,
  },
};

export default function InsiderPlacementsLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
