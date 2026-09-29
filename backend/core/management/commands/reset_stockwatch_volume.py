"""
Zero the stored Stockwatch 'volume', which was never the day's volume.

    python manage.py reset_stockwatch_volume --before 2026-09-29            # dry run
    python manage.py reset_stockwatch_volume --before 2026-09-29 --apply

The Stockwatch parse read cells by position and took the ask SIZE for the
day's volume: RPX stored 6,000 shares on a day Stockwatch showed 506,900
traded, AXO 10,000, FFF runs of 500 and 5,000. Every StockPrice and
MarketData row from Stockwatch before the header-based parse went live
carries that number. Left in place, it becomes the 20-day baseline the first
real volumes are compared with, so the unusual-volume detector and the weekly
report's volume multiple would flag nearly every company for four weeks.
Zero is what the readers treat as "no volume": the detector skips those days,
and the weekly volume multiple averages only days with volume and stays blank
until five baseline days have one.

--before is the first date fetched by the fixed parser (the deploy day's
fetch). Rows from other sources (Alpha Vantage) are left alone. --apply writes
backend/data_backups/reset_stockwatch_volume-<timestamp>.json with each row's
id and volume first.
"""
import json
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core.models import MarketData, StockPrice


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'reset_stockwatch_volume-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, default=str), encoding='utf-8')
    return path


class Command(BaseCommand):
    help = "Zero pre-fix Stockwatch volumes (ask sizes) in StockPrice and MarketData (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--before', required=True,
                            help='First date fetched by the fixed parser (YYYY-MM-DD); earlier rows are reset')
        parser.add_argument('--apply', action='store_true', help='Write, after a JSON backup')

    def handle(self, *args, **opts):
        try:
            before = date.fromisoformat(opts['before'])
        except ValueError:
            raise CommandError('--before takes YYYY-MM-DD')
        querysets = {
            model.__name__: model.objects.filter(date__lt=before, source__startswith='Stockwatch')
                                         .exclude(volume=0)
            for model in (StockPrice, MarketData)
        }
        for name, qs in querysets.items():
            self.stdout.write(f"{name}: {qs.count()} Stockwatch row(s) before {before} with a non-zero volume")
        if not any(qs.exists() for qs in querysets.values()):
            return
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to zero them.')
            return
        path = write_backup({name: list(qs.values_list('id', 'volume')) for name, qs in querysets.items()})
        self.stdout.write(f"Backup: {path}")
        with transaction.atomic():
            for name, qs in querysets.items():
                n = qs.update(volume=0)
                self.stdout.write(self.style.SUCCESS(f"{name}: {n} row(s) zeroed."))
