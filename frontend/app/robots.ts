import { MetadataRoute } from "next";

export default function robots(): MetadataRoute.Robots {
  const baseUrl = "https://juniorminingintelligence.com";

  // /_next/ is intentionally NOT disallowed — Googlebot needs the JS
  // chunks to render the page. /api/ and /admin/ stay blocked.
  // /ask-socrates? (2026-11-29): every list row's "Ask Socrates" chip links
  // /ask-socrates?q=..., one address per row, and crawlers rendered them by
  // the thousand a day (3,178 on 2026-11-29, AwarioBot and MJ12bot most);
  // the page's canonical is /ask-socrates, which stays open.
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: ["/api/", "/admin/", "/ask-socrates?"],
    },
    sitemap: `${baseUrl}/sitemap.xml`,
    host: baseUrl,
  };
}
