/**
 * /terms (SEO plan, 2026-12-09). Until the owner or a lawyer has read it the
 * page is a draft: a banner says so, next.config.ts sends it with
 * X-Robots-Tag noindex, app/sitemap.ts leaves it out and no page links it.
 * To put it in force: set TERMS_IN_FORCE to true, delete the /terms entry
 * in next.config.ts's headers(), add /terms to the sitemap's static pages
 * and a "Terms" link beside Privacy in the footers.
 * tests/unit/terms.test.mjs fails while those disagree.
 */
export const TERMS_IN_FORCE = false;

/** The date the text was last changed; printed on the page. */
export const TERMS_UPDATED = "2026-12-09";
