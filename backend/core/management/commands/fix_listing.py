"""
Move a company to the ticker it actually trades under, replacing the price
history that the wrong symbol collected.

Why this exists
---------------
A company stored under another issuer's symbol collects that issuer's
closes, share count and market cap, and the index weights it on them.
Power Metallic Mines sat under CRE (Critical Elements Lithium) for 176
closes and a JMI spell; Mogotes Metals under ISO (IsoEnergy). The
share-count refresh's issuer-name guard surfaces such rows; this is the fix.

What it does, in order (dry run prints each step and writes nothing)
---------------------------------------------------------------------
1. Asks TMX what trades under the new symbol and checks the issuer's name
   against ours (`names_agree`); a mismatch stops it.
2. Fetches the new symbol's daily history from Yahoo (`--range`, days
   before today). No bars, no change.
3. Backs up every StockPrice / MarketData row of the company to
   backend/data_backups/fix_listing-<timestamp>.json, then deletes them.
4. Sets ticker (and exchange), and the share count: `--shares N` as a
   hand count (source 'admin', held for 30 days by the weekly refresh),
   else the exchange's count (source 'tmx').
5. Writes the new history the way backfill_price_history does, sets
   current_price to the last close, clears the price-problem record.
6. If the company is an open index constituent, `correct_price` switches
   every spell to the new close with the divisor absorbing it and records
   the replaced closes, so published levels still reproduce.

    python manage.py fix_listing --company 304 --ticker PNPN
    python manage.py fix_listing --company 304 --ticker PNPN --shares 236945816 --apply
"""

import json
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.forms.models import model_to_dict
from django.utils import timezone

from core.index_calc import correct_price
from core.management.commands.backfill_price_history import Command as Backfill
from core.models import Company, IndexConstituent, MarketData, StockPrice
from core.tasks_share_counts import company_names, names_agree
from core.trading_calendar import today_et
from mcp_servers.stock_price_scraper import StockPriceScraper, clear_price_problem
from mcp_servers.tmx_insider_client import TMX_EXCHANGES, fetch_share_count, tmx_symbol_candidates


class Command(BaseCommand):
    help = "Move a company to its real ticker and replace the price history the wrong one collected."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, required=True, help='Company id')
        parser.add_argument('--ticker', required=True, help='The symbol it trades under')
        parser.add_argument('--exchange', default=None, help='tsx / tsxv / cse (default: keep)')
        parser.add_argument('--shares', type=int, default=None,
                            help='Share count to set by hand (else the exchange\'s)')
        parser.add_argument('--range', default='1y', help='Yahoo history range (default 1y)')
        parser.add_argument('--note', default='', help='Why, for the index event')
        parser.add_argument('--apply', action='store_true', help='Write, after a JSON backup')

    def handle(self, *args, **opts):
        company = Company.objects.filter(pk=opts['company'], is_deleted=False).first()
        if company is None:
            raise CommandError(f"no company {opts['company']}")
        ticker = opts['ticker'].strip().upper()
        exchange = (opts['exchange'] or company.exchange or '').lower()
        if exchange not in TMX_EXCHANGES:
            raise CommandError(f"exchange {exchange!r} is not one TMX quotes (tsx / tsxv / cse)")
        w = self.stdout.write
        w(f"#{company.id} {company.name}: {company.exchange}:{company.ticker_symbol} -> {exchange}:{ticker}")

        # 1. The exchange's view of the new symbol.
        quote = None
        for symbol in tmx_symbol_candidates(ticker, exchange):
            quote = fetch_share_count(symbol)
            if quote:
                break
        if quote is None:
            raise CommandError(f"TMX knows no {ticker} on {exchange}")
        w(f"  TMX: {quote['symbol']} is '{quote['name']}', {quote['shares']:,} shares, "
          f"last {quote['price']} on the {quote['exchange_name']}")
        if not any(names_agree(ours, quote['name']) for ours in company_names(company)):
            raise CommandError(f"'{quote['name']}' does not look like {company.name}; not touching it")

        # 2. The new history.
        today = today_et().isoformat()
        bars = [b for b in StockPriceScraper().fetch_yahoo_bars(ticker, exchange, range_=opts['range'])
                if b['date'] < today]
        if not bars:
            raise CommandError(f"Yahoo has no bars for {ticker} on {exchange}; nothing changed")
        w(f"  Yahoo: {len(bars)} bars {bars[0]['date']}..{bars[-1]['date']}, last close {bars[-1]['close']}")

        # 3. What goes.
        old_prices = list(StockPrice.objects.filter(company=company).order_by('date'))
        old_market = list(MarketData.objects.filter(company=company).order_by('date'))
        old_closes = {sp.date: sp.close_price for sp in old_prices}
        # Any spell, open or closed: a closed one's days were published on
        # the old series and need the correction event to replay them.
        spells = list(IndexConstituent.objects.filter(company=company).select_related('index'))
        w(f"  replacing {len(old_prices)} StockPrice and {len(old_market)} MarketData rows"
          + (f" ({old_prices[0].date}..{old_prices[-1].date}, last close {old_prices[-1].close_price})"
             if old_prices else ""))
        shares = opts['shares'] or quote['shares']
        w(f"  share count: {company.shares_outstanding} -> {shares:,} "
          f"({'hand count' if opts['shares'] else 'the exchange'})")
        if spells:
            open_codes = sorted({r.index.code for r in spells if r.effective_to is None})
            past_codes = sorted({r.index.code for r in spells if r.effective_to is not None} - set(open_codes))
            if open_codes:
                w(f"  open index spells: {', '.join(open_codes)}; the switch from the old close in use "
                  f"to the new one is absorbed by the divisor (correct_price)")
            if past_codes:
                w(f"  past index spells: {', '.join(past_codes)}; the replaced closes are kept on a "
                  f"correction event so those days still reproduce")
        if not opts['apply']:
            w(self.style.NOTICE("Dry run. Re-run with --apply to write."))
            return

        # 4-6. Write.
        backup = self._backup(company, old_prices, old_market)
        w(f"  backup: {backup}")
        with transaction.atomic():
            StockPrice.objects.filter(company=company).delete()
            MarketData.objects.filter(company=company).delete()
            company.ticker_symbol = ticker
            company.exchange = exchange
            company.shares_outstanding = shares
            company.shares_outstanding_source = 'admin' if opts['shares'] else 'tmx'
            company.shares_outstanding_as_of = today_et()
            company.current_price = bars[-1]['close']
            company.save(update_fields=['ticker_symbol', 'exchange', 'shares_outstanding',
                                        'shares_outstanding_source', 'shares_outstanding_as_of',
                                        'current_price', 'updated_at'])
            written = Backfill._write(company, bars, {})
            w(f"  wrote {written} days of {ticker} history")
            if spells:
                for ev in correct_price(company.id, old_closes, opts['note'] or 'stored under the wrong symbol'):
                    if ev['old_close'] is None:
                        w(f"  {ev['index']}: past spell; replaced closes recorded for the replay")
                    else:
                        w(f"  {ev['index']}: {ev['date']} close in use {ev['old_close']} -> {ev['new_close']}, "
                          f"divisor {ev['divisor_before']} -> {ev['divisor_after']}")
        clear_price_problem(company.id)
        w(self.style.SUCCESS("Written."))

    @staticmethod
    def _backup(company, prices, market) -> Path:
        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(exist_ok=True)
        stamp = timezone.now().strftime('%Y%m%dT%H%M%S')
        path = folder / f'fix_listing-{stamp}.json'
        payload = {
            'company': model_to_dict(company, fields=['id', 'name', 'ticker_symbol', 'exchange',
                                                      'shares_outstanding', 'shares_outstanding_source',
                                                      'shares_outstanding_as_of', 'current_price']),
            'stock_prices': [model_to_dict(r) for r in prices],
            'market_data': [model_to_dict(r) for r in market],
        }
        path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
        return path
