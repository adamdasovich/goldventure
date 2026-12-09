"""
Where the companies on file trade, for two guides (SEO plan of 2026-12-09):
the US-reader guide prints how many Canadian-listed companies carry a US
symbol and on which market, and the JORC guide lists the ASX-listed
companies covered here.

A US symbol is `Company.us_symbol` / `us_market`, read from the company's
own releases (core/us_listing.py) or typed by the editor; the market is the
one the company itself names, so "OTC Pink" and a plain "OTC" stand as the
releases write them. Companies are the directory's: active, approved, with
a ticker.
"""

from __future__ import annotations

from core.models import Company
from core.us_listing import US_MARKETS

CANADIAN_EXCHANGES = ('tsx', 'tsxv', 'cse')
LARGEST = 10


def _directory():
    return (Company.objects
            .filter(is_active=True, is_deleted=False, approval_status='approved')
            .exclude(ticker_symbol=''))


def _ref(c) -> dict:
    return {
        'id': c.id,
        'name': c.name,
        'slug': getattr(c, 'slug', None),
        'ticker': c.ticker_symbol or None,
        'exchange': c.exchange or None,
    }


def us_summary() -> dict:
    """Canadian-listed companies on file by the US market they name."""
    listed = list(_directory().filter(exchange__in=CANADIAN_EXCHANGES))
    with_symbol = [c for c in listed if c.us_symbol and c.us_market in US_MARKETS]
    counts: dict[str, int] = {}
    for c in with_symbol:
        counts[c.us_market] = counts.get(c.us_market, 0) + 1
    by_market = [
        {'market': key, 'label': US_MARKETS[key], 'companies': counts[key]}
        for key in US_MARKETS if counts.get(key)
    ]
    largest = sorted(
        (c for c in with_symbol if c.market_cap_usd),
        key=lambda c: -float(c.market_cap_usd),
    )[:LARGEST]
    return {
        'listed': len(listed),
        'with_us_symbol': len(with_symbol),
        'by_market': by_market,
        'largest': [
            {**_ref(c), 'us_symbol': c.us_symbol, 'us_market': c.us_market,
             'us_market_label': US_MARKETS[c.us_market]}
            for c in largest
        ],
    }


def asx_companies() -> dict:
    """The companies on file whose home listing is the ASX, by name."""
    rows = list(_directory().filter(exchange='asx').order_by('name'))
    return {'count': len(rows), 'companies': [_ref(c) for c in rows]}
