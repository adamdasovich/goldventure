"""
End-of-beta off-ramp: give every non-Stripe user a fresh 30-day comp
Prospector grant so nobody loses access the moment BETA_FREE_ACCESS is
flipped off.

Why this exists: during the beta, effective_tier is forced to Prospector for
everyone, but the stored grant clocks keep ticking. Flip the flag off without
this command and anyone whose 30-day signup grant has already passed drops to
Explorer overnight, with no warning — the reactivation cliff.

What it does, per active non-superuser user:
  - Skips users with a live Stripe subscription (grant_free_month refuses to
    clobber them anyway).
  - Re-grants a fresh comp via PlatformSubscription.grant_free_month(days=N).
  - Clears expiry_notice_sent_at, so notify_expiring_comp_grants_task (which
    warns once per subscription, 5 days ahead) sends each holder a fresh
    heads-up email before this new grant lapses. The existing pipeline is the
    sunset mechanism; this command just rewinds the clocks.

Run it BEFORE flipping BETA_FREE_ACCESS off (order doesn't strictly matter,
but running it first means there is never a moment where a lapsed user is
locked out). Safe to re-run: re-granting resets the same 30-day window.

Usage:
    python manage.py end_beta --dry-run
    python manage.py end_beta
    python manage.py end_beta --days 14
"""

from django.core.management.base import BaseCommand
from django.db.models import Q

from core.company_access import DEAD_SUBSCRIPTION_STATUSES
from core.models import PlatformSubscription, User


class Command(BaseCommand):
    help = 'Grant every non-Stripe user a fresh comp month for the end of beta'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='List who would be granted without writing anything',
        )
        parser.add_argument(
            '--days',
            type=int,
            default=30,
            help='Length of the fresh comp grant (default 30)',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        days = options['days']

        qs = (
            User.objects
            .filter(is_active=True)
            .exclude(is_superuser=True)
            .exclude(Q(email__isnull=True) | Q(email__exact=''))
            .select_related('platform_subscription')
            .order_by('id')
        )

        total = qs.count()
        self.stdout.write(
            f"{total} active non-superuser user(s). Each gets a fresh "
            f"{days}-day comp Prospector grant unless they hold a live "
            f"Stripe subscription."
        )

        granted = skipped_stripe = failed = 0
        for u in qs.iterator():
            sub = getattr(u, 'platform_subscription', None)
            has_live_stripe = bool(
                sub
                and sub.stripe_subscription_id
                and sub.status not in DEAD_SUBSCRIPTION_STATUSES
            )
            if has_live_stripe:
                skipped_stripe += 1
                self.stdout.write(f"  skip (Stripe) {u.id}  {u.email}")
                continue

            if dry_run:
                granted += 1
                self.stdout.write(f"  [dry-run] grant -> {u.id}  {u.email}")
                continue

            try:
                sub, ok = PlatformSubscription.grant_free_month(u, days=days)
                if not ok:
                    # A dead Stripe id (canceled) still blocks grant_free_month.
                    skipped_stripe += 1
                    self.stdout.write(
                        f"  skip (grant refused) {u.id}  {u.email}"
                    )
                    continue
                if sub.expiry_notice_sent_at is not None:
                    sub.expiry_notice_sent_at = None
                    sub.save(update_fields=['expiry_notice_sent_at', 'updated_at'])
                granted += 1
                self.stdout.write(self.style.SUCCESS(f"  granted -> {u.email}"))
            except Exception as e:  # noqa: BLE001 — keep the batch going
                failed += 1
                self.stderr.write(f"  ERROR {u.id} {u.email}: {e}")

        summary = (
            f"Done. Granted: {granted}, skipped (Stripe): {skipped_stripe}, "
            f"failed: {failed}."
        )
        if dry_run:
            self.stdout.write(self.style.WARNING(f"Dry run — nothing written. {summary}"))
        else:
            self.stdout.write(self.style.SUCCESS(summary))
            self.stdout.write(
                "Next: set BETA_FREE_ACCESS=False (backend .env), restart the "
                "three Celery workers + reload gunicorn, set "
                "NEXT_PUBLIC_BETA_FREE_ACCESS=false and rebuild the frontend. "
                "The 5-day expiry warnings resume automatically."
            )
