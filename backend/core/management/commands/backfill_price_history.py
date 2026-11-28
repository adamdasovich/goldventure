"""
Backfill daily close history from Yahoo for companies with a short feed.

Why this exists
---------------
The JMI indexes admit a name only with 60 closes in the feed (``index_calc``),
and the feed starts the day a company gets its ticker here. A company listed
for years but onboarded without a ticker (Q-Gold, 2026-10-14) would wait a
quarter for no reason. Yahoo's chart endpoint has the history; this writes
the days we are missing and never touches a day we have.

What it writes
--------------
One ``StockPrice`` and one ``MarketData`` row per missing trading day before
today, source 'Yahoo', built by ``StockPriceScraper.price_row_fields`` so a
back-filled row has the same columns as a daily one; the change columns come
from the previous bar of the fetched series. A stored row that now has a
back-filled day before it gets its change columns recomputed from that day
(its own save had no earlier row and wrote zero). Today is left to the daily
task: during the session Yahoo's last bar is the trade so far, not a close.
Published index levels are not restated: a back-filled name was not a
constituent on those days. ``index_backfill --reset`` would see the longer
history and could pick a different universe at past reviews; that is the
reason to leave it alone.

What Yahoo's bars are not
-------------------------
Measured 2026-10-14 over the last 20 stored Stockwatch days of every active
Canadian listing (7,169 day-pairs): Yahoo's close equals ours on 93% of
TSX days, 87% of CSE days and 76% of TSX-V days. Most TSX-V misses are a
half-cent close rounded to the cent (0.145 -> 0.15; 16% of TSX-V days),
the rest a different last print. Yahoo's volume is lower than ours on
about half the days on every exchange: it reports the listing venue's
alone where ours is consolidated across venues (855,800 vs 321,100). So
a back-filled day is a fair close, not the exact print, and the daily
task keeps Stockwatch first for Canadian listings.

Yahoo's closes are the raw prints, not adjusted for a consolidation or
split inside the range. A series with a one-day move beyond
``PRICE_JUMP_RATIO`` between consecutive bars is refused with the two
dates: run again with ``--since`` the day after the event, or write the
whole series and restate it with ``adjust_price_history``.

Safety
------
Yahoo's latest close must be within ``PRICE_JUMP_RATIO`` of our own latest
stored close, else the whole series is refused: a symbol collision looks
like a well-formed history for the wrong business. A company with no stored
close at all is taken on trust, as the daily fetch takes its first quote.

Usage
-----
    python manage.py backfill_price_history                 # dry run, all short histories
    python manage.py backfill_price_history --company 201   # one company (any history length)
    python manage.py backfill_price_history --company 201 --since 2026-04-14 --apply
    python manage.py backfill_price_history --apply
"""

import time
from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count

from core.models import Company, MarketData, StockPrice
from core.trading_calendar import PRICE_JUMP_RATIO, today_et
from mcp_servers.stock_price_scraper import StockPriceScraper


def internal_jump(bars):
    """The first (earlier, later) pair of consecutive bars whose closes are
    more than PRICE_JUMP_RATIO apart, or None."""
    band = float(PRICE_JUMP_RATIO)
    for a, b in zip(bars, bars[1:]):
        ratio = float(b['close']) / float(a['close'])
        if ratio > band or ratio < 1 / band:
            return a, b
    return None


class Command(BaseCommand):
    help = "Backfill missing daily closes from Yahoo for companies with a short price history."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[],
                            help="Company id. Repeatable. Skips the close-count filter.")
        parser.add_argument('--min-closes', type=int, default=60,
                            help="Only companies with fewer stored closes than this (default 60).")
        parser.add_argument('--range', default='1y',
                            help="Yahoo range to fetch (default 1y; 2y, 6mo, ...).")
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help="Ignore bars before this date (YYYY-MM-DD), e.g. the day after a consolidation.")
        parser.add_argument('--delay', type=float, default=0.7,
                            help="Seconds between Yahoo requests (default 0.7).")
        parser.add_argument('--apply', action='store_true',
                            help="Write the rows. Without it, report only.")

    def handle(self, *args, **opts):
        scraper = StockPriceScraper()
        today = today_et().isoformat()
        since = opts['since'].isoformat() if opts['since'] else ''
        companies = (
            Company.objects.filter(is_active=True, is_deleted=False)
            .exclude(ticker_symbol='')
            .order_by('id')
        )
        if opts['company']:
            companies = companies.filter(id__in=opts['company'])
        else:
            companies = companies.annotate(n_closes=Count('stock_prices')).filter(
                n_closes__lt=opts['min_closes'])

        total_written = 0
        rows = []
        for company in companies:
            # The stored dates and the latest close in one query, for the
            # few companies that pass the count test above.
            stored = list(StockPrice.objects.filter(company=company)
                          .order_by('date').values_list('date', 'close_price'))
            if scraper.yahoo_symbol(company.ticker_symbol, company.exchange) is None:
                rows.append((company, len(stored), 'no Yahoo suffix for exchange %r' % company.exchange, 0))
                continue

            fetched = scraper.fetch_yahoo_bars(company.ticker_symbol, company.exchange,
                                               range_=opts['range'])
            time.sleep(opts['delay'])
            # A zero-volume Yahoo bar is a day the name did not trade (Yahoo
            # repeats the last close on it); since C29 the daily feed writes no
            # row for such a day, so the backfill must not fill the gap with a
            # copy either (2026-10-31).
            bars = [b for b in fetched
                    if since <= b['date'] < today and (b.get('volume') or 0) > 0]
            if not bars:
                note = ("only today's bar, left to the daily task" if fetched
                        else 'no bars from Yahoo')
                rows.append((company, len(stored), note, 0))
                continue

            latest_close = stored[-1][1] if stored else None
            if latest_close and latest_close > 0:
                ratio = float(bars[-1]['close']) / float(latest_close)
                if ratio > float(PRICE_JUMP_RATIO) or ratio < 1 / float(PRICE_JUMP_RATIO):
                    rows.append((company, len(stored),
                                 f"REFUSED: Yahoo {bars[-1]['close']} vs stored "
                                 f"{latest_close} ({ratio:.1f}x), wrong symbol?", 0))
                    continue
            jump = internal_jump(bars)
            if jump:
                a, b = jump
                rows.append((company, len(stored),
                             f"REFUSED: {a['close']} on {a['date']} -> {b['close']} on {b['date']}, "
                             f"a consolidation/split Yahoo does not adjust; re-run with "
                             f"--since {b['date']} or restate with adjust_price_history", 0))
                continue

            have = {d: c for d, c in stored}      # stored date -> stored close
            missing = [b for b in bars if date.fromisoformat(b['date']) not in have]
            # Yahoo's series is split-adjusted: a consolidation inside it
            # leaves no marker, and the Dilution Tracker would count the
            # rounds before it in old shares (Sunday Lake Gold, 2026-11-28).
            from core.share_terms import unrecorded_consolidation_releases
            unrecorded = unrecorded_consolidation_releases(
                company.id, date.fromisoformat(bars[0]['date']), date.fromisoformat(bars[-1]['date']))
            warn = ''.join(f"; WARNING consolidation release {rid} of {day} inside this history, none "
                           f"recorded: add a ShareConsolidation row" for rid, day, _t in unrecorded)
            rows.append((company, len(stored),
                         f"{len(bars)} bars {bars[0]['date']}..{bars[-1]['date']}, "
                         f"{len(missing)} missing{warn}", len(missing)))
            if opts['apply'] and missing:
                total_written += self._write(company, bars, have)

        for company, stored, note, _ in rows:
            self.stdout.write(f"  {company.id:4} {company.ticker_symbol:6} "
                              f"{company.name[:30]:30} stored={stored:4}  {note}")
        would = sum(n for *_, n in rows)
        if opts['apply']:
            self.stdout.write(self.style.SUCCESS(f"Done. rows written={total_written}"))
        else:
            self.stdout.write(self.style.NOTICE(
                f"Dry run: {would} rows would be written across {len(rows)} companies."))

    @staticmethod
    def _write(company, bars, have):
        """Insert the bars not in `have` (stored date -> stored close);
        returns the number of days written.

        The previous close for a change column is always what the database
        holds for the day before: the stored print for a day we had, the
        Yahoo bar for a day just written. A stored row that directly
        follows a newly written bar had no earlier row when it was saved,
        so its change columns say zero; they are recomputed from the bar
        now before it.
        """
        written = 0
        prev_close = None
        prev_written = False
        with transaction.atomic():
            for bar in bars:
                day = date.fromisoformat(bar['date'])
                if day in have:
                    stored_close = have[day]
                    if prev_written:
                        stock_fields, _ = StockPriceScraper.price_row_fields(
                            company, {'close': stored_close}, prev_close)
                        change = {k: stock_fields[k] for k in ('change_amount', 'change_percent')}
                        StockPrice.objects.filter(company=company, date=day).update(**change)
                        MarketData.objects.filter(company=company, date=day).update(**change)
                    prev_close = stored_close
                    prev_written = False
                    continue
                stock_fields, market_fields = StockPriceScraper.price_row_fields(
                    company, bar, prev_close)
                StockPrice.objects.create(company=company, date=day, **stock_fields)
                MarketData.objects.get_or_create(company=company, date=day, defaults=market_fields)
                prev_close = bar['close']
                prev_written = True
                written += 1
        return written
