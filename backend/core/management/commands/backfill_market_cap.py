"""
Backfill shares outstanding and market capitalisation from Yahoo Finance.

Why this exists
---------------
`companies.market_cap_usd` was populated for 28 of 396 companies and
`market_data.market_cap_usd` for 0 of 53,053 rows, so every market-cap-derived
metric on the platform resolved to null and any sort by market cap sorted by
zero. `shares_outstanding` was only 18% filled, so it could not be computed
locally either.

Since 2026-10-14 the weekly `refresh_share_counts` keeps the share count
current from the exchange's own figure (TMX) and the daily price save
stamps the market cap, so this is the one-off filler for a name neither
covers yet. A count it writes is marked source 'yahoo' with today's date;
a count the exchange or an admin wrote ('tmx', 'admin') is left alone,
and so is the market cap (Yahoo's is its own count x price; the daily
save computes ours from the count on file); only the price is refreshed.

Source
------
`mcp_servers.yahoo_quotes.YahooQuoteClient` (Yahoo's quoteSummary endpoint,
which carries both `sharesOutstanding` and `marketCap`; values are converted
to USD via Yahoo's own FX pairs).

Usage
-----
    python manage.py backfill_market_cap --dry-run
    python manage.py backfill_market_cap --limit 20
    python manage.py backfill_market_cap
"""

import time
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand

from core.models import Company, MarketData
from core.trading_calendar import today_et
from mcp_servers.yahoo_quotes import YahooQuoteClient, yahoo_symbol


class Command(BaseCommand):
    help = "Backfill shares outstanding and market cap from Yahoo Finance."

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=0,
                            help="Only process this many companies. 0 = all.")
        parser.add_argument('--delay', type=float, default=0.7,
                            help="Seconds between requests (default 0.7). Yahoo 429s on bursts.")
        parser.add_argument('--dry-run', action='store_true',
                            help="Fetch and report without writing.")
        parser.add_argument('--only-missing', action='store_true',
                            help="Skip companies that already have shares outstanding.")

    # ------------------------------------------------------------------

    def handle(self, *args, **opts):
        client = YahooQuoteClient(log=self.stderr.write)
        if not client.authenticate():
            self.stderr.write(self.style.ERROR("Could not obtain a Yahoo crumb — aborting."))
            return
        fx = client.load_fx()
        self.stdout.write(f"FX to USD: { {k: round(v, 4) for k, v in fx.items()} }")

        companies = Company.objects.filter(
            is_active=True, is_deleted=False
        ).exclude(ticker_symbol='').order_by('name')
        if opts['only_missing']:
            companies = companies.filter(shares_outstanding__isnull=True)
        if opts['limit']:
            companies = companies[:opts['limit']]

        total = companies.count()
        self.stdout.write(f"Processing {total} companies\n")

        ok = skipped = failed = 0
        for i, company in enumerate(companies, 1):
            symbol = yahoo_symbol(company.ticker_symbol, company.exchange)
            if not symbol:
                skipped += 1
                continue

            data = client.quote(symbol)
            if not data:
                failed += 1
                self.stdout.write(f"  [{i}/{total}] {company.name[:34]:34s} {symbol:12s} no data")
                time.sleep(opts['delay'])
                continue

            shares, mcap_usd, currency, price = data
            self.stdout.write(
                f"  [{i}/{total}] {company.name[:34]:34s} {symbol:12s} "
                f"shares={shares or '-':>14} mcap_usd={mcap_usd or '-':>16} ({currency})"
            )

            if not opts['dry_run']:
                self._save(company, shares, mcap_usd, price)
            ok += 1
            time.sleep(opts['delay'])

        self.stdout.write(self.style.SUCCESS(
            f"\nDone. updated={ok} skipped_no_symbol={skipped} no_data={failed}"
        ))
        if opts['dry_run']:
            self.stdout.write(self.style.NOTICE("Dry run — nothing written."))

    # ------------------------------------------------------------------

    # Counts these sources wrote are not replaced by Yahoo's: the exchange's
    # figure and a hand correction both outrank it (Strikepoint, 2026-10-14:
    # Yahoo 102M, the exchange 7.2M, the truth in between for a week).
    PROTECTED_SOURCES = ('tmx', 'admin')

    @classmethod
    def _save(cls, company, shares, mcap_usd, price):
        fields = []
        protected = company.shares_outstanding_source in cls.PROTECTED_SOURCES
        if protected:
            # Yahoo's cap is its count x its price; with its count refused
            # the cap would disagree with the count on file. The daily
            # price save computes the cap from the stored count instead.
            mcap_usd = None
        if shares and not protected:
            company.shares_outstanding = int(shares)
            company.shares_outstanding_source = 'yahoo'
            company.shares_outstanding_as_of = today_et()
            fields += ['shares_outstanding', 'shares_outstanding_source', 'shares_outstanding_as_of']
        if mcap_usd:
            try:
                company.market_cap_usd = Decimal(mcap_usd)
                fields.append('market_cap_usd')
            except (InvalidOperation, TypeError):
                pass
        if price:
            company.current_price = Decimal(str(round(float(price), 4)))
            fields.append('current_price')
        if fields:
            company.save(update_fields=fields)

        # Stamp the most recent price bar too — peer_comparison and the
        # screeners read market cap off MarketData, and every row was null.
        if mcap_usd:
            latest = MarketData.objects.filter(company=company).order_by('-date').first()
            if latest and latest.market_cap_usd is None:
                latest.market_cap_usd = Decimal(mcap_usd)
                latest.save(update_fields=['market_cap_usd'])
