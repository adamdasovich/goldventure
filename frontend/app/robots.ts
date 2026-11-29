import { MetadataRoute } from "next";

export default function robots(): MetadataRoute.Robots {
  const baseUrl = "https://juniorminingintelligence.com";

  // /_next/ is intentionally NOT disallowed — Googlebot needs the JS
  // chunks to render the page. /api/ and /admin/ stay blocked.
  // /ask-socrates? (2026-11-29): every list row's "Ask Socrates" chip links
  // /ask-socrates?q=..., one address per row, and crawlers rendered them by
  // the thousand a day (3,178 on 2026-11-29, AwarioBot and MJ12bot most);
  // the page's canonical is /ask-socrates, which stays open.
  // No `allow: "/"`: everything not disallowed is allowed anyway, and Next
  // writes Allow lines before Disallow lines, so a parser that takes the
  // first matching rule (Python's urllib.robotparser) read "Allow: /" and
  // ignored every Disallow (2026-11-29). The chip addresses are named by
  // their parameters, not as "/ask-socrates?": that parser drops a trailing
  // "?" from a rule, which then blocked /ask-socrates/q/<slug>, the
  // published answers. These are every parameter a page or email links.
  return {
    rules: {
      userAgent: "*",
      disallow: [
        "/api/",
        "/admin/",
        "/ask-socrates?q=",
        "/ask-socrates?company=",
        "/ask-socrates?hint=",
        "/ask-socrates?dialogue=",
        "/ask-socrates?utm_",
      ],
    },
    sitemap: `${baseUrl}/sitemap.xml`,
    host: baseUrl,
  };
}
