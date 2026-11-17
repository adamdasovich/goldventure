import type { Metadata } from "next";

export const metadata: Metadata = {
  title: {
    absolute: "Placement Portal: Private Placements for Accredited Investors",
  },
  description:
    "Qualify as an accredited investor, sign subscription agreements for junior mining private placements, and track the placements you have joined.",
  keywords: [
    "mining investments",
    "private placements",
    "accredited investor",
    "mining financing",
    "junior mining investment",
    "gold mining stocks",
    "mining crowdfunding",
    "mining share offerings",
    "Canadian mining investment",
  ],
  openGraph: {
    title: "Placement Portal | Junior Mining Intelligence",
    description:
      "Accredited investors: qualify, sign subscription agreements and track junior mining private placements.",
    url: "https://juniorminingintelligence.com/financial-hub",
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Junior Mining Intelligence Placement Portal",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Placement Portal: Junior Mining Private Placements",
    description:
      "Accredited investors: qualify, sign subscription agreements and track your placements.",
    images: ["/og-image.png"],
  },
  alternates: {
    canonical: "https://juniorminingintelligence.com/financial-hub",
  },
};

export default function FinancialHubLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
