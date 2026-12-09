/**
 * /terms (SEO plan, 2026-12-09). Drafted that morning and put in force the
 * same day: the owner read it and had it published as it stood, its six
 * open points (the securities wording for registering interest in a
 * financing, plan refunds, store shipping and returns, forum moderation,
 * automated collection, the liability limit and governing law) left unsaid
 * until he supplies them. While false, the page is a draft: a banner says
 * so, next.config.ts sends it with X-Robots-Tag noindex, app/sitemap.ts
 * leaves it out and no page links it. tests/unit/terms.test.mjs fails
 * while the switch, the header, the sitemap and the footer link disagree.
 */
export const TERMS_IN_FORCE = true;

/** The date the text was last changed; printed on the page. */
export const TERMS_UPDATED = "2026-12-09";
