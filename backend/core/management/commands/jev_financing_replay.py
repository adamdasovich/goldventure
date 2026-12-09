"""
Replay financing detection through Jev against flags a human has already
reviewed, and report how the thresholds would have performed.

Read-only: nothing is written to the database. Every reviewed flag is a
labelled example (reviewed_financing = yes, reviewed_false_positive = no), so
this is the calibration set for settings.JEV['FINANCING_FLAG_THRESHOLD'] and
['FINANCING_SUPPRESS_THRESHOLD'].

    manage.py jev_financing_replay                    # reviewed flags, title only
    manage.py jev_financing_replay --with-body        # title + stored full_text
    manage.py jev_financing_replay --recent 30        # unflagged releases from
                                                      # the last 30 days: what
                                                      # Jev would newly flag
    manage.py jev_financing_replay --limit 100 --dry-run

The default is title-only because that is what the scrape tasks have at flag
time; --with-body shows how much the body would add if it were fetched first.
"""
import time
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core import jev
from core.financing_decisions import FINANCING_TYPES, assess, thresholds
from core.jev import company_label

PRICE_PER_MTOK = 0.042
EST_TOKENS_TITLE = 150
EST_TOKENS_BODY = 1500
CANDIDATE_THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


class Command(BaseCommand):
    help = "Replay financing detection through Jev on reviewed flags (read-only) and report threshold performance"

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=None, help='Max releases to send (default: all)')
        parser.add_argument('--with-body', action='store_true',
                            help='Send stored full_text with the title (only releases that have it)')
        parser.add_argument('--recent', type=int, metavar='DAYS', default=None,
                            help='Instead of reviewed flags, replay unflagged releases from the last DAYS days')
        parser.add_argument('--dry-run', action='store_true', help='Count and estimate cost, send nothing')
        parser.add_argument('--show', type=int, default=25, help='How many disagreements to print (default 25)')

    def handle(self, *args, **opts):
        from core.models import NewsRelease, NewsReleaseFlag

        if not jev.is_enabled() and not opts['dry_run']:
            raise CommandError('Jev is not configured (TYPESAFE_API_KEY missing or JEV_ENABLED=false)')

        with_body = opts['with_body']
        if opts['recent']:
            since = timezone.localtime().date() - timedelta(days=opts['recent'])
            qs = (NewsRelease.objects
                  .filter(release_date__gte=since, financing_flag__isnull=True,
                          company__is_active=True, company__is_deleted=False)
                  .select_related('company').order_by('-release_date', '-id'))
            if with_body:
                qs = qs.exclude(full_text='')
            rows = [(r, None) for r in (qs[:opts['limit']] if opts['limit'] else qs)]
            mode = f'unflagged releases since {since}'
        else:
            # values_list, not select_related: this must run before migration
            # 0084 has added the jev_* columns the model now declares.
            labels = dict(
                NewsReleaseFlag.objects
                .filter(status__in=('reviewed_financing', 'reviewed_false_positive'))
                .order_by('-reviewed_at', '-id')
                .values_list('news_release_id', 'status')
            )
            qs = (NewsRelease.objects.filter(id__in=labels.keys())
                  .select_related('company').order_by('-release_date', '-id'))
            if with_body:
                qs = qs.exclude(full_text='')
            rows = [(r, labels[r.id] == 'reviewed_financing')
                    for r in (qs[:opts['limit']] if opts['limit'] else qs)]
            mode = 'reviewed flags'
            # A dismissed flag whose company has a confirmed flag within 120
            # days is (nearly always) an update on that round, not a
            # non-financing. Precision is reported against the rest.
            confirmed_dates = {}
            for rid, status in labels.items():
                if status == 'reviewed_financing':
                    confirmed_dates.setdefault(rid, None)
            for r in NewsRelease.objects.filter(id__in=confirmed_dates.keys()).values('id', 'company_id', 'release_date'):
                confirmed_dates[r['id']] = (r['company_id'], r['release_date'])
            by_company = {}
            for cid, d in filter(None, confirmed_dates.values()):
                by_company.setdefault(cid, []).append(d)
            self._round_update_ids = {
                r.id for r, label in rows
                if not label and any(abs((d - r.release_date).days) <= 120 for d in by_company.get(r.company_id, []))
            }

        n = len(rows)
        est_tokens = n * (EST_TOKENS_BODY if with_body else EST_TOKENS_TITLE)
        self.stdout.write(
            f"{mode}: {n} releases, {'title+body' if with_body else 'title only'}, "
            f"~{est_tokens:,} input tokens, ~${est_tokens / 1e6 * PRICE_PER_MTOK:.4f}"
        )
        if opts['dry_run'] or n == 0:
            return

        flag_at, suppress_below = thresholds()
        results = []
        failed = 0
        tokens = 0
        t0 = time.monotonic()
        for i, (release, label) in enumerate(rows, 1):
            body = release.full_text if with_body else ''
            a = assess(title=release.title, body=body, company_name=company_label(release.company))
            if a is None:
                failed += 1
                continue
            tokens += a.input_tokens
            results.append((release, label, a))
            if i % 50 == 0:
                self.stdout.write(f"  {i}/{n} ... ({time.monotonic() - t0:.0f}s)")
        elapsed = time.monotonic() - t0
        self.stdout.write(
            f"done: {len(results)} answered, {failed} failed, {tokens:,} input tokens "
            f"(${tokens / 1e6 * PRICE_PER_MTOK:.4f}), {elapsed:.0f}s, model {results[0][2].model if results else '?'}\n"
        )

        if opts['recent']:
            self._report_recent(results, flag_at)
        else:
            self._report_reviewed(results, flag_at, suppress_below, opts['show'])

    # ------------------------------------------------------------------ #

    def _report_reviewed(self, results, flag_at, suppress_below, show):
        updates = getattr(self, '_round_update_ids', set())
        pos = [r for r in results if r[1]]
        neg_all = [r for r in results if not r[1]]
        neg_upd = [r for r in neg_all if r[0].id in updates]
        neg = [r for r in neg_all if r[0].id not in updates]
        self.stdout.write(
            f"labelled: {len(pos)} confirmed financings, {len(neg_all)} dismissed "
            f"({len(neg_upd)} are updates on a round confirmed within 120 days, {len(neg)} true non-financings)"
        )
        self.stdout.write(
            f"keyword baseline (every one of these was flagged): "
            f"precision {len(pos) / max(len(pos) + len(neg), 1):.0%} against true non-financings, recall 100%\n"
        )

        self.stdout.write("precision/recall against confirmed vs true non-financings (round updates excluded):")
        self.stdout.write("threshold   flagged   precision   recall   non-fin dropped   financings missed")
        for t in CANDIDATE_THRESHOLDS:
            tp = sum(1 for r in pos if r[2].probability >= t)
            fp = sum(1 for r in neg if r[2].probability >= t)
            flagged = tp + fp
            precision = tp / flagged if flagged else 0.0
            recall = tp / len(pos) if pos else 0.0
            marker = '  <- FLAG' if abs(t - flag_at) < 1e-9 else ''
            self.stdout.write(
                f"  {t:.1f}       {flagged:5d}     {precision:6.0%}     {recall:5.0%}     {len(neg) - fp:5d}             {len(pos) - tp:5d}{marker}"
            )

        # The live rule: flag at >= flag_at; keyword hit (all of these had one)
        # survives down to suppress_below.
        kept_pos = sum(1 for r in pos if r[2].probability >= suppress_below)
        kept_neg = sum(1 for r in neg if r[2].probability >= suppress_below)
        self.stdout.write(
            f"\nlive rule (flag >= {flag_at:.2f}, keyword hit kept down to {suppress_below:.2f}): "
            f"precision {kept_pos / max(kept_pos + kept_neg, 1):.0%}, recall {kept_pos / max(len(pos), 1):.0%}, "
            f"{len(neg) - kept_neg} of {len(neg)} true non-financings silenced, "
            f"{len(pos) - kept_pos} confirmed financings suppressed"
        )

        def dist(rows, attr):
            counts = {}
            for r in rows:
                k = getattr(r[2], attr)
                counts[k] = counts.get(k, 0) + 1
            return ', '.join(f"{k}={v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))

        self.stdout.write(f"\nfinancing_type on confirmed financings: {dist(pos, 'financing_type')}")
        self.stdout.write(f"stage on confirmed financings:           {dist(pos, 'stage')}")
        self.stdout.write(f"stage on dismissed round updates:        {dist(neg_upd, 'stage')}")
        self.stdout.write(f"stage on true non-financings:            {dist(neg, 'stage')}")

        self.stdout.write(f"\nworst disagreements (up to {show} each):")
        self.stdout.write("  confirmed financings Jev scored LOW:")
        for release, _label, a in sorted(pos, key=lambda r: r[2].probability)[:show]:
            self.stdout.write(f"    {a.probability:.2f}  {a.financing_type:<20} {a.stage:<7} {release.company.name[:26]:<26} {release.title[:88]}")
        self.stdout.write("  true non-financings Jev scored HIGH:")
        for release, _label, a in sorted(neg, key=lambda r: -r[2].probability)[:show]:
            self.stdout.write(f"    {a.probability:.2f}  {a.financing_type:<20} {a.stage:<7} {release.company.name[:26]:<26} {release.title[:88]}")

    def _report_recent(self, results, flag_at):
        would = sorted((r for r in results if r[2].probability >= flag_at), key=lambda r: -r[2].probability)
        self.stdout.write(
            f"{len(would)} of {len(results)} unflagged releases would be flagged at >= {flag_at:.2f} "
            f"(the keyword list missed all of these):"
        )
        for release, _label, a in would:
            self.stdout.write(
                f"    {a.probability:.2f}  {a.financing_type:<20} {a.stage:<7} {release.release_date}  "
                f"{release.company.name[:26]:<26} {release.title[:88]}"
            )
        kinds = [k for k in FINANCING_TYPES if k != 'none']
        self.stdout.write(f"\ntypes: {', '.join(kinds)}")
