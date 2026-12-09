"""
Management command to backfill financing flags for historical news releases.

This command scans existing news releases from the past N months and applies the
financing detection logic retroactively. A release whose title matches the
financing or strategic-investment keywords goes through the same two checks as
the daily scrape (_maybe_flag_financing): the dismissal gate, then Jev's
verdict with the keyword hit as the second signal (core/financing_decisions).

It used to flag every keyword hit outright: the 2026-09-15 run made 541 flags
with no dismissal check and no Jev, detection_source left at its default.

Usage:
    python manage.py backfill_financing_flags --months 3            # dry run
    python manage.py backfill_financing_flags --months 3 --apply
    python manage.py backfill_financing_flags --company-id 5 --apply

A dry run (the default since 2026-09-28; it used to write unless given
--dry-run) lists the keyword hits that pass the dismissal gate and asks Jev
nothing. --apply asks Jev about each one (a title-only call, a fraction of a
cent) and first writes data_backups/backfill_financing_flags-<timestamp>.json
with every candidate, then each created flag's id, so a run can be undone.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from core.models import DismissedNewsURL, NewsRelease, NewsReleaseFlag, Company


class Command(BaseCommand):
    help = 'Backfill financing flags for historical news releases'

    def add_arguments(self, parser):
        parser.add_argument(
            '--months',
            type=int,
            default=3,
            help='Number of months to backfill (default: 3)'
        )
        parser.add_argument(
            '--company-id',
            type=int,
            help='Only backfill for specific company ID'
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            help='Ask Jev and create the flags (after a JSON backup). Default is a dry run.'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Accepted for old invocations; a dry run is the default and wins over --apply'
        )
        parser.add_argument(
            '--send-emails',
            action='store_true',
            help='Send email notifications for newly flagged items (default: False for backfill)'
        )

    def handle(self, *args, **options):
        months = options['months']
        company_id = options.get('company_id')
        dry_run = options['dry_run'] or not options['apply']
        send_emails = options['send_emails']

        self.stdout.write(self.style.SUCCESS(f'\n{"="*80}'))
        self.stdout.write(self.style.SUCCESS('BACKFILL FINANCING FLAGS'))
        self.stdout.write(self.style.SUCCESS(f'{"="*80}\n'))

        # Calculate date range
        cutoff_date = timezone.now() - timedelta(days=months * 30)
        self.stdout.write(f'[Date] Scanning news releases from: {cutoff_date.strftime("%Y-%m-%d")}')
        self.stdout.write(f'{"[Mode] Dry run - no flags will be created" if dry_run else "[Mode] Creating flags for matches"}\n')

        # Get news releases to scan
        queryset = NewsRelease.objects.filter(
            release_date__gte=cutoff_date.date()
        ).select_related('company')

        if company_id:
            queryset = queryset.filter(company_id=company_id)
            company = Company.objects.get(id=company_id)
            self.stdout.write(f'[Company] Filtering to company: {company.name}\n')

        total_news = queryset.count()
        self.stdout.write(f'[Total] News releases to scan: {total_news}\n')

        # The daily scrape's keyword lists, not a copy that can drift from them
        from core.tasks import (
            ALL_FINANCING_KEYWORDS, MAJOR_MINERS, NEWS_SIMILARITY_THRESHOLD, STRATEGIC_KEYWORDS,
        )

        # Scan news releases
        matches = []
        already_flagged = 0
        suppressed_dismissed = 0
        processed = 0

        for news in queryset:
            processed += 1
            if processed % 100 == 0:
                self.stdout.write(f'[Progress] Processed {processed}/{total_news}...')

            # Check if already flagged
            existing_flag = NewsReleaseFlag.objects.filter(news_release=news).first()
            if existing_flag:
                already_flagged += 1
                continue

            # Detect keywords in title
            title_lower = (news.title or '').lower()
            detected_keywords = [kw for kw in ALL_FINANCING_KEYWORDS if kw in title_lower]

            if detected_keywords:
                # Same dismissal gate as the scrape path, date window included
                is_similar, _matched = DismissedNewsURL.is_similar_to_dismissed(
                    company=news.company,
                    url=news.url,
                    title=news.title,
                    similarity_threshold=NEWS_SIMILARITY_THRESHOLD,
                    release_date=news.release_date,
                )
                if is_similar:
                    suppressed_dismissed += 1
                    continue

                # Categorize as financing or strategic investment
                is_strategic = any(kw in detected_keywords for kw in STRATEGIC_KEYWORDS + MAJOR_MINERS)
                category = 'Strategic Investment' if is_strategic else 'Financing'

                matches.append({
                    'news': news,
                    'keywords': detected_keywords,
                    'category': category
                })

        # Display results
        self.stdout.write(f'\n{"="*80}')
        self.stdout.write(self.style.SUCCESS('SCAN RESULTS'))
        self.stdout.write(f'{"="*80}\n')
        self.stdout.write(f'Total news releases scanned: {total_news}')
        self.stdout.write(f'Already flagged (skipped): {already_flagged}')
        self.stdout.write(f'Suppressed by dismissals: {suppressed_dismissed}')
        self.stdout.write(f'New keyword matches found: {len(matches)} (Jev decides which become flags)\n')

        if not matches:
            self.stdout.write(self.style.WARNING('[Info] No new financing-related news releases found.'))
            return

        # Display matches
        self.stdout.write(f'\n{"="*80}')
        self.stdout.write(self.style.SUCCESS('DETECTED MATCHES'))
        self.stdout.write(f'{"="*80}\n')

        for i, match in enumerate(matches, 1):
            news = match['news']
            keywords = match['keywords']
            category = match['category']

            self.stdout.write(f'\n{i}. [{category}] {news.company.name}')
            self.stdout.write(f'   Date: {news.release_date}')
            self.stdout.write(f'   Title: {news.title[:80]}...' if len(news.title) > 80 else f'   Title: {news.title}')
            self.stdout.write(f'   Keywords: {", ".join(keywords)}')
            self.stdout.write(f'   URL: {news.url}')

        # Create flags if not dry run
        if not dry_run:
            self.stdout.write(f'\n{"="*80}')
            self.stdout.write(self.style.SUCCESS('CREATING FLAGS'))
            self.stdout.write(f'{"="*80}\n')

            from core.financing_decisions import assess, decide, flag_defaults
            from core.jev import company_label

            backup_dir = Path(settings.BASE_DIR) / 'data_backups'
            backup_dir.mkdir(parents=True, exist_ok=True)
            backup = backup_dir / f'backfill_financing_flags-{timezone.now():%Y%m%d-%H%M%S}.json'
            record = {
                'candidates': [{
                    'release_id': m['news'].id, 'company_id': m['news'].company_id,
                    'release_date': str(m['news'].release_date), 'title': m['news'].title,
                    'url': m['news'].url, 'keywords': m['keywords'],
                } for m in matches],
                'created_flags': [],
            }
            backup.write_text(json.dumps(record, indent=2))
            self.stdout.write(f'[Backup] {backup}')

            created_count = 0
            jev_suppressed = 0
            for match in matches:
                news = match['news']
                keywords = match['keywords']

                # Jev's verdict with the keyword hit as the second signal,
                # exactly as _maybe_flag_financing decides; keyword-only when
                # Jev is unavailable.
                assessment = assess(title=news.title, company_name=company_label(news.company))
                should_flag, source, reason = decide(assessment, keywords)
                if not should_flag:
                    jev_suppressed += 1
                    self.stdout.write(f'[Skipped] {news.company.name}: {reason}')
                    continue

                flag, flag_created = NewsReleaseFlag.objects.get_or_create(
                    news_release=news,
                    defaults=flag_defaults(assessment, keywords, source),
                )
                if not flag_created:
                    continue
                created_count += 1
                record['created_flags'].append({'model': 'NewsReleaseFlag', 'id': flag.id})
                backup.write_text(json.dumps(record, indent=2))

                self.stdout.write(f'[Created] Flag #{flag.id} for {news.company.name} ({source}, {reason})')

                # Send email notification if requested
                if send_emails:
                    try:
                        from core.notifications import send_financing_flag_notification
                        send_financing_flag_notification(flag, news.company, news)
                        self.stdout.write(f'   [Email] Sent notification')
                    except Exception as e:
                        self.stdout.write(self.style.WARNING(f'   [Warning] Failed to send email: {str(e)}'))

            self.stdout.write(f'\n{self.style.SUCCESS(f"[Success] Created {created_count} flags")}')
            self.stdout.write(f'[Info] Not flagged on Jev\'s verdict: {jev_suppressed}')

            if not send_emails:
                self.stdout.write(self.style.WARNING('\n[Info] Email notifications were NOT sent (use --send-emails to enable)'))

        else:
            self.stdout.write(f'\n{self.style.WARNING("[Dry Run] No flags were created")}')
            self.stdout.write(f'   Re-run with --apply to put {len(matches)} release(s) to Jev and flag the ones it keeps')

        # Summary
        self.stdout.write(f'\n{"="*80}')
        self.stdout.write(self.style.SUCCESS('SUMMARY'))
        self.stdout.write(f'{"="*80}\n')
        self.stdout.write(f'Period scanned: {cutoff_date.strftime("%Y-%m-%d")} to {timezone.now().strftime("%Y-%m-%d")}')
        self.stdout.write(f'News releases scanned: {total_news}')
        self.stdout.write(f'Already flagged: {already_flagged}')
        self.stdout.write(f'New matches: {len(matches)}')
        if not dry_run:
            self.stdout.write(f'Flags created: {created_count}')
            self.stdout.write(f'Emails sent: {created_count if send_emails else 0}')
        self.stdout.write(f'\n{self.style.SUCCESS("[Complete] Backfill finished!")}\n')
