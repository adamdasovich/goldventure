# Beta Mode (free open beta)

Subscriptions are temporarily disabled for the beta period. Two env flags
control everything; no code changes are needed to turn it on or off.

| Flag                                | Where                                      | Effect                                                                                       |
| ----------------------------------- | ------------------------------------------ | -------------------------------------------------------------------------------------------- |
| `BETA_FREE_ACCESS=True`             | backend `.env` (`config/settings.py`)      | Enforcement: everyone with an account is Prospector, checkout refused, expiry email silenced |
| `NEXT_PUBLIC_BETA_FREE_ACCESS=true` | frontend `.env.production` (`lib/beta.ts`) | Presentation: Pricing links hidden, beta ribbon/badge shown, upgrade copy swapped            |

Flip them **together**. The backend flag needs Celery restarts + gunicorn
reload; the frontend flag is inlined at build time, so it needs `./deploy.sh`.

## What the backend flag touches

| File                                                                | What it does while the flag is on                                                                                                                                                                                                                                                                                                                                                                            |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `config/settings.py`                                                | Defines `BETA_FREE_ACCESS` (env-driven, default off)                                                                                                                                                                                                                                                                                                                                                         |
| `core/entitlements.py` → `resolve_effective_tier()`                 | Every authenticated user resolves to `prospector` — unlocks all `@tier_gated` / `@requires_tier` views, CSV export, financing teasers. Anonymous callers still get Explorer teasers                                                                                                                                                                                                                          |
| `core/models/community.py` → `PlatformSubscription.effective_tier`  | Same override at the model property, covering `/auth/me` payloads, `daily_chat_limit`, `allowed_tools`, `features`                                                                                                                                                                                                                                                                                           |
| `core/entitlements.py` → `chat_limit_for()`                         | **The one exception to the override.** Chat stays at the free tier's cap (`CHAT_LIMITS['explorer']`, 3 a day) for every account that is not Stripe-backed or a superuser, comp grants included. Owner's decision 2026-10-17: the free tier is three questions a day, the paid tier returns when demand for more appears. `PlatformSubscription.daily_chat_limit` and `get_or_create_ai_usage()` both read it |
| `core/views/platform_subscriptions.py` → `platform_signup_offer`    | `signup_chat_limit` says what a new account can ask today (3 during the beta), so the sign-in card and the landing copy state the cap instead of "unlimited"                                                                                                                                                                                                                                                 |
| `core/views/platform_subscriptions.py` → `platform_create_checkout` | Returns 503 `beta_free_access`                                                                                                                                                                                                                                                                                                                                                                               |
| `core/views/platform_subscriptions.py` → `platform_signup_offer`    | Adds `beta_free_access: true` to the public payload (drives frontend copy)                                                                                                                                                                                                                                                                                                                                   |
| `core/views/company_subscriptions.py` → `company_create_checkout`   | Returns 503 `beta_free_access`                                                                                                                                                                                                                                                                                                                                                                               |
| `core/company_access.py` → `company_subscription_active()`          | Returns True — approved company reps edit their page without paying. Identity (approved access request) is still required                                                                                                                                                                                                                                                                                    |
| `core/tasks.py` → `notify_expiring_comp_grants_task`                | Early-exits — no "your early access ends" upsell emails. Beat entry untouched                                                                                                                                                                                                                                                                                                                                |
| `core/email_service.py` → `send_welcome_email`                      | Renders `welcome_email_beta.html` instead of `welcome_email_draft.html`                                                                                                                                                                                                                                                                                                                                      |

**Deliberately left alone:** both Stripe webhooks, the billing portal,
cancel/reactivate endpoints (the one live subscription keeps syncing and can
self-serve cancel), the store (one-time purchases, not subscriptions),
`WELCOME_FREE_MONTH_ENABLED` (grants keep stamping dates — that matters at
reactivation), and the weekly Stripe credential checks.

## What the frontend flag touches

| File                                                   | Change while the flag is on                                                                                                                                |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `lib/beta.ts`                                          | The flag itself                                                                                                                                            |
| `components/BetaBanner.tsx` + `app/ClientLayout.tsx`   | Site-wide gold "Open Beta" ribbon, dismissible (localStorage, resurfaces after 7 days)                                                                     |
| `components/SiteHeader.tsx`                            | Pricing link hidden (desktop + mobile)                                                                                                                     |
| `app/HomeClient.tsx`                                   | Footer Pricing link hidden; "Open Beta · 100% Free" hero badge shown once the ribbon is dismissed (one message at a time, 2026-12-11; `lib/betaBanner.ts`) |
| `app/pricing/page.tsx`                                 | Short-circuits to a beta notice (all plan/checkout code preserved below the early return)                                                                  |
| `app/sitemap.ts`                                       | `/pricing` dropped from the sitemap                                                                                                                        |
| `components/UpgradeModal.tsx`                          | "Free During the Beta" copy, links home instead of /pricing                                                                                                |
| `components/TierGateBanner.tsx`                        | "free with an account during the beta", CTA → home                                                                                                         |
| `app/open-financings/OpenFinancingsClient.tsx`         | Locked-card + banner CTAs → home, beta copy                                                                                                                |
| `app/investor-tools/page.tsx`                          | Badge: "All N tools free during the open beta"                                                                                                             |
| `components/ChatInterface.tsx`                         | "N msgs/day · Upgrade" badge hidden; create-account prompt uses beta copy (via `offer.beta_free_access`)                                                   |
| `lib/signupOffer.ts` + `components/FreeAccountCTA.tsx` | `beta_free_access` field; CTA copy becomes "Everything is free during the beta"                                                                            |
| `components/company/CompanyRepRegistrationModal.tsx`   | $50/month block → "Free during beta"                                                                                                                       |
| `app/companies/[id]/CompanyDetailClient.tsx`           | Trial line → "Free during the open beta". (The subscribe-gate banner disappears on its own — the API stops returning `requires_subscription`)              |

Gate prompts for **logged-out** visitors stay on purpose — they drive account
creation; only their copy changes ("create a free account" instead of
"upgrade").

## Emails

- **Disabled:** `notify_expiring_comp_grants_task` (the only automated
  subscription email). Template `grant_expiry_notice.html` untouched.
- **Swapped:** welcome email uses `welcome_email_beta.html` (delete that file
  at reactivation). `welcome_email_draft.html` gained the watchlist section,
  the Weekly Snapshot wording and the financing page names on 2026-11-03,
  like the beta template, and its "unlimited AI chat" lines were removed the
  same day. Comp grants are capped at 3 questions a day **only while
  `BETA_FREE_ACCESS` is on** (`chat_limit_for()`); once it is off a comp
  grant reads as Prospector and asks without limit until it lapses (below).
- **One-off announcement:** `python manage.py send_beta_announcement --dry-run`
  then without the flag. Template `beta_announcement_email.html`. Sends to all
  active users with an email; `--start-after <id>` resumes a partial send.
- **Untouched:** store order/shipping emails.

## Turning beta ON (launch)

1. Backend: add `BETA_FREE_ACCESS=True` to `/var/www/goldventure/backend/.env`,
   then `systemctl restart celery-worker celery-scrape celery-interactive
celery-beat && systemctl reload gunicorn`.
2. Frontend: add `NEXT_PUBLIC_BETA_FREE_ACCESS=true` to
   `/var/www/goldventure/frontend/.env.production`, then `./deploy.sh`.
3. Verify: `/api/platform/signup-offer/` shows `"beta_free_access": true`;
   homepage shows the ribbon, and the hero badge once the ribbon is
   dismissed; Pricing gone from the nav;
   `/pricing` shows the beta notice; a non-superuser test login sees every
   investor tool unlocked.
4. When ready: `python manage.py send_beta_announcement --dry-run`, review the
   list, then run it live.

## Turning beta OFF (reactivation — avoids the cliff)

During beta the stored grant clocks keep ticking, so many users' 30-day
grants will already be past. Flipping the flag off alone would drop them to
Explorer overnight. The off-ramp:

1. **~2 weeks ahead:** announce the end date (email + optionally change the
   ribbon copy to a countdown / early-bird offer;
   `STRIPE_LAUNCH_PROMO_CODE` machinery still exists for a promo code).
2. **Re-grant:** `python manage.py end_beta --dry-run`, review, then run live.
   Every active non-Stripe user gets a fresh 30-day comp Prospector grant and
   their `expiry_notice_sent_at` is cleared. **That includes unlimited
   Socrates for the 30 days** (`CHAT_LIMITS['prospector']` is 0), and so does
   every new account while `WELCOME_FREE_MONTH_ENABLED` is on. The owner's
   choice of 2026-12-02: the month is the trial of the paid tier, and the
   drop back to 3 a day when it lapses is the upgrade moment the expiry email
   names. Cap hits stop measuring demand for that month; read the
   `socrates_unlimited_interest_at` count from before it.
3. **Flip the flags off** (reverse of "Turning beta ON": env edits, Celery
   restart + gunicorn reload, frontend rebuild).
4. Nothing else to do: everyone has ≥30 days of runway, and
   `notify_expiring_comp_grants_task` (daily, 9:30) resumes and warns each
   user 5 days before their new grant lapses, with the pricing link and any
   promo code.
5. Cleanup (optional, any time after): delete `welcome_email_beta.html`,
   `beta_announcement_email.html`, `components/BetaBanner.tsx`, and this file;
   remove the `BETA_FREE_ACCESS` branches. Nothing breaks if they stay — both
   flags default off.

## Notes

- The one live Stripe subscription (user 1, renewing monthly) keeps billing
  and syncing throughout — beta mode never touches Stripe state.
- `end_beta` is safe to re-run (it just resets the same 30-day window) and
  never touches live Stripe subscribers (`grant_free_month` refuses them).
