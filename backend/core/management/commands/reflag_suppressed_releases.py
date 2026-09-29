"""Flag the releases the undated dismissal gate dropped.

Until 2026-09-28 DismissedNewsURL.is_similar_to_dismissed compared a new
release's title with every dismissal the company ever had, with no date
limit, and matched every release on an index.php?content_id= site to one
another. A match skipped the flagger with nothing but a "[SKIP] Similar to
previously dismissed" log line. September 2026 lost at least four releases
that way: Clean Air Metals' closing (09-22), Perseverance's upsize to
C$10,000,000 (09-17), Grizzly's private placement (09-15) and White Gold's
PEA filing (09-25).

This replays the old gate and the new one over releases that carry no flag
in the scope, and puts each release the old gate suppressed and the new one
lets through to the normal flagger: _maybe_flag_financing (Jev + keywords,
dismissal gate) or _maybe_flag_report (report keywords, dismissal gate).

    manage.py reflag_suppressed_releases                  # list them; dry run
    manage.py reflag_suppressed_releases --apply          # flag them
    manage.py reflag_suppressed_releases --scope financing --company 379

The dry run makes no Jev call. --apply writes a JSON backup first
(data_backups/reflag_suppressed_releases-<timestamp>.json: every candidate,
then the id of every flag created, which is what to delete to undo it).

Two side effects of --apply to know about:
  * _maybe_flag_financing emails the usual new-flag notification for each
    financing flag it creates, and uses the 90-day onboarding window
    (is_new_company=True) because these releases are past the daily 7 days.
  * A new report flag enters the nightly report hunt, which can auto-queue a
    report it finds for GPU processing (White Gold's PEA would be one).
Recording what a recovered flag says (e.g. the Perseverance upsize on
financing #425) is the reviewer's job in the queue, not this command's.
"""
import json
import re
from datetime import timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import DismissedNewsURL, NewsRelease, NewsReportFlag

SCOPES = {
    # scope: (DismissedNewsURL.reason, reverse accessor of the flag on NewsRelease)
    'financing': ('false_positive', 'financing_flag'),
    'report': ('report_false_positive', 'report_flag'),
}


def _old_normalize_url(url):
    """DismissedNewsURL.normalize_url as it was before 2026-09-28."""
    if not url:
        return ''
    parsed = urlparse(url)
    normalized = urlunparse((parsed.scheme, parsed.netloc, parsed.path, '', '', '')).rstrip('/')
    return re.sub(r'-\d+(-\d+)*$', '', normalized).lower()


def old_gate(rows, url, title, threshold):
    """The pre-2026-09-28 gate over one company's rows: (suppressed, row)."""
    for row in rows:
        if url and row.url == url:
            return True, row
    old_norm = _old_normalize_url(url)
    if old_norm:
        for row in rows:
            if _old_normalize_url(row.url) == old_norm:
                return True, row
    norm_title = DismissedNewsURL.normalize_title(title)
    if norm_title:
        for row in rows:
            if row.normalized_title and SequenceMatcher(None, norm_title, row.normalized_title).ratio() >= threshold:
                return True, row
    return False, None


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


class Command(BaseCommand):
    help = 'Flag releases the undated dismissal gate suppressed; dry run unless --apply'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Run the flagger on them (after a JSON backup). Default is a dry run.')
        parser.add_argument('--scope', choices=['financing', 'report', 'both'], default='both')
        parser.add_argument('--financing-days', type=int, default=90,
                            help='Financing look-back; _maybe_flag_financing flags 90 days at most (default 90)')
        parser.add_argument('--report-days', type=int, default=365,
                            help='Report look-back (default 365, the daily report window)')
        parser.add_argument('--company', type=int, action='append', help='Restrict to company id(s)')

    def handle(self, *args, **opts):
        from core.tasks import (
            NEWS_FLAG_DAYS_ONBOARDING, NEWS_SIMILARITY_THRESHOLD, _detect_report_keywords,
            _maybe_flag_financing, _maybe_flag_report, ALL_FINANCING_KEYWORDS,
        )

        scopes = ['financing', 'report'] if opts['scope'] == 'both' else [opts['scope']]
        today = timezone.localtime().date()
        days = {
            'financing': min(opts['financing_days'], NEWS_FLAG_DAYS_ONBOARDING),
            'report': opts['report_days'],
        }

        candidates = []  # (scope, release, matched old row)
        for scope in scopes:
            reason, accessor = SCOPES[scope]
            companies = (DismissedNewsURL.objects.filter(reason=reason)
                         .values_list('company_id', flat=True).distinct())
            if opts['company']:
                companies = companies.filter(company_id__in=opts['company'])
            for company_id in companies:
                rows = list(DismissedNewsURL.objects.filter(company_id=company_id, reason=reason).order_by('id'))
                releases = (NewsRelease.objects
                            .filter(company_id=company_id, release_date__gte=today - timedelta(days=days[scope]))
                            .filter(**{f'{accessor}__isnull': True})
                            .select_related('company').order_by('release_date'))
                for r in releases:
                    title = r.title or ''
                    if scope == 'report' and not _detect_report_keywords(title.lower()):
                        continue  # _maybe_flag_report never reaches the gate without one
                    was, old_row = old_gate(rows, r.url, title, NEWS_SIMILARITY_THRESHOLD)
                    if not was:
                        continue
                    still, _ = DismissedNewsURL.is_similar_to_dismissed(
                        company=r.company, url=r.url, title=title,
                        similarity_threshold=NEWS_SIMILARITY_THRESHOLD, reason=reason,
                        release_date=r.release_date,
                    )
                    if still:
                        continue  # a true near-duplicate; the fixed gate keeps suppressing it
                    candidates.append((scope, r, old_row))

        for scope, r, old_row in candidates:
            keywords = ([kw for kw in ALL_FINANCING_KEYWORDS if kw in (r.title or '').lower()]
                        if scope == 'financing' else _detect_report_keywords((r.title or '').lower()))
            gap = (r.release_date - old_row.release_date).days if old_row.release_date else None
            self.stdout.write(
                f'  {scope:<9} #{r.id:<6} {r.company.name[:26]:<26} {r.release_date}  '
                f'was dropped by dismissal #{old_row.id} ({"+%dd" % gap if gap is not None else "date unknown"})  '
                f'kw={",".join(keywords) or "-"}  | {(r.title or "")[:70]}'
            )
        by_scope = {s: sum(1 for c in candidates if c[0] == s) for s in scopes}
        self.stdout.write(
            f'{len(candidates)} release(s) the old gate suppressed and the fixed gate lets through: '
            + ', '.join(f'{n} {s}' for s, n in by_scope.items())
        )
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to put them to the flagger '
                              '(financing: Jev decides; report: keyword hit).')
            return
        if not candidates:
            return

        backup_dir().mkdir(parents=True, exist_ok=True)
        path = backup_dir() / f'reflag_suppressed_releases-{timezone.now():%Y%m%d-%H%M%S}.json'
        record = {
            'candidates': [{
                'scope': scope, 'release_id': r.id, 'company_id': r.company_id,
                'release_date': str(r.release_date), 'title': r.title, 'url': r.url,
                'old_dismissal_id': old_row.id,
            } for scope, r, old_row in candidates],
            'created_flags': [],
        }
        path.write_text(json.dumps(record, indent=2))
        self.stdout.write(f'Backup: {path}')

        created = {'financing': 0, 'report': 0}
        for scope, r, _old in candidates:
            try:
                if scope == 'financing':
                    flag = _maybe_flag_financing(
                        news_release_obj=r, company=r.company, title=r.title, url=r.url,
                        release_date=r.release_date, is_new_company=True,
                    )
                    # The release had no flag, so a returned one is new
                    if flag is not None:
                        record['created_flags'].append({'model': 'NewsReleaseFlag', 'id': flag.id})
                        created[scope] += 1
                else:
                    _maybe_flag_report(
                        news_release_obj=r, company=r.company, title=r.title, url=r.url,
                        release_date=r.release_date, is_new_company=False, cutoff_days=opts['report_days'],
                    )
                    flag = NewsReportFlag.objects.filter(news_release=r).first()
                    if flag is not None:
                        record['created_flags'].append({'model': 'NewsReportFlag', 'id': flag.id})
                        created[scope] += 1
            except Exception as exc:  # one bad release must not stop the rest
                self.stderr.write(f'  #{r.id}: FAILED {type(exc).__name__}: {exc}')
            path.write_text(json.dumps(record, indent=2))

        self.stdout.write(self.style.SUCCESS(
            f'{created["financing"]} financing flag(s) and {created["report"]} report flag(s) created '
            f'from {len(candidates)} candidate(s); ids in {path}'
        ))
