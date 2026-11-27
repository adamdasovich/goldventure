"""
Money as readers see it in emails: one place for the scaled figure
(4.5M / 750K) and the currency of a financing amount.

Financing amounts are stored in the round's own currency, which is
Canadian dollars for the TSX, TSX-V and CSE issuers that make up the table.
The frontend's twin is lib/financing.ts shortAmount(). core/social/
weekly_post._money still has its own copy with whole-million rounding for
the X post (moving it here would change the posts; a BACKLOG item).
"""

CANADIAN_EXCHANGES = frozenset({'tsx', 'tsxv', 'cse'})

# usd_per_cad(): the fewest Canadian listings the median is taken over, and
# the band a Canadian dollar has traded in against the US dollar. Outside
# either, no rate is given.
MIN_RATE_SAMPLE = 5
RATE_BAND = (0.5, 1.1)


def usd_per_cad():
    """What the daily price fetch last took one Canadian dollar to be worth
    in US dollars, read back from the fetch's own stamps, or None.

    No rate is stored. The fetch writes Company.market_cap_usd as shares x
    close x rate with the close beside it (StockPriceScraper._stamp_company),
    so for a Canadian listing cap / (shares x price) is the rate it used, and
    the median over those listings is the day's: a share count refreshed
    since a company's last stamp moves that company's ratio, not the median.

    For reading the stored US-dollar market cap in Canadian dollars and for
    putting a Canadian-dollar bound on that column, with the rate the column
    was written at. Until 2026-11-27 Socrates' screener compared bounds it
    called CAD with the US-dollar column ("under C$50 million" cut at
    C$71.2M) and handed the column on as CAD. Not a quote of the exchange
    rate: it is as old as the last price fetch."""
    from statistics import median

    from .models import Company
    rows = (Company.objects
            .filter(is_active=True, is_deleted=False, exchange__in=CANADIAN_EXCHANGES,
                    market_cap_usd__gt=0, shares_outstanding__gt=0, current_price__gt=0)
            .values_list('market_cap_usd', 'shares_outstanding', 'current_price'))
    ratios = [float(cap) / (float(shares) * float(price)) for cap, shares, price in rows]
    if len(ratios) < MIN_RATE_SAMPLE:
        return None
    rate = median(ratios)
    return rate if RATE_BAND[0] <= rate <= RATE_BAND[1] else None


def _trim(x: float) -> str:
    return f'{x:.2f}'.rstrip('0').rstrip('.')


def scaled(value) -> str:
    """4.5M / 1.25M / 3M / 750K / 950 / 1.2B, no currency: up to two
    decimals with trailing zeros dropped, the same scale as the site's
    lib/financing.ts scaledAmount(), so an email and a page agree."""
    v = float(value)
    if v >= 1_000_000_000:
        return f'{_trim(v / 1_000_000_000)}B'
    if v >= 1_000_000:
        return f'{_trim(v / 1_000_000)}M'
    if v >= 1_000:
        return f'{v / 1_000:.0f}K'
    return f'{v:,.0f}'


def financing_amount(value, exchange: str) -> str:
    """C$4.5M for a Canadian listing, $4.5M otherwise; 'amount not stated'
    when there is none."""
    if value is None:
        return 'amount not stated'
    prefix = 'C$' if (exchange or '').lower() in CANADIAN_EXCHANGES else '$'
    return f'{prefix}{scaled(value)}'
