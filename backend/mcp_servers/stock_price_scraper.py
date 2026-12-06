"""
Stock Price Scraper
Fetches daily closing prices and volume for all companies in the database.
Primary source: Stockwatch.com
Designed to run after market close (4:30 PM ET weekdays).
"""

import re
import time
import requests
from bs4 import BeautifulSoup
from typing import Dict, List, Optional
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
import decimal
from decimal import Decimal
from django.conf import settings
from django.utils import timezone
import logging

from core.trading_calendar import PRICE_JUMP_RATIO, is_trading_day, today_et

logger = logging.getLogger(__name__)

# One price fetch at a time. The 4:30 PM task's retries can still be running
# when the 6 PM index retry asks for a second fetch, and two scrapers writing
# the same rows raced each other on the plausibility check.
PRICE_FETCH_LOCK = 'stock-price-fetch-lock'
PRICE_FETCH_LOCK_TTL = 900   # over fetch_stock_prices_task's 600 s time limit

_MONTHS = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
_LAST_TRADE_TIME_RE = re.compile(r'^\d{1,2}:\d{2}(?::\d{2})?$')
_LAST_TRADE_MONTH_RE = re.compile(r'^([A-Za-z]{3})[A-Za-z]*\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?$')
_LAST_TRADE_ISO_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$')


def parse_last_trade(text: str, today: date) -> Optional[date]:
    """
    The calendar day of Stockwatch's `Last Tr` cell, or None when the text
    is not a shape the quote page has been seen to use.

    Shapes verified on captured pages (core/tests_fix_h.py,
    core/tests_decide_k3.py): a time of day ('14:30:24') when the last
    trade is in the session being fetched, so it is `today`; a month and
    day with no year ('Sep 28', 'May 07') for a trade on an earlier day,
    and for the fetch day itself once the session is over, read as the
    most recent such date on or before `today` ('Dec 30' read on January
    2 is last year's). Also read, should the page ever show them: an ISO
    date with or without a time, and a month-day followed by a year.
    Anything else is None and the caller stamps the fetch date.
    """
    text = (text or '').strip()
    if not text:
        return None
    if _LAST_TRADE_TIME_RE.match(text):
        return today
    m = _LAST_TRADE_ISO_RE.match(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _LAST_TRADE_MONTH_RE.match(text)
    if not m:
        return None
    month = _MONTHS.get(m.group(1).lower())
    if month is None:
        return None
    day = int(m.group(2))
    if m.group(3):
        try:
            return date(int(m.group(3)), month, day)
        except ValueError:
            return None
    for year in (today.year, today.year - 1):
        try:
            candidate = date(year, month, day)
        except ValueError:       # Feb 29 in a year without one
            continue
        if candidate <= today:
            return candidate
    return None


class StockPriceScraper:
    """
    Scrapes daily stock prices for all companies using Stockwatch.com.
    Falls back to Yahoo Finance (the only source for ASX, AIM and US
    listings), then Alpha Vantage, if Stockwatch fails.
    """

    # Exchanges we will let Alpha Vantage answer for, and the suffix it wants.
    # Anything absent gets no Alpha Vantage call — see fetch_quote_alpha_vantage.
    #
    # This list is short on purpose. In the 2026-08-28 audit every wrong price
    # in the database came from Alpha Vantage and none from Stockwatch, and the
    # failures were not confined to unmapped exchanges: NFG and GLDC are TSXV
    # and were correctly suffixed '.V', yet came back as an $80 and a $12 USD
    # listing. CSE is excluded because '.CN' is likewise not honoured — that is
    # how Rocky Shore Gold returned ResMed at $219.53.
    #
    # ASX and AIM are deliberately excluded rather than given plausible-looking
    # suffixes. Their companies hold little or no price history, so
    # _is_plausible() has no baseline to judge a first quote against, and a
    # wrong one would become the baseline. No data beats another company's data.
    ALPHA_VANTAGE_SUFFIXES = {
        'tsx': '.TO',
        'tsxv': '.V',
    }

    # Exchanges Yahoo's chart endpoint answers for, and the suffix it wants.
    # US venues take the bare symbol, which on Yahoo means the US-listed
    # security of that name, so a Canadian ticker never goes bare. OTC and
    # 'other' are left out: the venue is not known, so neither is the suffix.
    YAHOO_SUFFIXES = {
        'tsx': '.TO',
        'tsxv': '.V',
        'cse': '.CN',
        'asx': '.AX',
        'aim': '.L',
        'nyse': '',
        'nyse_american': '',
        'nasdaq': '',
    }
    CANADIAN_EXCHANGES = ('tsx', 'tsxv', 'cse')
    # Yahoo answers a burst with 429s. A Stockwatch outage would otherwise
    # send one request per company back to back; this spaces them.
    YAHOO_MIN_INTERVAL = 0.25
    YAHOO_TIMEOUT = 10
    YAHOO_BACKOFF = 300          # seconds the breaker stays open after two 429s

    # A quote this far from our last stored close is treated as a different
    # instrument rather than a real move. Juniors are volatile, so the band is
    # wide; the collisions we saw were 26x to 1,514x.
    MAX_PRICE_RATIO = float(PRICE_JUMP_RATIO)   # the index freezes a name on the same band

    # A per-venue volume row is a bad print, and is left out of the day's
    # volume, when it is more than BAD_PRINT_RATIO times a reference the bad
    # rows cannot inflate — the listing exchange's own row, or when the page
    # has none the median of the other venue rows — AND more than
    # BAD_PRINT_MIN_SHARES (finding 8, review 3 B4; see _all_venue_volume).
    # From Stockwatch pages captured 2026-09-28/29: the bad prints, all on
    # Alpha, were 300-400 million shares and stood 82x (K), 89x (ABX) and
    # 4,900x (ASM) their TSX rows; the highest genuine row over 10K shares
    # was NCAU's Omega at 6.7x its TSX-V row (60.0K against 9.0K), and AXO's
    # MatchNOW stood 7.5x (1.5K against 0.2K). 10x sits between the two.
    # On thin juniors one ATS can carry the only trade of the morning (QZM:
    # 2.0K on Omega, nothing on the TSX-V), infinitely more than the listing
    # row and still real; the share floor keeps those, and with the listing
    # row at zero it also stands in as the reference, so a row is left out
    # only above ten times it. The floor was 1M until review 3, which let a
    # 900K phantom stand on a stock trading 20K; 100K still sits 3,000x
    # under the smallest bad print seen.
    # Known limit: a genuine ATS row over 100K shares on a day the listing
    # exchange trades under a tenth of it (a 2M block crossed on Alpha
    # against 150K on the TSX-V) is taken for a bad print, and that day's
    # volume is understated. None of the 86 pages had one, and trade count
    # cannot tell them apart: ABX's Alpha print averaged 291K shares a
    # trade, and a real block is a single trade.
    BAD_PRINT_RATIO = 10
    BAD_PRINT_MIN_SHARES = 100_000

    def __init__(self):
        self.alpha_vantage_key = getattr(settings, 'ALPHA_VANTAGE_API_KEY', None)
        self.alpha_vantage_url = "https://www.alphavantage.co/query"
        self.stockwatch_url = "https://www.stockwatch.com/Quote/Detail"
        self.yahoo_chart_url = "https://query1.finance.yahoo.com/v8/finance/chart"
        self._yahoo_last_request = 0.0
        self._yahoo_throttled_until = 0.0
        self._yahoo_failures = 0
        self._fx = {}
        # (kind, detail) of the last Stockwatch miss, for the stale-price alarm.
        self.last_problem = None
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })

    def _get_stockwatch_exchange_prefix(self, exchange: str) -> str:
        """
        Get the Stockwatch exchange prefix for a given exchange.
        Stockwatch uses: V: for TSX-V, T: for TSX, C: for CSE
        """
        exchange_map = {
            'tsxv': 'V',
            'tsx': 'T',
            'cse': 'C',
        }
        return exchange_map.get(exchange.lower(), 'V')

    def _parse_price(self, text: str) -> Optional[Decimal]:
        """Parse price string to Decimal, handling various formats"""
        if not text:
            return None
        try:
            # Remove currency symbols, commas, and whitespace
            cleaned = re.sub(r'[$,\s]', '', text.strip())
            if cleaned and cleaned != '-':
                return Decimal(cleaned)
        except (ValueError, decimal.InvalidOperation) as e:
            logger.debug(f"Failed to parse price '{text}': {e}")
        return None

    def _parse_volume(self, text: str) -> int:
        """Parse volume string (often in thousands on Stockwatch)"""
        if not text:
            return 0
        try:
            cleaned = re.sub(r'[,\s]', '', text.strip())
            if cleaned and cleaned != '-':
                # Stockwatch shows volume in thousands
                value = float(cleaned)
                # Rounded, not truncated: int() read 32.3K as 32,299 shares
                # (float error; 1 in 200 values to 0.1K), and taking a bad print
                # out of the consolidated figure (_all_venue_volume) carried it.
                return int(round(value * 1000))  # Convert to actual shares
        except (ValueError, TypeError) as e:
            logger.debug(f"Failed to parse volume '{text}': {e}")
        return 0

    def fetch_quote_stockwatch(self, ticker: str, exchange: str) -> Optional[Dict]:
        """
        Fetch stock quote from Stockwatch.com
        URL format: https://www.stockwatch.com/Quote/Detail?V:TICKER

        The table is read by its header row; see _parse_quote_table.
        """
        self.last_problem = None
        try:
            # Format the URL with exchange prefix
            exchange_prefix = self._get_stockwatch_exchange_prefix(exchange)
            url = f"{self.stockwatch_url}?{exchange_prefix}:{ticker.upper()}"

            response = self.session.get(url, timeout=15)
            response.raise_for_status()

            soup = BeautifulSoup(response.text, 'html.parser')

            # Find the quote table
            quote_table = soup.find('table', class_='Quote')
            if not quote_table:
                logger.warning(f"No Quote table found for {ticker}")
                return None

            return self._parse_quote_table(quote_table, ticker, exchange_prefix)

        except Exception as e:
            logger.error(f"Error fetching Stockwatch quote for {ticker}: {e}")
            return None

    @staticmethod
    def _quote_letter(consolidated) -> str:
        """The listing exchange's letter as the quote names it ('ABX - T'), or ''."""
        sym = consolidated.find('td')
        if sym is not None:
            m = re.match(r'\s*\S+\s*-\s*([A-Z])\b', sym.get_text(' ', strip=True))
            if m:
                return m.group(1)
        return ''

    @staticmethod
    def _listing_row(rows, consolidated, exchange_letter: str = ''):
        """
        The per-venue row of the company's own listing exchange, or None.

        Under the consolidated row Stockwatch lists one row per venue (class
        'atsrowC<SYM>-<venue letter>', first cell 'TSX - T', 'TSX-V - V',
        'CSE - C', 'Alpha - A', 'Omega - O', ...). The listing letter is read
        from the consolidated row's symbol cell ('ABX - T'), falling back to
        the exchange the company is stored under.
        """
        letter = StockPriceScraper._quote_letter(consolidated) or (exchange_letter or '').upper()
        if not letter:
            return None
        for row in rows:
            if row is consolidated or row.find('th') or not row.find('td'):
                continue
            classes = row.get('class') or []
            if any(c.startswith('atsrow') and c.endswith(f'-{letter}') for c in classes):
                return row
            first = row.find('td', class_='syma')
            if first is not None and re.search(rf'-\s*{letter}$', first.get_text(' ', strip=True)):
                return row
        return None

    @classmethod
    def _all_venue_volume(cls, total: int, venues, listing_volume: Optional[int], ticker: str = '') -> int:
        """
        The day's volume on every venue, less any venue row that can only be
        a bad print (finding 8).

        total is the consolidated row's volume, venues the (name, shares) of
        each per-venue row other than the listing exchange's, listing_volume
        the listing row's shares, or None when there is no listing row.

        Reading the listing row alone (b149) kept out Alpha's 300,173.9K ABX
        print on 2026-09-28 but also every genuine ATS trade: RPX's TSX-V row
        held 397.5K of the 1,263.0K it traded that day, OCG's TSX row 597.5K
        of 1,625.3K. The consolidated figure equalled the sum of the venue
        rows on all 84 pages with venue rows captured 2026-09-28/29, so
        taking the bad rows out of it leaves every genuine trade.

        Each non-listing row is judged against a reference a bad row cannot
        inflate: the listing row (present on all 86 pages), or without one
        the median of the other venue rows. Review 2 judged a row against
        every other row put together, so a second phantom hid the first
        (TSX 3,380K + Alpha 300,000K + Omega 300,000K kept both, each about
        1x "the rest"), and its 1M floor let a 900K phantom stand on a stock
        trading 20K. The listing row is never a candidate, being the one
        b149 already trusted for the whole day's volume, and a lone venue
        row with no listing row has nothing to be judged against. A listing
        row of zero (the exchange has not traded yet) gives no ratio, so
        the share floor stands in as the reference: rows up to ten times
        the floor are kept, as review 2 kept them.

        Falls back to the listing row's volume when the table cannot be read
        as a total and its parts: no consolidated volume, or venue rows that
        add up to more than it. With no listing row either, the consolidated
        figure stands, as it did before.
        """
        parts = sum(shares for _, shares in venues) + (listing_volume or 0)
        # Each figure is shown to 0.1K, so the parts may overshoot by rounding.
        slack = 100 * (len(venues) + 2)
        if total <= 0 or parts > total + slack:
            if listing_volume is None:
                return max(total, 0)
            if parts > 0:
                logger.info(f"Stockwatch {ticker}: consolidated volume {total} does not cover "
                            f"its venue rows ({parts}); using the listing row's")
            return listing_volume
        volume = total
        for i, (name, shares) in enumerate(venues):
            if shares <= cls.BAD_PRINT_MIN_SHARES:
                continue
            if listing_volume:
                reference, against = listing_volume, 'the listing row'
            elif listing_volume is not None:
                # The listing exchange has not traded yet (QZM at 09:30). A
                # reference of zero would take out every row over the floor,
                # genuine or not, so the floor stands in for it: a row is left
                # out above ten times the floor, which is review 2's 1M.
                reference, against = cls.BAD_PRINT_MIN_SHARES, 'the share floor (the listing row is empty)'
            elif total > parts:
                # No listing row on the page, but the consolidated figure
                # exceeds the venue rows: the difference is what traded off
                # them, the missing listing row's own volume as a rule, and a
                # bad print cannot inflate it. It also judges a lone venue row.
                reference = total - parts
                against = f'the volume off the venue rows ({reference:,})'
            else:
                # The median of the other rows: one phantom among them moves
                # it by one rank, where the sum would carry the whole print.
                others = sorted(s for j, (_, s) in enumerate(venues) if j != i)
                if not others:
                    continue
                mid = len(others) // 2
                reference = others[mid] if len(others) % 2 else (others[mid - 1] + others[mid]) / 2
                against = f'the median venue row ({reference:,.0f})'
            if shares > cls.BAD_PRINT_RATIO * reference:
                logger.warning(f"Stockwatch {ticker}: leaving out {name}'s {shares:,} shares, "
                               f"{shares / max(reference, 1):,.1f}x {against}")
                volume -= shares
        # A dropped row can overshoot the total only by rounding.
        return max(volume, 0)

    def _parse_quote_table(self, quote_table, ticker: str, exchange_letter: str = '') -> Optional[Dict]:
        """
        Read Stockwatch's quote table by its header row. As served on
        2026-09-28 the header is

            Sym-X | Bid - Ask (colspan 5) | Last | Chg | %Ch | Vol | $Vol |
            #Tr | Open-Hi-Lo | Year Hi-Lo | Last Tr | News | Delay

        the five Bid - Ask cells being bid size, bid, '·', ask, ask size, and
        the first data row is the quote consolidated across venues. Sizes and
        volume are in thousands.

        The positional parse this replaced took the ask SIZE for the day's
        volume: RPX stored 6,000 shares on a day Stockwatch showed 506,900
        traded, and every Stockwatch volume stored before this is an ask size.
        Its price rule could also take the ask size for the close whenever the
        size happened to sit within 10% of the ask.

        Requires a two-sided quote (the '·' between bid and ask), as the old
        parse did. A symbol Stockwatch marks DEFUNCT, or one left with only a
        stale last trade (Urano's UE: no bid or ask, last trade May 07), still
        carries a Last price, and storing it would mint a fresh row every day
        at a months-old price.

        Last, change and open-high-low come from the listing exchange's own
        row (see _listing_row), and from the consolidated row only when that
        row is missing or has no last price (b149). The last price can differ
        between them: on 2026-09-28 RPX's consolidated last read 0.185 and its
        TSX-V last 0.195.

        Volume is every venue's, less a venue row that can only be a bad print
        (finding 8, _all_venue_volume). On 2026-09-28 Alpha reported
        300,173.9K ABX shares and 300,205.5K K shares, so the consolidated
        rows read 305,390.4K and 306,344.5K against 3,379.6K and 3,641.2K on
        the TSX, about 90x; b149 took the listing row's volume to shut that
        out, which also dropped the ATS volume juniors genuinely trade (RPX:
        397.5K of 1,263.0K on the TSX-V).
        """
        rows = quote_table.find_all('tr')
        header = next((r for r in rows if r.find('th')), None)
        data_row = next((r for r in rows if r.find('td')), None)
        if header is None or data_row is None:
            logger.warning(f"Stockwatch quote table for {ticker} has no header or data row")
            return None

        def columns(row, tag):
            """[(first column, cell)] honouring colspan."""
            out, pos = [], 0
            for cell in row.find_all(tag):
                out.append((pos, cell))
                try:
                    pos += max(1, int(cell.get('colspan', 1)))
                except (TypeError, ValueError):
                    pos += 1
            return out

        header_pos = {cell.get_text(strip=True): pos for pos, cell in columns(header, 'th')}
        cells = dict(columns(data_row, 'td'))
        texts = [cell.get_text(strip=True) for cell in cells.values()]

        if 'DEFUNCT' in texts:
            self.last_problem = ('defunct', 'Stockwatch marks the symbol DEFUNCT')
            logger.warning(f"Stockwatch marks {ticker} DEFUNCT")
            return None
        if '·' not in texts:
            self.last_problem = ('no_quote', 'no bid/ask on Stockwatch')
            logger.warning(f"Could not parse price for {ticker}: no two-sided quote")
            return None

        listing = self._listing_row(rows, data_row, exchange_letter)
        if listing is not None:
            listing_cells = dict(columns(listing, 'td'))
            last = listing_cells.get(header_pos.get('Last', -1))
            listing_close = self._parse_price(last.get_text(strip=True)) if last is not None else None
            if listing_close is not None and listing_close > 0:
                cells = listing_cells
            else:
                logger.info(f"Stockwatch {ticker}: listing row has no last price; "
                            f"using the consolidated row")
        else:
            logger.info(f"Stockwatch {ticker}: no listing-exchange row; using the consolidated row")

        def cell(name, sep=''):
            c = cells.get(header_pos.get(name, -1))
            return c.get_text(sep, strip=True) if c is not None else ''

        close = self._parse_price(cell('Last'))
        if close is None or close <= 0:
            self.last_problem = ('no_quote', 'no last price on Stockwatch')
            logger.warning(f"Could not parse price for {ticker}")
            return None

        def shares(row):
            c = dict(columns(row, 'td')).get(header_pos.get('Vol', -1))
            return self._parse_volume(c.get_text(strip=True)) if c is not None else 0

        # Per-venue rows are recognised as _listing_row recognises them.
        venues = [(r.find('td').get_text(' ', strip=True), shares(r)) for r in rows
                  if r is not data_row and r is not listing and not r.find('th') and r.find('td')
                  and (any(c.startswith('atsrow') for c in (r.get('class') or []))
                       or r.find('td', class_='syma') is not None)]
        if listing is None and not self._quote_letter(data_row):
            # The letter came only from where the company is stored, if at all,
            # so the listing exchange's own row may be among the venue rows and
            # a stock trading mostly there (over 1M shares, 10x the ATSs) would
            # lose its main volume as a bad print. Keep the consolidated figure,
            # as before b149. When the quote names its exchange ('ABX - T') and
            # no row matches, that row is simply not on the page and the rest
            # can be judged. All 86 pages captured 2026-09-28/29 named it.
            volume = shares(data_row)
        else:
            volume = self._all_venue_volume(shares(data_row), venues,
                                            shares(listing) if listing is not None else None, ticker)

        # The day of the last trade, from the row the close was taken from.
        # `date` stays the fetch day; save_price writes a row only when the
        # two agree (a name that did not trade today gets no row today).
        today = today_et()
        last_trade = cell('Last Tr')
        trade_date = parse_last_trade(last_trade, today)
        if trade_date is None and last_trade:
            logger.info(f"Stockwatch {ticker}: Last Tr {last_trade!r} not read as a date; "
                        f"the row is stamped with the fetch day")
        quote_data = {
            'ticker': ticker,
            'close': close,
            'open': None,
            'high': None,
            'low': None,
            'volume': volume,
            'change': self._parse_price(cell('Chg')) or Decimal('0'),
            'change_percent': self._parse_price(cell('%Ch')) or Decimal('0'),
            'last_trade': last_trade,
            'trade_date': trade_date.isoformat() if trade_date else None,
            'date': today.strftime('%Y-%m-%d'),
            'source': 'Stockwatch',
        }
        ohl = [self._parse_price(p) for p in cell('Open-Hi-Lo', ' ').split()]
        if len(ohl) == 3 and all(v is not None for v in ohl):
            quote_data['open'], quote_data['high'], quote_data['low'] = ohl
        return quote_data

    def fetch_quote_alpha_vantage(self, ticker: str, exchange: str) -> Optional[Dict]:
        """
        Fallback: Fetch real-time quote from Alpha Vantage.
        """
        if not self.alpha_vantage_key:
            return None

        # Alpha Vantage resolves an unknown symbol to whatever US listing shares
        # the letters, so a bare ticker silently returns a different company.
        # That is how Rocky Shore Gold (CSE:RSG, $0.145 CAD) came back as
        # ResMed at $219.53 USD, Waratah Minerals (ASX:WTM, ~A$0.30) as White
        # Mountains Insurance at $2,114.80, and Jindalee Lithium (ASX:JLL) as
        # Jones Lang LaSalle at $384.31. Refuse to guess: an exchange we have
        # no suffix for gets no Alpha Vantage call at all.
        suffix = self.ALPHA_VANTAGE_SUFFIXES.get((exchange or '').lower())
        if suffix is None:
            logger.debug(
                "No Alpha Vantage suffix for exchange %r; skipping %s rather "
                "than querying the bare symbol", exchange, ticker
            )
            return None

        try:
            api_ticker = f"{ticker.upper()}{suffix}"

            params = {
                "function": "GLOBAL_QUOTE",
                "symbol": api_ticker,
                "apikey": self.alpha_vantage_key
            }

            response = requests.get(self.alpha_vantage_url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()

            if "Error Message" in data or "Note" in data:
                return None

            quote = data.get("Global Quote", {})
            if not quote:
                return None

            return {
                'ticker': ticker,
                'open': Decimal(quote.get("02. open", "0")) if quote.get("02. open") else None,
                'high': Decimal(quote.get("03. high", "0")) if quote.get("03. high") else None,
                'low': Decimal(quote.get("04. low", "0")) if quote.get("04. low") else None,
                'close': Decimal(quote.get("05. price", "0")),
                'volume': int(quote.get("06. volume", "0")),
                'date': quote.get("07. latest trading day", today_et().strftime('%Y-%m-%d')),
                'change': Decimal(quote.get("09. change", "0")),
                'change_percent': Decimal(quote.get("10. change percent", "0%").rstrip("%")),
                'source': 'Alpha Vantage'
            }

        except Exception as e:
            logger.error(f"Error fetching Alpha Vantage quote for {ticker}: {e}")
            return None

    def yahoo_symbol(self, ticker: str, exchange: str) -> Optional[str]:
        """The Yahoo symbol for a listing, or None for an exchange with no suffix."""
        suffix = self.YAHOO_SUFFIXES.get((exchange or '').lower())
        if suffix is None or not ticker:
            return None
        ticker = ticker.strip().upper()
        # Some tickers are stored with the suffix already ("ABA.V").
        return ticker if '.' in ticker else f"{ticker}{suffix}"

    def fetch_yahoo_bars(self, ticker: str, exchange: str, range_: str = '5d') -> List[Dict]:
        """
        Daily bars from Yahoo's chart endpoint, oldest first.

        Each bar is a quote dict in the shape save_price takes (ticker, date,
        open/high/low/close, volume, currency, source) with the change fields
        zero; save_price derives the change from the stored history. A bar
        with no close (a holiday row, a halt) is dropped. The bar's date is
        the exchange's own calendar day, not the droplet's: an ASX close is
        stamped in Sydney, a NYSE one in New York. Returns [] for an unknown
        symbol, an exchange Yahoo is not asked for, or a transport error.
        """
        symbol = self.yahoo_symbol(ticker, exchange)
        if not symbol:
            return []
        try:
            response = self._yahoo_get(symbol, range_)
            if response is None or response.status_code == 429:
                return []
            if response.status_code == 404:
                logger.warning(f"Yahoo has no data for {symbol}")
                return []
            response.raise_for_status()
            payload = response.json()
            result = (payload.get('chart') or {}).get('result') or []
            if not result:
                logger.warning(f"Yahoo returned no result for {symbol}: "
                               f"{(payload.get('chart') or {}).get('error')}")
                return []
            result = result[0]
            meta = result.get('meta') or {}
            tz = ZoneInfo(meta.get('exchangeTimezoneName') or 'America/Toronto')
            currency = (meta.get('currency') or '').upper()[:3] or None
            stamps = result.get('timestamp') or []
            quote = ((result.get('indicators') or {}).get('quote') or [{}])[0]
        except Exception as e:
            logger.error(f"Error fetching Yahoo bars for {symbol}: {e}")
            return []

        def cell(key, i):
            series = quote.get(key) or []
            return series[i] if i < len(series) else None

        bars = {}
        for i, stamp in enumerate(stamps):
            close = cell('close', i)
            if close is None or close <= 0:
                continue
            day = datetime.fromtimestamp(stamp, tz).date()
            dec = lambda v: Decimal(str(round(v, 4))) if v is not None else None
            bars[day] = {
                'ticker': ticker.upper(),
                'date': day.isoformat(),
                'open': dec(cell('open', i)),
                'high': dec(cell('high', i)),
                'low': dec(cell('low', i)),
                'close': dec(close),
                'volume': int(cell('volume', i) or 0),
                'change': Decimal('0'),
                'change_percent': Decimal('0'),
                'currency': currency,
                'source': 'Yahoo',
            }
        return [bars[d] for d in sorted(bars)]

    def _yahoo_get(self, symbol: str, range_: str):
        """
        One chart request, spaced from the last and retried once on 429.

        A second 429 trips a run-level breaker: for YAHOO_BACKOFF seconds
        every further request returns None without going out, because a
        run that keeps asking a throttling host pays a 429, a 2 s sleep and
        a second 429 per company and the 600 s task limit kills it mid-batch.
        """
        if time.monotonic() < self._yahoo_throttled_until:
            logger.debug(f"Yahoo breaker open; not asking for {symbol}")
            return None
        try:
            response = self._yahoo_request(symbol, range_)
            if response.status_code == 429:
                logger.warning(f"Yahoo throttled the request for {symbol}; retrying once")
                time.sleep(2)
                response = self._yahoo_request(symbol, range_)
                if response.status_code == 429:
                    self._open_breaker(f"throttling us (429 twice for {symbol})")
        except requests.RequestException as e:
            # A timeout costs YAHOO_TIMEOUT seconds a company; two in a row
            # is an outage, not a blip, and the run stops asking.
            self._yahoo_failures += 1
            logger.warning(f"Yahoo request for {symbol} failed: {e}")
            if self._yahoo_failures >= 2:
                self._open_breaker(f"unreachable ({self._yahoo_failures} failures in a row, last {symbol})")
            return None
        self._yahoo_failures = 0
        return response

    def _open_breaker(self, why: str):
        self._yahoo_throttled_until = time.monotonic() + self.YAHOO_BACKOFF
        logger.error(f"Yahoo is {why}; no Yahoo requests for {self.YAHOO_BACKOFF:.0f} s")

    def fx_to_usd(self, currency: str) -> Optional[Decimal]:
        """
        Rate from `currency` to USD from Yahoo's FX pairs, fetched once per
        scraper (one run) and remembered; None when it cannot be had, in
        which case the market cap is left unset rather than guessed.
        """
        currency = (currency or '').upper()
        if currency == 'USD':
            return Decimal('1')
        if currency in self._fx:
            return self._fx[currency]
        rate = None
        try:
            response = self._yahoo_get(f"{currency}USD=X", '1d')
            if response is not None and response.status_code == 200:
                meta = response.json()['chart']['result'][0]['meta']
                rate = Decimal(str(meta['regularMarketPrice']))
        except Exception as e:
            logger.warning(f"No FX rate for {currency}: {e}")
        self._fx[currency] = rate
        return rate

    def _yahoo_request(self, symbol: str, range_: str):
        wait = self._yahoo_last_request + self.YAHOO_MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        response = self.session.get(
            f"{self.yahoo_chart_url}/{symbol}",
            params={'range': range_, 'interval': '1d'},
            timeout=self.YAHOO_TIMEOUT,
        )
        self._yahoo_last_request = time.monotonic()
        return response

    def fetch_quote_yahoo(self, ticker: str, exchange: str) -> Optional[Dict]:
        """The latest daily bar from Yahoo, or None."""
        bars = self.fetch_yahoo_bars(ticker, exchange, range_='5d')
        return bars[-1] if bars else None

    @staticmethod
    def _is_todays_session(quote: Dict) -> bool:
        """Today's bar with trades in it, which is all a fallback may answer with."""
        return quote.get('date') == today_et().isoformat() and bool(quote.get('volume'))

    def fetch_company_price(self, company) -> Optional[Dict]:
        """
        Fetch price for a single company, trying multiple sources.
        Canadian listings: Stockwatch -> Yahoo -> Alpha Vantage.
        Everything else: Yahoo -> Alpha Vantage. Alpha Vantage's free key
        allows 25 calls a day and knows only TSX/TSX-V suffixes, so it is
        the last resort rather than the fallback it was built as.

        Two refusals keep a fallback from undoing what Stockwatch does for
        a Canadian listing. Stockwatch's DEFUNCT and no-bid/ask misses are
        a verdict on the listing, recorded for the stale-price alarm; the
        fallbacks carry the last close forward (Yahoo as a zero-volume bar
        every day, Alpha Vantage with a months-old "latest trading day"),
        so answering from them would mint a row at a months-old price and
        clear the alarm (the Urano UE case the no-quote guard exists for).
        No verdict, no fallback. And a fallback bar dated before today is
        yesterday's session, which Stockwatch already stored exactly;
        saving it would overwrite that row with a rounded close and
        venue-only volume. Only today's bar with trades in it is taken.
        """
        if not company.ticker_symbol:
            return None

        ticker = company.ticker_symbol.upper()
        exchange = company.exchange or 'tsxv'
        canadian = exchange in self.CANADIAN_EXCHANGES

        # For Canadian exchanges, try Stockwatch first
        if canadian:
            quote = self.fetch_quote_stockwatch(ticker, exchange)
            if quote and self._is_plausible(company, quote):
                clear_price_problem(company.id)
                return quote
            if self.last_problem:
                record_price_problem(company.id, *self.last_problem)
                if self.last_problem[0] in ('defunct', 'no_quote'):
                    return None

        for fetch in (self.fetch_quote_yahoo, self.fetch_quote_alpha_vantage):
            quote = fetch(ticker, exchange)
            if not quote:
                continue
            if canadian and not self._is_todays_session(quote):
                logger.info(
                    "%s bar for %s is dated %s with volume %s; not today's "
                    "session, so no fallback", quote.get('source'), ticker,
                    quote.get('date'), quote.get('volume'))
                continue
            if not canadian and not quote.get('volume'):
                # Yahoo repeats a halted name's last close as a zero-volume
                # bar every day. Storing it would hide the halt from the
                # stale-price alarm; recorded instead, as Stockwatch's
                # no-bid/ask verdict is for a Canadian listing.
                record_price_problem(company.id, 'no_quote',
                                     f"no trades in {quote.get('source')}'s latest bar ({quote.get('date')})")
                continue
            if self._is_plausible(company, quote):
                clear_price_problem(company.id)
                return quote

        return None

    def _is_plausible(self, company, quote: Dict) -> bool:
        """
        Reject a quote that cannot belong to this company.

        A symbol collision does not look like an error — it looks like a
        perfectly well-formed quote for the wrong business, and it flows
        straight into the database and out to the ticker. The only cheap tell
        is magnitude: a junior at $0.145 does not print $219.53. Comparing
        against our own last stored close catches that without needing to know
        anything about the other listing.

        Returns True when there is no history to compare against, so a
        company's first ever quote is never blocked.
        """
        from core.models import StockPrice

        close = quote.get('close')
        if close is None:
            return False
        try:
            close = float(close)
        except (TypeError, ValueError):
            return False
        if close <= 0:
            return False

        previous = (
            StockPrice.objects
            .filter(company=company)
            .order_by('-date')
            .values_list('close_price', flat=True)
            .first()
        )
        if not previous or float(previous) <= 0:
            return True

        previous = float(previous)
        ratio = close / previous
        if ratio > self.MAX_PRICE_RATIO or ratio < 1 / self.MAX_PRICE_RATIO:
            logger.warning(
                "Rejecting %s quote for %s (%s): %s vs last stored %s — %.0fx "
                "apart, almost certainly a different listing",
                quote.get('source', 'unknown'), company.ticker_symbol,
                company.exchange, close, previous,
                ratio if ratio > 1 else 1 / ratio,
            )
            # A real share consolidation beyond 5x is rejected the same way,
            # every day, so the price freezes (CopperEx: 0.55 against a stored
            # 0.055 from 2026-09-17 on). Recorded for the stale-price alarm,
            # which reports the ratio so the history can be split-adjusted.
            record_price_problem(
                company.id, 'rejected',
                f"{quote.get('source', 'unknown')} quote {close:g} is "
                f"{ratio:.2f}x the last stored close {previous:g}",
            )
            return False

        return True

    @classmethod
    def price_row_fields(cls, company, quote: Dict, prev_close) -> tuple:
        """
        The (StockPrice, MarketData) column values for one day's quote.

        Shared by save_price and the history backfill so the two write the
        same row: the change columns from `prev_close` (the day before's
        close, None for the first day), the quote's own currency when the
        source states it (Yahoo does: AUD on the ASX) else by exchange, and
        MarketData's non-null OHLC filled from the close when the source has
        no open/high/low.
        """
        close = Decimal(str(quote['close']))
        if prev_close and prev_close > 0:
            prev_close = Decimal(str(prev_close))
            change_amount = (close - prev_close).quantize(Decimal('0.0001'))
            change_percent = ((close - prev_close) / prev_close * Decimal('100')).quantize(Decimal('0.01'))
        else:
            change_amount = change_percent = Decimal('0')
        currency = quote.get('currency') or (
            'CAD' if company.exchange in cls.CANADIAN_EXCHANGES else 'USD'
        )
        common = {
            'close_price': close,
            'volume': quote.get('volume', 0),
            'change_amount': change_amount,
            'change_percent': change_percent,
            'currency': currency,
            'source': quote.get('source', 'Unknown'),
        }
        stock = dict(common, open_price=quote.get('open'), high_price=quote.get('high'),
                     low_price=quote.get('low'))
        market = dict(common, open_price=quote.get('open') or close,
                      high_price=quote.get('high') or close,
                      low_price=quote.get('low') or close)
        return stock, market

    def _market_cap_usd(self, company, stock_fields: Dict) -> Optional[Decimal]:
        """shares x close x FX, when the share count and the rate are known."""
        if not company.shares_outstanding:
            return None
        rate = self.fx_to_usd(stock_fields['currency'])
        if not rate:
            return None
        return (stock_fields['close_price'] * company.shares_outstanding * rate).quantize(Decimal('0.01'))

    @staticmethod
    def _stamp_company(company, stock_fields: Dict, market_cap_usd: Optional[Decimal]) -> None:
        company.current_price = stock_fields['close_price']
        fields = ['current_price', 'updated_at']
        if market_cap_usd is not None:
            company.market_cap_usd = market_cap_usd
            fields.append('market_cap_usd')
        company.save(update_fields=fields)

    def save_price(self, company, quote: Dict) -> Optional[bool]:
        """
        Save price data to both StockPrice and MarketData models.
        This ensures data is accessible via both the scheduled task results
        and the AI assistant's financial tools.

        The row is dated `quote['date']`: the bar's own day for Yahoo and
        Alpha Vantage, the fetch day for Stockwatch. A Stockwatch quote
        also carries `trade_date`, the day of its last trade (since
        2026-10-31; review 3 C29), and the row is written only when that
        is the fetch day. A last trade before the fetch day means the name
        did not trade today: nothing is written and None is returned, so
        a thin name has a row on the days it traded and no copy of the
        last print on the days it did not (holidays, no-trade days and the
        index's continuity test are then right in the data). The past day
        is not written either: a row already stored for it is Stockwatch's
        own print for that session and is never overwritten, and the
        quote's volume and open-high-low are the fetch day's, not that
        day's, so a missing past day is the history backfill's to fill.
        A trade date after the fetch day or on a non-trading day cannot
        be right, and the fetch day is stamped as before, with a warning.

        Returns True when a row was written, None when the quote is live
        but there was nothing to write, False on an error.
        """
        from core.models import StockPrice, MarketData

        try:
            fetch_day = datetime.strptime(quote['date'], '%Y-%m-%d').date() if quote.get('date') else today_et()
            trade_date = fetch_day
            if quote.get('trade_date'):
                last = date.fromisoformat(quote['trade_date'])
                if last > fetch_day or not is_trading_day(last):
                    logger.warning(f"{company.ticker_symbol}: last trade {last} is after the fetch day "
                                   f"{fetch_day} or not a trading day; stamping {fetch_day}")
                elif last < fetch_day:
                    logger.info(f"{company.ticker_symbol}: no trade on {fetch_day} (last trade {last}, "
                                f"{quote.get('source')} last {quote['close']}); no row written")
                    record_price_quoted(company.id, last, fetch_day)
                    # No row, but the company's own figure still moves with
                    # the share count and FX (review 2026-10-31): the screener
                    # and the index admin read company.market_cap_usd.
                    stock_fields, _ = self.price_row_fields(company, quote, None)
                    self._stamp_company(company, stock_fields, self._market_cap_usd(company, stock_fields))
                    return None

            # Derive day-over-day change from our own previous stored close
            # rather than the scraper's fragile positional HTML parse (which
            # produced change_percent values unrelated to the close prices).
            prev = (
                StockPrice.objects
                .filter(company=company, date__lt=trade_date)
                .order_by('-date')
                .first()
            )
            prev_close = prev.close_price if prev else None
            stock_fields, market_fields = self.price_row_fields(company, quote, prev_close)

            # Create or update the StockPrice record
            price_obj, created = StockPrice.objects.update_or_create(
                company=company, date=trade_date, defaults=stock_fields,
            )

            # The day's market cap in USD, when the share count and the FX
            # rate are both known. The screeners and peer comparison read it
            # off the latest MarketData row, which every daily fetch used to
            # leave null; the company's own figure moves with it.
            market_cap_usd = self._market_cap_usd(company, stock_fields)
            if market_cap_usd is not None:
                market_fields['market_cap_usd'] = market_cap_usd

            # Also save to MarketData for AI assistant access
            MarketData.objects.update_or_create(
                company=company, date=trade_date, defaults=market_fields,
            )

            self._stamp_company(company, stock_fields, market_cap_usd)

            logger.info(f"{'Created' if created else 'Updated'} price for {company.ticker_symbol}: ${quote['close']}")
            return True

        except Exception as e:
            logger.error(f"Error saving price for {company.ticker_symbol}: {e}")
            return False

    def fetch_all_company_prices(self) -> Dict:
        """
        Fetch and save prices for all companies with ticker symbols.
        Returns summary of results.
        """
        from core.models import Company
        from core.trading_calendar import TSX_HOLIDAYS

        # Until 2026-10-31 Stockwatch rows were stamped with the fetch day,
        # so a fetch on an exchange holiday minted a full set of rows at the
        # previous close: 361 on Family Day 2026, 355 on Canada Day. The
        # rows now carry the last-trade day (save_price), which would refuse
        # them one by one; the guard stays so a holiday costs no requests.
        # Toronto's date, not the droplet's UTC one: from 8 PM ET a Friday
        # fetch would read as Saturday and refuse, and a Sunday one as
        # Monday and fetch.
        today = today_et()
        if today in TSX_HOLIDAYS or today.weekday() >= 5:
            logger.info(f"No price fetch on {today}: not a TSX trading day")
            return {
                'success': True, 'total_companies': 0, 'successful': 0, 'failed': 0,
                'skipped': 0, 'no_trade': 0, 'details': [], 'errors': [], 'holiday': today.isoformat(),
                'timestamp': timezone.now().isoformat(),
            }

        # Get all active companies with ticker symbols
        companies = Company.objects.filter(
            is_active=True,
            ticker_symbol__isnull=False
        ).exclude(ticker_symbol='')

        results = {
            'success': True,
            'total_companies': companies.count(),
            'successful': 0,
            'failed': 0,
            'skipped': 0,
            # Quoted two-sided on Stockwatch, last trade before today: live,
            # nothing to write (save_price).
            'no_trade': 0,
            'details': [],
            'errors': [],
            'timestamp': timezone.now().isoformat()
        }

        for company in companies:
            try:
                quote = self.fetch_company_price(company)

                if quote:
                    saved = self.save_price(company, quote)
                    if saved:
                        results['successful'] += 1
                        results['details'].append({
                            'ticker': company.ticker_symbol,
                            'price': float(quote['close']),
                            'source': quote.get('source')
                        })
                    elif saved is None:
                        results['no_trade'] += 1
                    else:
                        results['failed'] += 1
                        results['errors'].append(f"{company.ticker_symbol}: Failed to save")
                else:
                    results['skipped'] += 1
                    results['errors'].append(f"{company.ticker_symbol}: No quote data available")

            except Exception as e:
                results['failed'] += 1
                results['errors'].append(f"{company.ticker_symbol}: {str(e)}")

        results['success'] = results['failed'] == 0

        return results


def fetch_and_save_stock_prices() -> Dict:
    """
    Main function to fetch and save all stock prices.
    Call this from scheduled task.

    Returns {'locked': True, 'success': False, ...} without fetching when
    another fetch holds PRICE_FETCH_LOCK; the caller decides what that
    means for it (the index retry skips, the daily task returns).
    """
    from django.core.cache import cache
    if not cache.add(PRICE_FETCH_LOCK, timezone.now().isoformat(), PRICE_FETCH_LOCK_TTL):
        logger.warning('Price fetch skipped: another fetch has held the lock since %s', cache.get(PRICE_FETCH_LOCK))
        return {
            'success': False, 'locked': True, 'total_companies': 0, 'successful': 0, 'failed': 0,
            'skipped': 0, 'no_trade': 0, 'details': [], 'errors': ['another price fetch is running'],
            'timestamp': timezone.now().isoformat(),
        }
    try:
        scraper = StockPriceScraper()
        return scraper.fetch_all_company_prices()
    finally:
        cache.delete(PRICE_FETCH_LOCK)


# ---------------------------------------------------------------------------
# Feed-break detection
#
# A quote that never arrived was counted as 'skipped' and nothing else, so a
# dead feed served its last close for months. On 2026-09-28, 26 of 376 public
# companies had no close since 2026-09-18 or earlier: G2 Goldfields (acquired)
# since 08-06, Dolly Varden (merged) since 04-06, CopperEx frozen by a 10:1
# consolidation the plausibility check rejects; Portofino's rename had been
# caught four months late. The fetch now records why a company got no quote,
# and check_price_feed() runs after every fetch. It reports; it never
# deactivates or edits a company.
# ---------------------------------------------------------------------------

# The listings the fetch covers: Stockwatch's three Canadian venues and the
# exchanges Yahoo answers for (since 2026-10-14). A halted ASX or US name
# gets no row (its Yahoo bar has no volume), so this alarm is what reports it.
PRICE_FEED_EXCHANGES = tuple(dict.fromkeys(
    StockPriceScraper.CANADIAN_EXCHANGES + tuple(StockPriceScraper.YAHOO_SUFFIXES)))
# Counted on the TSX calendar (core/trading_calendar.py) since 2026-10-12;
# before that holidays counted as trading days, which is why this was set
# to 3 rather than 1. Kept at 3: two missed sessions are within a thin
# name's normal silence, and the index's own coverage check reports a dead
# feed the same evening.
STALE_PRICE_TRADING_DAYS = 3
# Since rows carry the last-trade day (2026-10-31, save_price), a name
# Stockwatch quotes two-sided but that has not traded gets no row, and
# its silence is the market's, not the feed's. The fetch records such a
# quote (record_price_quoted), and a name quoted on the latest fetch day
# is reported only after this many trading days without a trade: the
# index's own STALE_REMOVE_DAYS (core/index_calc.py), so the mail precedes
# a month-end removal. A thin TSX-V name trading twice a week is silent
# for four trading days at most. A name with no quote at all (a dead
# feed, DEFUNCT, no bid/ask, a halted Yahoo name) keeps the 3-day rule.
STALE_QUOTED_TRADING_DAYS = 10
# A one-day move this large is either real or a consolidation/split whose
# history was never adjusted: anything inside MAX_PRICE_RATIO passes the
# plausibility check with the old closes left in place.
LARGE_MOVE_RATIO = 1.8
_PROBLEM_KEY = 'stock_price:problem:{}'
_QUOTED_KEY = 'stock_price:quoted:{}'
_ALERTED_KEY = 'stock_price:stale_alerted'
# Moves already mailed, as 'company_id:date'. find_large_moves reads the
# newest stored date, so a day whose fetch stores nothing (or a second manual
# fetch) would otherwise mail the same moves again.
_MOVES_ALERTED_KEY = 'stock_price:moves_alerted'
_PROBLEM_TTL = 14 * 86400


def record_price_problem(company_id: int, kind: str, detail: str, today: Optional[date] = None) -> None:
    """Remember why a company got no quote ('defunct', 'no_quote',
    'rejected'), counting the distinct days it has happened in a row."""
    from django.core.cache import cache
    today_s = (today or today_et()).isoformat()
    key = _PROBLEM_KEY.format(company_id)
    try:
        prev = cache.get(key) or {}
        same = prev.get('kind') == kind
        if not same and prev.get('last_seen') == today_s:
            # The first reason of the day stands. A DEFUNCT Stockwatch miss
            # followed by a rejected Alpha Vantage fallback would otherwise
            # flip the kind twice a run and reset the count to 1 every day,
            # so the alarm always said '1 fetch day(s) since <today>'.
            return
        days = prev.get('days', 0) if same else 0
        if not same or prev.get('last_seen') != today_s:
            days += 1
        cache.set(key, {
            'kind': kind,
            'detail': detail,
            'first_seen': prev.get('first_seen', today_s) if same else today_s,
            'last_seen': today_s,
            'days': days,
        }, _PROBLEM_TTL)
    except Exception as exc:  # bookkeeping only: never fail a fetch on the cache
        logger.debug("Could not record price problem for %s: %s", company_id, exc)


def clear_price_problem(company_id: int) -> None:
    from django.core.cache import cache
    try:
        cache.delete(_PROBLEM_KEY.format(company_id))
    except Exception:
        pass


def get_price_problem(company_id: int) -> Optional[Dict]:
    from django.core.cache import cache
    try:
        return cache.get(_PROBLEM_KEY.format(company_id))
    except Exception:
        return None


def record_price_quoted(company_id: int, trade_date: date, seen: Optional[date] = None) -> None:
    """Remember that the feed quoted the company two-sided on `seen` (the
    fetch day) with its last trade on `trade_date`, so wrote no row. Read
    by the stale-price alarm, which then waits STALE_QUOTED_TRADING_DAYS."""
    from django.core.cache import cache
    try:
        cache.set(_QUOTED_KEY.format(company_id), {
            'trade_date': trade_date.isoformat(),
            'seen': (seen or today_et()).isoformat(),
        }, _PROBLEM_TTL)
    except Exception as exc:  # bookkeeping only: never fail a fetch on the cache
        logger.debug("Could not record the quote for %s: %s", company_id, exc)


def get_price_quoted(company_id: int) -> Optional[Dict]:
    from django.core.cache import cache
    try:
        return cache.get(_QUOTED_KEY.format(company_id))
    except Exception:
        return None


def trading_days_since(last: Optional[date], today: date) -> Optional[int]:
    """TSX trading days after `last` up to and including `today`
    (core/trading_calendar.py: weekdays minus exchange holidays)."""
    if last is None:
        return None
    from core.trading_calendar import trading_days_since as _since
    return _since(last, today)


def find_stale_prices(today: Optional[date] = None,
                      trading_days: int = STALE_PRICE_TRADING_DAYS,
                      quoted_days: int = STALE_QUOTED_TRADING_DAYS) -> List[Dict]:
    """Active listed companies the price fetch covers whose newest StockPrice
    is `trading_days` or more trading days old, or that have none. A company
    the feed quoted two-sided on the latest trading day (record_price_quoted:
    live, just not traded) is listed only from `quoted_days`, and its row
    carries that quote under 'quoted'."""
    from django.db.models import Max
    from core.models import Company, StockPrice

    today = today or today_et()
    rows = (
        Company.objects
        .filter(is_active=True, is_deleted=False, exchange__in=PRICE_FEED_EXCHANGES)
        .exclude(ticker_symbol='')
        .annotate(last=Max('stock_prices__date'))
        .values_list('id', 'name', 'ticker_symbol', 'exchange', 'last')
    )
    out = []
    for company_id, name, ticker, exchange, last in rows:
        gap = trading_days_since(last, today)
        quoted = get_price_quoted(company_id)
        try:
            seen = date.fromisoformat(quoted['seen']) if quoted else None
        except (KeyError, TypeError, ValueError):
            seen = None
        # Quoted on the latest trading day on or before today (a Friday
        # quote still counts on the Saturday the check may run).
        quoted_now = seen is not None and trading_days_since(seen, today) == 0
        if gap is not None and gap < (quoted_days if quoted_now else trading_days):
            continue
        last_close = None
        if last:
            last_close = (StockPrice.objects.filter(company_id=company_id, date=last)
                          .values_list('close_price', flat=True).first())
        out.append({
            'company_id': company_id,
            'name': name,
            'ticker': ticker,
            'exchange': exchange,
            'last_date': last.isoformat() if last else None,
            'last_close': float(last_close) if last_close is not None else None,
            'trading_days': gap,
            'problem': get_price_problem(company_id),
            'quoted': quoted if quoted_now else None,
        })
    out.sort(key=lambda r: r['last_date'] or '')
    return out


def find_large_moves(day: Optional[date] = None, ratio: float = LARGE_MOVE_RATIO) -> List[Dict]:
    """Closes on `day` (default: the newest stored) that moved `ratio`x or
    more against the previous stored close, each with any TMX 'stock split or
    consolidation' insider filing (code 31) in the prior 60 days."""
    from django.db.models import Max, Q
    from core.models import InsiderFiling, StockPrice

    if day is None:
        day = StockPrice.objects.aggregate(d=Max('date'))['d']
        if day is None:
            return []
    up = (ratio - 1) * 100
    down = (1 / ratio - 1) * 100
    rows = (
        StockPrice.objects
        .filter(date=day, company__is_active=True, company__is_deleted=False)
        .filter(Q(change_percent__gte=up) | Q(change_percent__lte=down))
        .select_related('company')
        .order_by('-change_percent')
    )
    out = []
    for r in rows:
        split = (InsiderFiling.objects
                 .filter(company_id=r.company_id, tmx_type_code=31,
                         transaction_date__gte=day - timedelta(days=60))
                 .order_by('-transaction_date')
                 .values_list('transaction_date', flat=True).first())
        out.append({
            'company_id': r.company_id,
            'name': r.company.name,
            'ticker': r.company.ticker_symbol,
            'exchange': r.company.exchange,
            'date': day.isoformat(),
            'close': float(r.close_price),
            'change_pct': float(r.change_percent),
            'tmx_split_filing': split.isoformat() if split else None,
        })
    return out


def _describe_problem(problem: Optional[Dict]) -> str:
    if not problem:
        return ''
    return (f"; {problem['detail']} ({problem['days']} fetch day(s) since "
            f"{problem['first_seen']})")


def format_price_feed_report(stale: List[Dict], moves: List[Dict]) -> str:
    lines = []
    if stale:
        lines.append(f"Listed companies without a close for {STALE_PRICE_TRADING_DAYS}+ "
                     f"trading days, or {STALE_QUOTED_TRADING_DAYS}+ while still quoted ({len(stale)}):")
        for r in stale:
            where = f"{(r['exchange'] or '').upper()}:{r['ticker']}"
            if r['last_date']:
                seen = f"last close {r['last_close']:g} on {r['last_date']}, {r['trading_days']} trading days"
            else:
                seen = "no close ever stored"
            quoted = r.get('quoted')
            if quoted:
                seen += (f"; still quoted two-sided on Stockwatch, last trade "
                         f"{quoted.get('trade_date')}: the market's silence, not the feed's")
            lines.append(f"  {r['name']} ({where}, id {r['company_id']}): {seen}{_describe_problem(r['problem'])}")
        lines.append('')
        lines.append("Nothing is deactivated or renamed automatically. "
                     "`manage.py audit_company_records` lists these with release hints. A rejected "
                     "quote at a round ratio is usually a share consolidation: split-adjust with "
                     "`manage.py adjust_price_history`.")
    if moves:
        if lines:
            lines.append('')
        lines.append(f"One-day moves of {LARGE_MOVE_RATIO:g}x or more on {moves[0]['date']} "
                     f"(real, or a consolidation/split the history was not adjusted for):")
        for m in moves:
            split = f"; TMX split/consolidation filing {m['tmx_split_filing']}" if m['tmx_split_filing'] else ''
            lines.append(f"  {m['name']} ({(m['exchange'] or '').upper()}:{m['ticker']}, id {m['company_id']}): "
                         f"{m['change_pct']:+.1f}% to {m['close']:g}{split}")
    return '\n'.join(lines)


def _email_admin(subject: str, body: str) -> bool:
    """
    Plain-text alert to the operator. Uses the credential checks' recipient
    rule rather than EmailService.send_admin_notice: ADMIN_EMAIL was unset in
    production until 2026-12-05 and fell back to the admin@example.com
    placeholder, where a notice reaches no one; the rule still skips it.
    """
    try:
        from core.credential_checks import alert_recipient
        from core.email_service import _get_sendgrid_api_key
        to = alert_recipient()
        key = _get_sendgrid_api_key()
        if not to or not key:
            logger.error("Price-feed alert not sent (no recipient or SendGrid key): %s", subject)
            return False
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail
        message = Mail(
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'info@juniorminingintelligence.com'),
            to_emails=to,
            subject=f"[JMI] {subject}",
            plain_text_content=body,
        )
        client = SendGridAPIClient(key)
        client.client.timeout = 20   # python_http_client defaults to no timeout
        client.send(message)
        return True
    except Exception as exc:
        logger.error("Price-feed alert failed (%s): %s", type(exc).__name__, exc)
        return False


def check_price_feed(today: Optional[date] = None, send_email: bool = True) -> Dict:
    """
    Run after every price fetch. Logs every stale company, and emails when a
    company newly goes stale or a close moved LARGE_MOVE_RATIO or more (so
    the same list is not mailed every weekday). Never changes a record.
    """
    from django.core.cache import cache

    stale = find_stale_prices(today)
    moves = find_large_moves()
    for r in stale:
        logger.warning(
            "Stale price: %s (%s:%s, id %s) last close %s on %s, %s trading days%s",
            r['name'], r['exchange'], r['ticker'], r['company_id'], r['last_close'],
            r['last_date'], r['trading_days'], _describe_problem(r['problem']),
        )

    current = {r['company_id'] for r in stale}
    try:
        alerted = set(cache.get(_ALERTED_KEY) or [])
    except Exception:
        alerted = set()
    new_ids = current - alerted

    move_keys = {f"{m['company_id']}:{m['date']}" for m in moves}
    try:
        moves_alerted = set(cache.get(_MOVES_ALERTED_KEY) or [])
    except Exception:
        moves_alerted = set()
    new_moves = move_keys - moves_alerted

    emailed = False
    if send_email and (new_ids or new_moves):
        parts = []
        if new_ids:
            parts.append(f"{len(new_ids)} newly stale price(s), {len(stale)} in all")
        if new_moves:
            parts.append(f"{len(new_moves)} large one-day move(s)")
        emailed = _email_admin('Price feed: ' + ', '.join(parts), format_price_feed_report(stale, moves))
    if send_email:
        try:
            cache.set(_ALERTED_KEY, sorted(current if emailed else (alerted & current)), 30 * 86400)
            if emailed:
                cutoff = ((today or today_et()) - timedelta(days=30)).isoformat()
                keep = {k for k in moves_alerted | move_keys if k.split(':', 1)[-1] >= cutoff}
                cache.set(_MOVES_ALERTED_KEY, sorted(keep), 30 * 86400)
        except Exception:
            pass

    return {
        'stale': len(stale),
        'newly_stale': sorted(new_ids),
        'large_moves': len(moves),
        'new_large_moves': len(new_moves),
        'emailed': emailed,
    }
