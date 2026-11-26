"use client";

import Script from "next/script";
import { INTERNAL_TRAFFIC_KEY } from "@/lib/analytics";

interface GoogleAnalyticsProps {
  measurementId: string;
}

export default function GoogleAnalytics({
  measurementId,
}: GoogleAnalyticsProps) {
  // Optional Google Ads tag — activates only once NEXT_PUBLIC_GOOGLE_ADS_ID
  // (e.g. "AW-123456789") is set, enabling conversion tracking + remarketing.
  const adsId = process.env.NEXT_PUBLIC_GOOGLE_ADS_ID;

  // The owner's own visits: a browser that has held a superuser session
  // tags every event it sends, from the first one of each page load, so
  // reports can leave them out (lib/analytics.ts, markInternalTraffic).

  return (
    <>
      <Script
        src={`https://www.googletagmanager.com/gtag/js?id=${measurementId}`}
        strategy="afterInteractive"
      />
      <Script id="google-analytics" strategy="afterInteractive">
        {`
          window.dataLayer = window.dataLayer || [];
          function gtag(){dataLayer.push(arguments);}
          gtag('js', new Date());
          var gaConfig = { page_path: window.location.pathname };
          try {
            var internal = localStorage.getItem('${INTERNAL_TRAFFIC_KEY}') === '1';
            if (!internal) {
              var stored = JSON.parse(localStorage.getItem('user') || 'null');
              if (stored && stored.is_superuser === true) {
                internal = true;
                localStorage.setItem('${INTERNAL_TRAFFIC_KEY}', '1');
              }
            }
            if (internal) {
              gaConfig.traffic_type = 'internal';
              gaConfig.internal_traffic = 1;
            }
          } catch (e) {}
          gtag('config', '${measurementId}', gaConfig);
          ${adsId ? `gtag('config', '${adsId}');` : ""}
        `}
      </Script>
    </>
  );
}
