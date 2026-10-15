"""
TMX Money insider-transaction client.

Source: the GraphQL endpoint behind the "Insider Activity" panel on
money.tmx.com quote pages. It is anonymous and returns SEDI (System for
Electronic Disclosure by Insiders) filings as JSON, one row per SEDI
transaction, including the SEDI issuer and insider numbers.

    POST https://app-money.tmx.com/graphql
    query getInsiderTransactions($symbol: String!, $monthDuration: Int)

Known limits, measured 2026-09-24 against the ceo.ca SEDI mirror:
  - Symbol-keyed. An issuer that renamed, changed ticker or graduated
    exchanges can come back empty even though SEDI has filings. Those
    companies are recorded as `no_data` by the pipeline and listed on the
    coverage board.
  - CSE listings need the ":CNX" suffix; TSX and TSX-V take the bare ticker.
  - `transactionTypeCode` is TMX's own numbering, NOT the SEDI nature-of-
    transaction code. The label is authoritative; TMX_TYPE_CATEGORY maps
    the code to the coarse category the site reports on.
  - Introspection is disabled, so the row shape below is what was observed,
    not a published schema. Unknown keys are kept in `raw`.

Terms: TMX Money's terms of use allow personal / non-commercial use only.
The decision to use this source anyway was taken on 2026-09-24; the
licence-clean alternatives (an ASC data-reseller agreement for the SEDI
Public Content feed, or TMX Datalinx "Insider Trades") are documented in
docs/INSIDER_ACTIVITY.md.
"""

import logging
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

GRAPHQL_URL = 'https://app-money.tmx.com/graphql'
_QUERY = (
    'query getInsiderTransactions($symbol: String!, $monthDuration: Int) '
    '{ getInsiderTransactions(symbol: $symbol, monthDuration: $monthDuration) }'
)
_HEADERS = {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
    'Origin': 'https://money.tmx.com',
    'Referer': 'https://money.tmx.com/',
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36'),
}
REQUEST_TIMEOUT = 40

# Exchanges TMX Money quotes. Anything else has no symbol there.
TMX_EXCHANGES = ('tsx', 'tsxv', 'cse')

# TMX transactionTypeCode -> coarse category. Labels observed over 5,428 rows
# from 21 issuers; the label is stored on every row so a new code degrades to
# 'other' rather than being dropped.
TMX_TYPE_CATEGORY = {
    1: 'open_market',     # Acquisition or disposition in the public market
    2: 'private',         # ... under a prospectus
    5: 'private',         # ... carried out privately
    7: 'private',         # ... under a prospectus exemption (placements)
    6: 'plan',            # ... under a purchase/ownership plan
    9: 'corporate',       # take-over bid, merger or acquisition
    # Unmapped until 2026-09-28 and filed as 'other': 1,029 rows of 31 (each
    # holder's balance restated by a split or consolidation, so not a trade),
    # 4 of 33 and 19 of 11.
    31: 'corporate',      # stock split or consolidation
    33: 'open_market',    # short sale: a sale in the market, of borrowed shares
    3: 'transfer',        # gift
    4: 'transfer',        # inheritance / bequest
    10: 'conversion',     # conversion or exchange
    11: 'compensation',   # compensation for property
    14: 'compensation',   # compensation for services
    15: 'expiry',         # expiration of options
    16: 'expiry',         # expiration of warrants
    17: 'expiry',         # expiration of rights
    19: 'exercise',       # exercise of rights
    20: 'exercise',       # exercise for cash
    22: 'exercise',       # exercise of options
    23: 'exercise',       # exercise of warrants
    24: 'grant',          # grant of warrants
    25: 'grant',          # grant of options
    26: 'grant',          # grant of rights
    30: 'buyback',        # redemption, retraction, cancellation, repurchase
    12: 'other',          # change in the nature of ownership
    13: 'other',          # correction of information
    27: 'other',          # opening balance - initial SEDI report
    28: 'other',          # other
    32: 'other',          # stock dividend
}

CATEGORY_CHOICES = [
    ('open_market', 'Open market'),
    ('private', 'Private / placement'),
    ('plan', 'Purchase plan'),
    ('grant', 'Grant'),
    ('exercise', 'Exercise'),
    ('expiry', 'Expiry'),
    ('conversion', 'Conversion'),
    ('compensation', 'Compensation'),
    ('buyback', 'Issuer buyback'),
    ('corporate', 'Corporate action'),
    ('transfer', 'Gift / inheritance'),
    ('other', 'Other'),
]

# Trailing exchange qualifiers people type into ticker fields.
_TICKER_SUFFIX_RE = re.compile(r'[.:\-](V|TO|CN|CNX|TSX|TSXV|CSE|X)$', re.IGNORECASE)


class TMXInsiderError(Exception):
    """Transport or protocol failure talking to TMX Money."""


def clean_ticker(ticker: str) -> str:
    """'abc.v' -> 'ABC'; keeps a class suffix like 'ABC.A' alone."""
    t = (ticker or '').strip().upper()
    t = _TICKER_SUFFIX_RE.sub('', t)
    return t


def tmx_symbol_candidates(ticker: str, exchange: str) -> List[str]:
    """
    Symbols to try, in order. CSE first with ':CNX'; TSX/TSX-V bare. The
    other spelling is tried second because listings move between the
    venture board and the CSE without the ticker changing.
    """
    t = clean_ticker(ticker)
    if not t or exchange not in TMX_EXCHANGES:
        return []
    if exchange == 'cse':
        return [f'{t}:CNX', t]
    return [t, f'{t}:CNX']


def fetch_insider_transactions(symbol: str, months: int, session: Optional[requests.Session] = None) -> List[Dict]:
    """
    Raw rows for one TMX symbol over the trailing `months`. Empty list when
    TMX knows no filings for the symbol. Raises TMXInsiderError on
    transport / protocol problems so the caller can tell "no data" from
    "could not ask".
    """
    payload = {
        'operationName': 'getInsiderTransactions',
        'variables': {'symbol': symbol, 'monthDuration': int(months)},
        'query': _QUERY,
    }
    http = session or requests
    try:
        resp = http.post(GRAPHQL_URL, json=payload, headers=_HEADERS, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise TMXInsiderError(f'{symbol}: {exc.__class__.__name__}: {exc}') from exc
    if resp.status_code != 200:
        raise TMXInsiderError(f'{symbol}: HTTP {resp.status_code}')
    try:
        body = resp.json()
    except ValueError as exc:
        raise TMXInsiderError(f'{symbol}: non-JSON response') from exc
    if body.get('errors'):
        raise TMXInsiderError(f"{symbol}: {body['errors'][0].get('message', 'GraphQL error')}")
    data = body.get('data')
    if not isinstance(data, dict) or 'getInsiderTransactions' not in data:
        raise TMXInsiderError(f'{symbol}: missing getInsiderTransactions in response')
    # An explicit null is TMX's "no such symbol": a coverage verdict, not a
    # transport failure.
    rows = data['getInsiderTransactions'] or []
    return [r for r in rows if isinstance(r, dict)]


_QUOTE_QUERY = (
    'query getQuoteBySymbol($symbol: String!) '
    '{ getQuoteBySymbol(symbol: $symbol, locale: "en") '
    '{ symbol name price shareOutStanding totalSharesOutStanding MarketCapAllClasses exchangeName } }'
)


def fetch_share_count(symbol: str, session: Optional[requests.Session] = None) -> Optional[Dict]:
    """
    The exchange's own share count for one TMX symbol (TSX, TSX-V, or CSE
    with the ':CNX' suffix): `shares` is totalSharesOutStanding (every
    listed class), `listed_shares` the quoted class alone, with the quote's
    price and name for cross-checks. None when TMX knows no such symbol
    (its "couldn't find any results" answer, a null quote under a 404
    code); raises TMXInsiderError on transport / protocol problems.
    """
    payload = {'operationName': 'getQuoteBySymbol', 'variables': {'symbol': symbol}, 'query': _QUOTE_QUERY}
    http = session or requests
    try:
        resp = http.post(GRAPHQL_URL, json=payload, headers=_HEADERS, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise TMXInsiderError(f'{symbol}: {exc.__class__.__name__}: {exc}') from exc
    if resp.status_code != 200:
        raise TMXInsiderError(f'{symbol}: HTTP {resp.status_code}')
    try:
        body = resp.json()
    except ValueError as exc:
        raise TMXInsiderError(f'{symbol}: non-JSON response') from exc
    data = body.get('data') if isinstance(body.get('data'), dict) else {}
    quote = data.get('getQuoteBySymbol')
    if not isinstance(quote, dict):
        errors = body.get('errors') or []
        if any(str(e.get('code')) == '404' or "couldn't find" in (e.get('message') or '') for e in errors):
            return None
        raise TMXInsiderError(f"{symbol}: {errors[0].get('message') if errors else 'missing getQuoteBySymbol'}")
    shares = quote.get('totalSharesOutStanding') or quote.get('shareOutStanding')
    if not shares:
        return None
    return {
        'symbol': quote.get('symbol') or symbol,
        'name': quote.get('name') or '',
        'shares': int(shares),
        'listed_shares': int(quote.get('shareOutStanding') or 0) or None,
        'price': _dec(quote.get('price'), 4),
        'market_cap': _dec(quote.get('MarketCapAllClasses'), 2),
        'exchange_name': quote.get('exchangeName') or '',
    }


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def _dec(value, places: Optional[int] = None) -> Optional[Decimal]:
    if value in (None, ''):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if places is not None:
        try:
            d = d.quantize(Decimal(1).scaleb(-places))
        except InvalidOperation:
            # Beyond the 28-digit context: junk, not a number to store.
            return None
    return d


def _s(value, n: int) -> str:
    """A trimmed string whatever JSON type TMX used (None, number, string)."""
    if value is None:
        return ''
    return str(value)[:n]


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _date(value) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def normalise_row(row: Dict) -> Optional[Dict]:
    """
    One TMX row -> InsiderFiling field values. None when the row has no
    transaction id or date (nothing to key on).
    """
    try:
        tx_id = int(row.get('transactionid'))
    except (TypeError, ValueError):
        return None
    tx_date = _date(row.get('date') or row.get('datefrom'))
    if tx_date is None:
        return None
    try:
        code = int(row.get('transactionTypeCode'))
    except (TypeError, ValueError):
        code = 0
    amount = _dec(row.get('amount'), 4)
    unit_price = _dec(row.get('pricefrom'), 6)
    # TMX signs marketvalue like amount (negative on a disposition). Stored as
    # a magnitude: direction lives in `amount`, and the summaries add values.
    market_value = _dec(row.get('marketvalue'), 2)
    if market_value is not None:
        market_value = abs(market_value)
    if (market_value is None or market_value == 0) and amount is not None and unit_price:
        market_value = (abs(amount) * unit_price).quantize(Decimal('0.01'))
    return {
        'tmx_transaction_id': tx_id,
        'issuer_number': _s(row.get('issuernumber'), 12),
        'insider_number': _s(row.get('insiderNumber'), 20).upper(),
        'insider_name': _s(row.get('filer'), 200),
        'relationship': _s(row.get('relationship'), 120),
        'ownership_type': _s(row.get('amounttype'), 20),
        'transaction_date': tx_date,
        'filing_date': _date(row.get('filingdate') or row.get('closingdate')),
        'tmx_type_code': code,
        'transaction_type': _s(row.get('type'), 120),
        'category': TMX_TYPE_CATEGORY.get(code, 'other'),
        'security_designation': _s(row.get('securitydesignation'), 200),
        'underlying_security': _s(row.get('underlyingsecuritydesignation'), 200),
        'amount': amount if amount is not None else Decimal('0'),
        'unit_price': unit_price,
        'price_currency': _s(row.get('pricefromcurrency'), 3).upper(),
        'market_value': market_value,
        'balance_after': _dec(row.get('amountowned'), 4),
        'is_amendment': _int(row.get('amendmentnumber')) > 0,
        'raw': row,
    }
