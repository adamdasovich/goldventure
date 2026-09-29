"""
Split-adjust one company's stored price history after a share consolidation
or split, and optionally drop the frozen rows after the change.

    python manage.py adjust_price_history --company 17 --ratio 10 --through 2026-09-17
    python manage.py adjust_price_history --company 17 --ratio 10 --through 2026-09-17 --apply

--ratio is what the new share is worth in old shares: 10 for a 10:1
consolidation, 0.5 for a 2-for-1 split. Every StockPrice and MarketData row
dated on or before --through has its prices and change amount multiplied by
it and its volume divided by it. --delete-from DATE also deletes rows dated on
or after DATE: Stockwatch keeps serving a defunct symbol's frozen last price
for days, in pre-change dollars (Portofino's V:POR printed $0.01 six trading
days past its 2026-04-30 consolidation), so --through is the last stale row,
not the effective date.

Why this exists: the nightly fetch rejects a quote more than 5x from the last
stored close as a symbol collision, and a real consolidation beyond 5x looks
the same, so the company froze until someone adjusted the history by hand
(CopperEx from 2026-09-17: 0.55 against a stored 0.055). The price-feed alarm
now reports the rejected ratio; this is the fix it points to.

Each adjusted row's source gains '(split-adj R:1 to DATE)', and a row already
carrying that marker is skipped, so a second run does not multiply twice.
--apply writes backend/data_backups/adjust_price_history-<timestamp>.json
with every row it will change or delete, first.
"""
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.forms.models import model_to_dict
from django.utils import timezone

from core.models import Company, MarketData, StockPrice

PRICE_FIELDS = ('open_price', 'high_price', 'low_price', 'close_price', 'change_amount')
_MARKER_RE = re.compile(r'\s*\(split-adj[^)]*\)')
SOURCE_MAX = 50


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'adjust_price_history-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return path


def ratio_label(ratio: Decimal) -> str:
    if ratio >= 1:
        return f"{ratio.normalize():f}:1"
    return f"1:{(1 / ratio).normalize():f}"


def marked_source(source: str, marker: str) -> str:
    base = _MARKER_RE.sub('', source or '').strip() or 'Unknown'
    return f"{base[:SOURCE_MAX - len(marker) - 1]} {marker}"


def adjust_row(row, ratio: Decimal, marker: str) -> None:
    for field in PRICE_FIELDS:
        value = getattr(row, field, None)
        if value is not None:
            setattr(row, field, (Decimal(value) * ratio).quantize(Decimal('0.0001')))
    row.volume = int(round((row.volume or 0) / float(ratio)))
    row.source = marked_source(row.source, marker)


class Command(BaseCommand):
    help = "Split-adjust a company's StockPrice and MarketData history (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, required=True, help='Company id')
        parser.add_argument('--ratio', required=True,
                            help='New share in old shares: 10 for a 10:1 consolidation, 0.5 for a 2-for-1 split')
        parser.add_argument('--through', required=True,
                            help='Last date (YYYY-MM-DD) still in pre-change prices')
        parser.add_argument('--delete-from', default=None,
                            help='Also delete rows dated on or after this date (frozen post-change prints)')
        parser.add_argument('--apply', action='store_true', help='Write, after a JSON backup')

    def handle(self, *args, **opts):
        try:
            company = Company.objects.get(id=opts['company'])
        except Company.DoesNotExist:
            raise CommandError(f"No company with id {opts['company']}")
        try:
            ratio = Decimal(str(opts['ratio']))
            through = date.fromisoformat(opts['through'])
            delete_from = date.fromisoformat(opts['delete_from']) if opts['delete_from'] else None
        except (InvalidOperation, ValueError) as exc:
            raise CommandError(f'Bad argument: {exc}')
        if ratio <= 0 or ratio == 1:
            raise CommandError('--ratio must be positive and not 1')
        if delete_from and delete_from <= through:
            raise CommandError('--delete-from must be after --through')

        marker = f"(split-adj {ratio_label(ratio)} to {through.isoformat()})"
        w = self.stdout.write
        w(f"#{company.id} {company.name} ({company.ticker_symbol}): x{ratio} through {through}"
          + (f", delete from {delete_from}" if delete_from else ''))

        plan = {}
        for model in (StockPrice, MarketData):
            rows = list(model.objects.filter(company=company, date__lte=through).order_by('date'))
            todo = [r for r in rows if marker not in (r.source or '')]
            doomed = (list(model.objects.filter(company=company, date__gte=delete_from).order_by('date'))
                      if delete_from else [])
            plan[model] = (todo, doomed)
            skipped = len(rows) - len(todo)
            w(f"  {model.__name__}: {len(todo)} row(s) to adjust"
              + (f", {skipped} already adjusted" if skipped else '')
              + (f", {len(doomed)} to delete" if delete_from else ''))
            if todo:
                last = todo[-1]
                w(f"    newest adjusted: {last.date} close {last.close_price} -> "
                  f"{(Decimal(last.close_price) * ratio).quantize(Decimal('0.0001'))}")
            for r in doomed[:10]:
                w(f"    delete {r.date} close {r.close_price} ({r.source})")

        if not any(todo or doomed for todo, doomed in plan.values()):
            w('Nothing to change.')
            return
        if not opts['apply']:
            w('Dry run. Re-run with --apply to write.')
            return

        backup = {
            'company_id': company.id, 'ratio': str(ratio), 'through': through.isoformat(),
            'delete_from': delete_from.isoformat() if delete_from else None,
            'current_price': company.current_price,
            'rows': {model.__name__: [dict(model_to_dict(r), id=r.id) for r in todo + doomed]
                     for model, (todo, doomed) in plan.items()},
        }
        path = write_backup(backup)
        w(f"Backup: {path}")

        with transaction.atomic():
            for model, (todo, doomed) in plan.items():
                for r in todo:
                    adjust_row(r, ratio, marker)
                model.objects.bulk_update(todo, list(PRICE_FIELDS) + ['volume', 'source'], batch_size=500)
                if doomed:
                    model.objects.filter(id__in=[r.id for r in doomed]).delete()
            newest = StockPrice.objects.filter(company=company).order_by('-date').first()
            if newest is not None:
                company.current_price = newest.close_price
                company.save(update_fields=['current_price', 'updated_at'])

        from mcp_servers.stock_price_scraper import clear_price_problem
        clear_price_problem(company.id)
        w(self.style.SUCCESS('Written. The next fetch compares its quote with the adjusted close.'))
