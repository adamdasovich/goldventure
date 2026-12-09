"""
Closes that moved 5x or more from one stored day to the next: an unrestated
consolidation, a split, or a bad print (2026-11-23).

Six consolidations stayed unrestated for four to ten months (Oreterra's from
January, Gold X2's from July). They were found from a Socrates answer that
quoted a +7,643% move, and the scan that found the rest was run by hand on
2026-11-22. A consolidation restated with `manage.py adjust_price_history`
leaves no such step in the series, so what this finds is still to be looked
at. It is listed in the Saturday share-count mail
(tasks_share_counts.refresh_share_counts); it reads only.

A jump the index admin page accepted as a real move (an `accept` event for
the company dated on or after it) is left out: it was looked at.

A consolidation under 5x (2026-12-06) passes that band: the feed accepts the
quote and nothing reports it. Nevada King's 0.245 to 1.17 of 2026-05-07 (a
4.78x step) sat unrestated for seven months. So a second, lower band lists an
upward step of `LOW_RATIO` or more when a release headline of the same
company that names a share consolidation (`share_terms.consolidation_headlines`,
which drops one a later headline calls off) falls from `HEADLINE_BEFORE_DAYS`
before the step to `HEADLINE_AFTER_DAYS` after it. The headline is what makes
a 2x to 5x step worth a person's look; a step of that size alone is a
Tuesday on a penny stock. Such a row carries `headline` and `headline_date`.
"""

from datetime import timedelta
from decimal import Decimal
from typing import Dict, Iterable, List

from .trading_calendar import PRICE_JUMP_RATIO, today_et

LOOKBACK_DAYS = 400
LOW_RATIO = Decimal('1.8')        # a 2:1 consolidation with a day's drift
HEADLINE_BEFORE_DAYS = 75         # announced, then effective weeks later
HEADLINE_AFTER_DAYS = 7           # a release filed just after the step
RECORDED_WINDOW_DAYS = 75        # a recorded consolidation's last old-share day, after its headline
PERSISTENCE = Decimal('0.6')      # a real step is not a tick that flips back (see _consolidation_steps)


def unrestated_jumps(companies: Iterable, days: int = LOOKBACK_DAYS, today=None) -> List[Dict]:
    """One row per day-to-day close step of PRICE_JUMP_RATIO or more, either
    way, in the last `days` days, newest first."""
    from .models import IndexEvent, StockPrice

    companies = {c.id: c for c in companies}
    if not companies:
        return []
    since = (today or today_et()) - timedelta(days=days)
    accepted: Dict[int, List] = {}
    for detail, on in (IndexEvent.objects.filter(kind='accept', date__gte=since)
                       .values_list('detail', 'date')):
        cid = (detail or {}).get('company_id')
        if cid:
            accepted.setdefault(cid, []).append(on)

    rows = (StockPrice.objects.filter(company_id__in=list(companies), date__gte=since, close_price__gt=0)
            .order_by('company_id', 'date').values_list('company_id', 'date', 'close_price'))
    found = []
    prev = None
    for cid, day, close in rows:
        if prev is not None and prev[0] == cid:
            before, after = Decimal(prev[2]), Decimal(close)
            ratio = after / before
            if ratio >= PRICE_JUMP_RATIO or ratio <= 1 / PRICE_JUMP_RATIO:
                if not any(on >= day for on in accepted.get(cid, [])):
                    c = companies[cid]
                    found.append({'company_id': cid, 'name': c.name, 'ticker': c.ticker_symbol,
                                  'exchange': c.exchange, 'from_date': prev[1], 'to_date': day,
                                  'before': before, 'after': after, 'ratio': ratio})
        prev = (cid, day, close)
    found.extend(_consolidation_steps(companies, since, accepted, rows))
    found.sort(key=lambda j: j['to_date'], reverse=True)
    return found


def _consolidation_steps(companies: Dict, since, accepted: Dict[int, List], rows) -> List[Dict]:
    """Upward steps from LOW_RATIO to under PRICE_JUMP_RATIO that a
    consolidation headline stands beside (see the module docstring)."""
    from .models import NewsRelease
    from .share_terms import consolidation_headlines, consolidations

    series: Dict[int, List] = {}
    for cid, day, close in rows:
        series.setdefault(cid, []).append((day, Decimal(close)))
    steps = []
    for cid, closes in series.items():
        for i in range(1, len(closes)):
            (from_day, before), (day, after) = closes[i - 1], closes[i]
            ratio = after / before
            if not (LOW_RATIO <= ratio < PRICE_JUMP_RATIO) or any(on >= day for on in accepted.get(cid, [])):
                continue
            # A step stays: the ten closes before it were all well under the
            # new level and the three after it are not back down. A stock
            # that flips between 0.05 and 0.10 (LatAm Lithium: six "steps"
            # in April 2026) is a tick, not a consolidation.
            floor = after * PERSISTENCE
            if any(c >= floor for _d, c in closes[max(0, i - 10):i]):
                continue
            if any(c < floor for _d, c in closes[i + 1:i + 4]):
                continue
            steps.append((cid, from_day, day, before, after, ratio))
    if not steps:
        return []
    by_company: Dict[int, List] = {}
    for step in steps:
        by_company.setdefault(step[0], []).append(step)
    found = []
    recorded = consolidations(list(by_company))
    for cid, own in by_company.items():
        first = min(s[2] for s in own) - timedelta(days=HEADLINE_BEFORE_DAYS)
        last = max(s[2] for s in own) + timedelta(days=HEADLINE_AFTER_DAYS)
        titles = list(NewsRelease.objects.filter(company_id=cid, release_date__gte=first, release_date__lte=last)
                      .order_by('release_date', 'id').values_list('id', 'release_date', 'title', 'jev_signals'))
        # A consolidation on record (a split-adj marker or a ShareConsolidation
        # row whose last old-share day follows the headline within
        # RECORDED_WINDOW_DAYS) was looked at: Avalon's 180:1 of July 2026 is
        # restated, and a lone no-volume print of 2.0x six weeks later is a
        # bad print, not that consolidation.
        named = [h for h in consolidation_headlines(titles)
                 if not any(h[1] - timedelta(days=10) <= through <= h[1] + timedelta(days=RECORDED_WINDOW_DAYS)
                            for _a, _b, through in recorded.get(cid, []))]
        for _cid, from_day, day, before, after, ratio in own:
            near = [h for h in named
                    if day - timedelta(days=HEADLINE_BEFORE_DAYS) <= h[1] <= day + timedelta(days=HEADLINE_AFTER_DAYS)]
            if not near:
                continue
            c = companies[cid]
            found.append({'company_id': cid, 'name': c.name, 'ticker': c.ticker_symbol, 'exchange': c.exchange,
                          'from_date': from_day, 'to_date': day, 'before': before, 'after': after,
                          'ratio': ratio, 'headline': near[-1][2], 'headline_date': near[-1][1]})
    return found


def format_jump(j: Dict) -> str:
    direction = 'up' if j['ratio'] > 1 else 'down'
    times = j['ratio'] if j['ratio'] > 1 else 1 / j['ratio']
    line = (f"{j['name']} ({(j['exchange'] or '').upper()}:{j['ticker']}, id {j['company_id']}): "
            f"{j['before']:g} on {j['from_date']} to {j['after']:g} on {j['to_date']}, "
            f"{direction} {times:.1f}x")
    if j.get('headline'):
        line += f" [a consolidation headline of {j['headline_date']}: {(j['headline'] or '')[:90]!r}]"
    return line
