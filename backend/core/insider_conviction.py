"""
Insider conviction score: one number per company for how insiders have
been treating their own stock over the trailing 90 days.

0 to 100, with 50 meaning no lean. Above 50 insiders have been net buyers on
the open market, below 50 net sellers. Six components, each documented in
COMPONENTS and returned with the score so the number can always be
explained:

  flow        ±30  net open-market units against shares outstanding
                   (0.5% of the float is the full ±30); when the float is
                   unknown, net Canadian dollars against C$500K
  executive   +15 / −10  the CEO or CFO (matched by name against the
                   company record) bought / sold
  repeat      +10 / −5   an insider bought on two or more separate days /
                   sold on two or more
  cluster     +15  two or more insiders bought within ten days, ending in
                   the last 30
  timing      +10 / −5   a buy within 10% of the 52-week low / a sell within
                   10% of the 52-week high (against the year's closes)
  breadth     +5 / −5    three or more distinct buyers / sellers

None (no score) when there were no open-market equity trades in the window.
Stored on InsiderCoverageState by the nightly fetch and by
`manage.py recompute_insider_conviction`; read by the profile, the board,
the directory badge and the assistant.
"""

import re
from datetime import timedelta
from decimal import Decimal
from typing import Dict, Optional

from django.db.models import Min, Max
from django.utils import timezone

WINDOW_DAYS = 90
FULL_FLOW_FRACTION = Decimal('0.005')      # 0.5% of the float = full flow score
FULL_FLOW_DOLLARS = Decimal('500000')      # fallback when the float is unknown
NEAR_EXTREME = Decimal('0.10')             # within 10% of the 52-week low / high

COMPONENTS = {
    'flow': 'Net open-market buying against the float (±30)',
    'executive': 'CEO or CFO bought (+15) or sold (−10)',
    'repeat': 'An insider bought on two or more days (+10) or sold on two or more (−5)',
    'cluster': 'Two or more insiders bought within ten days (+15)',
    'timing': 'A buy within 10% of the 52-week low (+10) or a sell within 10% of the high (−5)',
    'breadth': 'Three or more distinct buyers (+5) or sellers (−5)',
}

LABELS = [
    (75, 'Strong buying'),
    (60, 'Buying'),
    (41, 'Neutral'),
    (26, 'Selling'),
    (0, 'Heavy selling'),
]


def label_for(score: Optional[int]) -> Optional[str]:
    if score is None:
        return None
    for floor, label in LABELS:
        if score >= floor:
            return label
    return LABELS[-1][1]


# Titles and credentials that ride along on scraped executive names.
_TITLES = {'mr', 'mrs', 'ms', 'dr', 'hon'}
_CREDENTIAL = re.compile(
    r'^(p\.?\s?geo|p\.?\s?eng|p\.?\s?geol|ph\.?d|m\.?sc|b\.?sc|mba|cpa|ca|cfa|cma|cga|ll\.?b|'
    r'jr|sr|ii|iii|q\.?c|icd\.?d|frcp)\.?$', re.I)


def _clean_name(name: str) -> str:
    """'Mr. Blair Schultz, P.Geo.' -> 'blair schultz'; SEDI's
    'Schultz, Blair' is left in its surname-first form."""
    name = (name or '').strip().lower()
    if not name:
        return ''
    if ',' in name:
        head, tail = name.split(',', 1)
        # A credential after the comma is a suffix, not a first name.
        tail_tokens = [t.strip(' .') for t in tail.replace(',', ' ').split()]
        if tail_tokens and all(_CREDENTIAL.match(t) for t in tail_tokens):
            name = head
    words = [w for w in name.replace(',', ' , ').split() if w.strip(' .') not in _TITLES]
    return ' '.join(words).replace(' , ', ', ').strip()


def _surname_key(name: str) -> str:
    """'Schultz, Blair' -> 'schultz'; 'Blair Schultz' -> 'schultz'."""
    name = _clean_name(name)
    if not name:
        return ''
    if ',' in name:
        return name.split(',', 1)[0].strip()
    return name.split()[-1]


def _first_name(name: str) -> str:
    """'Schultz, Blair' -> 'blair'; 'B. Schultz' -> 'b'; '' when absent."""
    name = _clean_name(name)
    if not name:
        return ''
    if ',' in name:
        rest = name.split(',', 1)[1].strip()
        return rest.split()[0].rstrip('.') if rest else ''
    parts = name.split()
    return parts[0].rstrip('.') if len(parts) > 1 else ''


def _first_names_agree(a: str, b: str) -> bool:
    """Full first names must match; an initial on either side matches the
    other's first letter; a missing first name matches anything."""
    if not a or not b:
        return True
    if len(a) == 1 or len(b) == 1:
        return a[0] == b[0]
    return a == b


def _is_executive(insider_name: str, company) -> bool:
    """The filer is the CEO or CFO named on the company record. SEDI does not
    carry titles, so this is a surname + first-name match."""
    key, first = _surname_key(insider_name), _first_name(insider_name)
    if not key:
        return False
    for exec_name in (company.ceo_name, company.cfo_name):
        if exec_name and _surname_key(exec_name) == key and _first_names_agree(first, _first_name(exec_name)):
            return True
    return False


def compute_conviction(company, today=None) -> Optional[Dict]:
    """The score and its components for one company, or None without trades."""
    from .insider_signals import cluster_for_companies
    from .models import InsiderFiling, StockPrice

    today = today or timezone.localdate()
    since = today - timedelta(days=WINDOW_DAYS)
    trades = list(InsiderFiling.objects.signal()
                  .filter(company=company, transaction_date__gte=since)
                  .order_by('transaction_date'))
    if not trades:
        return None

    buys = [t for t in trades if t.amount > 0]
    sells = [t for t in trades if t.amount < 0]
    cad = lambda rows: sum((r.market_value or Decimal(0)) for r in rows if (r.price_currency or 'CAD') == 'CAD')  # noqa: E731
    buy_units = sum(t.amount for t in buys)
    sell_units = -sum(t.amount for t in sells)
    net_units = buy_units - sell_units
    net_value = cad(buys) - cad(sells)
    parts: Dict[str, int] = {}
    notes: Dict[str, str] = {}

    # flow
    shares = company.shares_outstanding
    if shares and shares > 0:
        frac = Decimal(net_units) / Decimal(shares)
        raw = frac / FULL_FLOW_FRACTION
        notes['flow'] = f"net {net_units:+,.0f} shares, {float(frac) * 100:+.3f}% of the float"
    else:
        raw = net_value / FULL_FLOW_DOLLARS
        notes['flow'] = f"net C${net_value:+,.0f} (float unknown)"
    parts['flow'] = int(round(float(max(Decimal(-1), min(Decimal(1), raw))) * 30))

    # executive
    exec_buy = any(_is_executive(t.insider_name, company) for t in buys)
    exec_sell = any(_is_executive(t.insider_name, company) for t in sells)
    parts['executive'] = (15 if exec_buy else 0) - (10 if exec_sell else 0)
    if exec_buy or exec_sell:
        notes['executive'] = ('CEO/CFO bought' if exec_buy else '') + (' and ' if exec_buy and exec_sell else '') + ('CEO/CFO sold' if exec_sell else '')

    # repeat
    buy_days = {}
    for t in buys:
        buy_days.setdefault(t.insider_number, set()).add(t.transaction_date)
    sell_days = {}
    for t in sells:
        sell_days.setdefault(t.insider_number, set()).add(t.transaction_date)
    repeat_buyers = sum(1 for d in buy_days.values() if len(d) >= 2)
    repeat_sellers = sum(1 for d in sell_days.values() if len(d) >= 2)
    parts['repeat'] = (10 if repeat_buyers else 0) - (5 if repeat_sellers else 0)
    if repeat_buyers or repeat_sellers:
        notes['repeat'] = f"{repeat_buyers} repeat buyer(s), {repeat_sellers} repeat seller(s)"

    # cluster
    cluster = cluster_for_companies([company.id], today=today).get(company.id)
    parts['cluster'] = 15 if cluster else 0
    if cluster:
        notes['cluster'] = f"{cluster['insiders']} insiders bought between {cluster['first_date']} and {cluster['last_date']}"

    # timing against the year's closes
    year = StockPrice.objects.filter(company=company, date__gte=today - timedelta(days=365))
    lo_hi = year.aggregate(lo=Min('close_price'), hi=Max('close_price'))
    lo, hi = lo_hi['lo'], lo_hi['hi']
    timing = 0
    if lo and hi:
        # The closes are CAD; only a CAD-priced trade can be placed against them.
        is_cad = lambda t: (t.price_currency or 'CAD') == 'CAD'  # noqa: E731
        near_low = any(t.unit_price and is_cad(t) and t.unit_price <= lo * (1 + NEAR_EXTREME) for t in buys)
        near_high = any(t.unit_price and is_cad(t) and t.unit_price >= hi * (1 - NEAR_EXTREME) for t in sells)
        timing = (10 if near_low else 0) - (5 if near_high else 0)
        if near_low or near_high:
            notes['timing'] = ('bought near the 52-week low' if near_low else '') + (' and ' if near_low and near_high else '') + ('sold near the 52-week high' if near_high else '')
    parts['timing'] = timing

    # breadth
    buyers = len({t.insider_number for t in buys})
    sellers = len({t.insider_number for t in sells})
    parts['breadth'] = (5 if buyers >= 3 else 0) - (5 if sellers >= 3 else 0)
    notes['breadth'] = f"{buyers} distinct buyer(s), {sellers} distinct seller(s)"

    score = max(0, min(100, 50 + sum(parts.values())))
    return {
        'score': score,
        'label': label_for(score),
        'window_days': WINDOW_DAYS,
        'components': parts,
        'notes': notes,
        'inputs': {
            'buy_count': len(buys), 'sell_count': len(sells),
            'buy_value': float(cad(buys)), 'sell_value': float(cad(sells)),
            'net_units': float(net_units), 'buyers': buyers, 'sellers': sellers,
            'low_52w': float(lo) if lo else None, 'high_52w': float(hi) if hi else None,
        },
        'as_of': today.isoformat(),
    }


def store_conviction(state, company, today=None) -> Optional[Dict]:
    """Compute and persist on the coverage row; returns the dict stored."""
    result = compute_conviction(company, today=today)
    state.conviction_score = result['score'] if result else None
    state.conviction = result or {}
    state.conviction_at = timezone.now()
    return result
