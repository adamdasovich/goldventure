/**
 * Free-beta flag. While true: the Pricing nav/footer links disappear, the
 * pricing page and every upgrade prompt show "free during beta" copy instead
 * of checkout, and the site-wide BetaBanner renders.
 *
 * Mirrors the backend's BETA_FREE_ACCESS (config/settings.py), which does the
 * actual enforcement — this flag is presentation only, so the two should be
 * flipped together. NEXT_PUBLIC_* vars are inlined at build time: changing it
 * requires a rebuild (deploy.sh), same as any frontend change.
 *
 * See BETA_MODE.md at the repo root for everything both flags touch and the
 * end-of-beta runbook.
 */
export const BETA_FREE_ACCESS =
  process.env.NEXT_PUBLIC_BETA_FREE_ACCESS === "true";
