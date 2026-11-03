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
