import type { NextConfig } from "next";

// CSP is stricter in production - no unsafe-eval
const isDev = process.env.NODE_ENV === "development";
const scriptSrc = isDev
  ? "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://www.googletagmanager.com https://www.google-analytics.com"
  : "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com https://www.google-analytics.com";

const nextConfig: NextConfig = {
  // Build somewhere else, then swap it in. `next start` serves from whatever
  // this points at, and building straight into it replaces the chunks under
  // the running server: every request arriving during the 2-4 minute build
  // gets MODULE_NOT_FOUND for a chunk that no longer exists. That is most of
  // what fills the pm2 error log on a deploy day.
  //
  // deploy.sh sets NEXT_DIST_DIR=.next-build for the build and then moves the
  // finished directory into place, so the only exposure is the pm2 restart.
  // Unset — which is how `next start` and `next dev` run — this is ".next".
  distDir: process.env.NEXT_DIST_DIR || ".next",

  // Enable React strict mode for better development experience
  reactStrictMode: true,

  // `next dev` writes an untracked AGENTS.md at the project root whenever it
  // detects a coding agent, which a broad `git add` would then commit.
  agentRules: false,

  // Image optimization
  images: {
    formats: ["image/avif", "image/webp"],
    // Off since 2026-10-23: nothing renders an SVG through next/image (the
    // favicon is a plain <link>), and the optimizer's SVG path carried an
    // unauthenticated RCE in Next <= 16.4.0 (GHSA-2464-fhr4-w9xw). With this
    // off an SVG URL is refused by the optimizer rather than parsed.
    dangerouslyAllowSVG: false,
    contentSecurityPolicy: "default-src 'self'; script-src 'none'; sandbox;",
    remotePatterns: [
      {
        protocol: "https",
        hostname: "placehold.co",
      },
      {
        protocol: "https",
        hostname: "*.amazonaws.com",
      },
      {
        protocol: "https",
        hostname: "juniorminingintelligence.com",
      },
      {
        protocol: "https",
        hostname: "api.juniorminingintelligence.com",
      },
    ],
  },

  // Compression
  compress: true,

  // Hide X-Powered-By header
  poweredByHeader: false,

  // Generate ETags for better caching
  generateEtags: true,

  // Headers for security, SEO, and caching
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          {
            key: "X-DNS-Prefetch-Control",
            value: "on",
          },
          // X-Frame-Options, Referrer-Policy and X-Content-Type-Options are
          // nginx's (both hosts, `always`, one value each). Set here too,
          // they disagreed with nginx's and the response carried both (audit
          // 2026-10-24); nosniff was sent twice until 2026-10-31. The CSP's
          // frame-ancestors 'none' below is the framing rule that matters.
          {
            key: "Content-Security-Policy",
            value: [
              "default-src 'self'",
              scriptSrc,
              "style-src 'self' 'unsafe-inline'",
              "img-src 'self' data: https: blob:",
              "font-src 'self' data:",
              // stats.g.doubleclick.net and www.google.com are GA4's Google Signals /
              // Ads-link beacons; the console showed them blocked on every page
              // on 2026-10-17, which undercounts Ads conversions and audiences.
              "connect-src 'self' https://juniorminingintelligence.com https://api.juniorminingintelligence.com wss://juniorminingintelligence.com wss://api.juniorminingintelligence.com https://www.google-analytics.com https://analytics.google.com https://stats.g.doubleclick.net https://www.google.com",
              "frame-src https://www.youtube.com https://www.youtube-nocookie.com",
              "frame-ancestors 'none'",
              "base-uri 'self'",
              "form-action 'self'",
              "object-src 'none'",
            ].join("; "),
          },
          {
            key: "Permissions-Policy",
            value:
              "camera=(), microphone=(), geolocation=(), payment=(), usb=(), magnetometer=(), gyroscope=(), accelerometer=()",
          },
        ],
      },
      {
        // Cache static assets (images, fonts, etc.) for 1 year
        source: "/static/:path*",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=31536000, immutable",
          },
        ],
      },
      {
        // Cache images for 1 week with revalidation
        source: "/:path*\\.(png|jpg|jpeg|gif|webp|svg|ico|avif)",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=604800, stale-while-revalidate=86400",
          },
        ],
      },
      {
        // Cache fonts for 1 year
        source: "/:path*\\.(woff|woff2|ttf|otf|eot)",
        headers: [
          {
            key: "Cache-Control",
            value: "public, max-age=31536000, immutable",
          },
        ],
      },
      {
        // API responses MUST NOT be publicly cached — most carry per-user data
        // (auth headers, watchlist, inquiry inbox, etc.). Public caching here
        // can leak one user's data to another via shared intermediate caches.
        // Routes that want caching should set their own headers.
        source: "/api/:path*",
        headers: [
          {
            key: "Cache-Control",
            value: "private, no-store, max-age=0, must-revalidate",
          },
        ],
      },
    ];
  },

  // Three pages competed for private-placement searches: the 4,554-word guide
  // below, /guides/private-placements-and-warrants (1,591, actually about units
  // and warrants), and this one (1,087, a straight duplicate sitting in the
  // financial-hub section). Google had to pick among three of ours for the same
  // query and split authority instead — the best of them earned 4 organic
  // sessions in the 30 days to 2026-08-26.
  //
  // The duplicate redirects into the canonical guide. The warrants page keeps
  // its URL and content but was retitled to lead with units and warrants rather
  // than "private placements", which removes the overlap without deleting a
  // distinct subtopic that Warrant Radar links to.
  //
  // 308 (permanent: true) rather than 302 — link equity only passes on a
  // permanent redirect, and passing it is the entire point.
  async redirects() {
    return [
      {
        source: "/financial-hub/private-placements-guide",
        destination: "/guides/how-junior-mining-companies-raise-money",
        permanent: true,
      },
      // The document queue is the Queue tab of the Technical Reports page
      // since 2026-12-07. A redirect here, not only redirect() in the page:
      // the page is prerendered, so in production it answered 200 and left
      // the move to the browser, after sign-in and hydration. Temporary
      // (307): an admin address, and a browser keeps a 308 for good.
      {
        source: "/admin/document-queue",
        destination: "/admin/news-flags-reports?tab=queue",
        permanent: false,
      },
      // Addresses an outside SEO audit expected (2026-12-11), named after
      // what the pages are: the published answers ("/answers") and the line
      // under every page, "Data sources" (/methods). Neither path was ever
      // used here; both were 404s.
      {
        source: "/answers",
        destination: "/ask-socrates/answers",
        permanent: true,
      },
      {
        source: "/data-sources",
        destination: "/methods",
        permanent: true,
      },
    ];
  },
};

export default nextConfig;
