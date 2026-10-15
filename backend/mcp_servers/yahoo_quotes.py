"""
Yahoo Finance quote summary: shares outstanding, market cap, price, FX.

Yahoo's quoteSummary endpoint needs a session cookie and a matching crumb;
the bundled yfinance predates that change, so this talks to the endpoint
directly. Shared by `backfill_market_cap` and the weekly share-count
refresh, where Yahoo is the source for listings TMX does not quote (ASX,
US venues). For Canadian listings the exchange's own count from TMX is
preferred: on 2026-10-14 Yahoo's count was wrong for Strikepoint (102M
against the exchange's 7.2M after a consolidation) while right for
Generation Mining, so it is a fallback, not the authority.
"""

import json
import time
import urllib.error
import urllib.request
from typing import Dict, Optional, Tuple

UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/120.0 Safari/537.36'
)

# Company.exchange -> Yahoo suffix. OTC tickers carry no suffix.
SUFFIX = {
    'tsx': '.TO',
    'tsxv': '.V',
    'cse': '.CN',
    'asx': '.AX',
    'aim': '.L',
    'otc': '',
    'nyse': '',
    'nyse_american': '',
    'nasdaq': '',
    'other': '',
}


def yahoo_symbol(ticker: str, exchange: str) -> Optional[str]:
    ticker = (ticker or '').strip().upper()
    if not ticker:
        return None
    # Some tickers are already stored with a suffix, e.g. "ABA.V".
    if '.' in ticker:
        return ticker
    suffix = SUFFIX.get((exchange or '').lower())
    return None if suffix is None else f"{ticker}{suffix}"


class YahooQuoteClient:
    def __init__(self, log=None):
        self.log = log or (lambda s: None)
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self.opener.addheaders = [('User-Agent', UA)]
        self.crumb = None
        self.fx = None

    def authenticate(self) -> bool:
        """Yahoo requires a session cookie plus a matching crumb."""
        try:
            self.opener.open('https://fc.yahoo.com', timeout=20).read()
        except Exception:
            pass  # This request is expected to error; it exists to set the cookie.
        try:
            resp = self.opener.open('https://query1.finance.yahoo.com/v1/test/getcrumb', timeout=20)
            self.crumb = resp.read().decode().strip()
        except Exception as exc:
            self.log(f"crumb fetch failed: {exc}")
            self.crumb = None
        return bool(self.crumb)

    def _get(self, url, retries=3):
        for attempt in range(retries):
            try:
                with self.opener.open(url, timeout=30) as resp:
                    return json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    # Backoff and re-handshake; the crumb may have expired.
                    time.sleep(3 * (attempt + 1))
                    self.authenticate()
                    continue
                return None
            except Exception:
                time.sleep(1)
        return None

    def load_fx(self) -> Dict[str, float]:
        """Rates to convert a quote currency into USD."""
        rates = {'USD': 1.0}
        for pair, code in (('CADUSD=X', 'CAD'), ('AUDUSD=X', 'AUD'),
                           ('GBPUSD=X', 'GBP'), ('EURUSD=X', 'EUR')):
            data = self._get(
                f'https://query1.finance.yahoo.com/v8/finance/chart/{pair}'
                f'?range=1d&interval=1d'
            )
            try:
                meta = data['chart']['result'][0]['meta']
                rates[code] = float(meta['regularMarketPrice'])
            except Exception:
                self.log(f"  FX {pair} unavailable — {code} left unconverted")
            time.sleep(0.3)
        # GBp (pence) shows up on AIM listings.
        if 'GBP' in rates:
            rates['GBP_PENCE'] = rates['GBP'] / 100
        self.fx = rates
        return rates

    def quote(self, symbol: str, want_mcap: bool = True
              ) -> Optional[Tuple[Optional[int], Optional[int], str, Optional[float]]]:
        """(shares outstanding, market cap in USD, currency, price) or None.
        With want_mcap False the FX rates are not fetched and the market cap
        comes back None: the share-count refresh reads only the count."""
        if self.crumb is None and not self.authenticate():
            return None
        if self.fx is None and want_mcap:
            self.load_fx()
        data = self._get(
            'https://query1.finance.yahoo.com/v10/finance/quoteSummary/'
            f'{symbol}?modules=defaultKeyStatistics,price&crumb={self.crumb}'
        )
        try:
            result = data['quoteSummary']['result'][0]
        except (TypeError, KeyError, IndexError):
            return None
        stats = result.get('defaultKeyStatistics') or {}
        price_mod = result.get('price') or {}

        def raw(obj, key):
            return obj.get(key, {}).get('raw') if isinstance(obj.get(key), dict) else obj.get(key)

        shares = raw(stats, 'sharesOutstanding')
        mcap = raw(price_mod, 'marketCap')
        price = raw(price_mod, 'regularMarketPrice')
        currency = (price_mod.get('currency') or 'USD').upper()

        if not want_mcap:
            return (int(shares) if shares else None), None, currency, price
        rate = self.fx.get('GBP_PENCE' if currency == 'GBP' and price and price > 50 else currency)
        if rate is None:
            return None
        mcap_usd = int(mcap * rate) if mcap else None
        return (int(shares) if shares else None), mcap_usd, currency, price
