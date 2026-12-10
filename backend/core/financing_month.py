"""
The monthly financing report (SEO plan of 2026-12-09: a dated, citable page
of what junior miners raised in a month, with a CSV, an embed and a note for
the trade press; the first covers December 2026 and is due on the first
business day of January).

`build(year, month)` counts the rounds on file, every figure from Financing
rows:

- **Raised** is a round *closed* in the month (`status` closed, the closing
  date inside it). An open round's `closing_date` is the day it expects to
  close, and a round closing in tranches is counted in the month of its
  final closing, with its whole amount.
- **Equity** (`Financing.EQUITY_TYPES`: placements, bought deals, rights
  offerings) is the headline. Loans, royalties and streams, and warrant
  exercises are counted apart and never added to it: twelve loan facilities
  outweighed 187 equity rounds in the six months to December 2026.
- A round on file twice (same company, announced day, amount and closing
  day) counts once (`phrase_of_the_week._once`).
- Amounts are Canadian dollars, as the financing table stores them (a round
  priced in another currency is recorded at the closing day's Bank of Canada
  rate).
- A company's metal is the index's own rule (`index_calc.assign_commodity`),
  as in the year in review.
- **Flow-through**: a round with a flow-through class; its dollars are those
  classes' alone. **LIFE**: `Financing.is_life`.
- **"Up to"**: of the equity rounds closed in the month whose announcing
  release said "up to" an amount, how many closed below, at (within 0.5%)
  or above the amount first announced (Phrase of the Week's reading).
- **Announced** is a round first announced in the month, cancelled ones
  left out, at the amount first announced.

The result is stored once (`MonthlyFinancingReport.data`) and the page shows
that snapshot with its date: a figure quoted from it does not move when a
round is recorded late. `--force` builds it again and stamps `revised_at`.
"""

from __future__ import annotations

import calendar
import statistics
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

SERIES_MONTHS = 12
LARGEST = 10
SIZE_BANDS = [
    ('under_1m', 'Under C$1 million', Decimal(0), Decimal(1_000_000)),
    ('1m_5m', 'C$1 million to C$5 million', Decimal(1_000_000), Decimal(5_000_000)),
    ('5m_25m', 'C$5 million to C$25 million', Decimal(5_000_000), Decimal(25_000_000)),
    ('over_25m', 'C$25 million and over', Decimal(25_000_000), None),
]
EXCHANGE_LABELS = {
    'tsx': 'TSX', 'tsxv': 'TSX Venture', 'cse': 'CSE', 'asx': 'ASX', 'aim': 'AIM',
    'nyse': 'NYSE', 'nyse_american': 'NYSE American', 'nasdaq': 'NASDAQ', 'otc': 'OTC',
}
MONTH_NAMES = list(calendar.month_name)
# What is not equity, in the report's own words (singular, plural).
OTHER_LABELS = {
    'debt': ('loan facility', 'loan facilities'),
    'royalty_stream': ('royalty or stream sale', 'royalty or stream sales'),
    'warrant_exercise': ('warrant exercise', 'warrant exercises'),
    'other': ('other financing', 'other financings'),
}


def month_bounds(year: int, month: int) -> Tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def month_key(year: int, month: int) -> str:
    return f'{year:04d}-{month:02d}'


def parse_month(key: str) -> Tuple[int, int]:
    """'2026-11' -> (2026, 11); ValueError otherwise."""
    parts = (key or '').split('-')
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        raise ValueError(f'not a month: {key!r}')
    year, month = int(parts[0]), int(parts[1])
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise ValueError(f'not a month: {key!r}')
    return year, month


def previous_month(year: int, month: int) -> Tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def month_label(year: int, month: int) -> str:
    return f'{MONTH_NAMES[month]} {year}'


def _money(v) -> float:
    return float(v or 0)


def _closed_in(lo: date, hi: date):
    from core.models import Financing
    from core.phrase_of_the_week import _once

    return _once(
        Financing.objects.filter(is_deleted=False, status='closed',
                                 closing_date__gte=lo, closing_date__lte=hi)
        .select_related('company', 'source_news_flag__news_release')
        .prefetch_related('structures', 'amendments')
    )


def _company(f) -> dict:
    c = f.company
    return {'id': c.id, 'name': c.name, 'slug': getattr(c, 'slug', None),
            'ticker': c.ticker_symbol or None, 'exchange': c.exchange or None}


def _ft_dollars(f) -> Decimal:
    from core.models import FinancingStructure
    return sum(((s.amount or Decimal(0)) for s in f.structures.all()
                if s.kind in FinancingStructure.FLOW_THROUGH_KINDS), Decimal(0))


def _has_ft(f) -> bool:
    from core.models import FinancingStructure
    return any(s.kind in FinancingStructure.FLOW_THROUGH_KINDS for s in f.structures.all())


def _totals(rounds) -> dict:
    return {
        'rounds': len(rounds),
        'amount': _money(sum(((f.amount_raised_usd or Decimal(0)) for f in rounds), Decimal(0))),
        'companies': len({f.company_id for f in rounds}),
    }


def _split(rounds):
    from core.models import Financing
    equity = [f for f in rounds if f.financing_type in Financing.EQUITY_TYPES]
    other = [f for f in rounds if f.financing_type not in Financing.EQUITY_TYPES]
    return equity, other


def _up_to(equity) -> dict:
    """Below / at / above the amount first announced, for the rounds whose
    announcing release said "up to"."""
    from core.phrase_of_the_week import _place, _up_to_release, first_announced

    rows = []
    for f in equity:
        release, words = _up_to_release(f)
        base = first_announced(f) if release is not None else None
        if release is None or not base or not f.amount_raised_usd:
            continue
        ratio = float(f.amount_raised_usd) / float(base)
        rows.append({
            'financing_id': f.id, 'company': _company(f),
            'first_announced': _money(base), 'closed': _money(f.amount_raised_usd),
            'ratio': round(ratio, 4), 'place': _place(ratio),
            'closing_date': f.closing_date.isoformat(),
            'release_url': release.url or f.press_release_url or None,
        })
    places = [r['place'] for r in rows]
    return {
        'rounds': len(rows),
        'below': places.count('below'), 'at': places.count('at'), 'above': places.count('above'),
        'median_ratio': round(statistics.median([r['ratio'] for r in rows]), 4) if rows else None,
        'rows': sorted(rows, key=lambda r: (r['ratio'], r['company']['name'])),
    }


def _series(year: int, month: int) -> List[dict]:
    """Equity and other closings for the `SERIES_MONTHS` months ending with
    this one, oldest first."""
    months = []
    y, m = year, month
    for _ in range(SERIES_MONTHS):
        months.append((y, m))
        y, m = previous_month(y, m)
    months.reverse()
    lo = month_bounds(*months[0])[0]
    hi = month_bounds(year, month)[1]
    by_month: Dict[str, list] = defaultdict(list)
    for f in _closed_in(lo, hi):
        by_month[month_key(f.closing_date.year, f.closing_date.month)].append(f)
    out = []
    for y, m in months:
        equity, other = _split(by_month.get(month_key(y, m), []))
        e, o = _totals(equity), _totals(other)
        out.append({'month': month_key(y, m), 'label': month_label(y, m),
                    'equity_rounds': e['rounds'], 'equity_amount': e['amount'],
                    'other_rounds': o['rounds'], 'other_amount': o['amount']})
    return out


def build(year: int, month: int, today: Optional[date] = None) -> Tuple[dict, dict]:
    """(figures, checks) for one month. Reads only."""
    from django.db.models import Count, Sum

    from core.index_year_review import NOT_ASSIGNED, _metal_label, _metals
    from core.models import Financing
    from core.phrase_of_the_week import _once, first_announced
    from core.trading_calendar import today_et

    today = today or today_et()
    lo, hi = month_bounds(year, month)
    rounds = _closed_in(lo, hi)
    equity, other = _split(rounds)
    type_label = dict(Financing.FINANCING_TYPES)
    metal_of = _metals({f.company_id for f in rounds})

    def grouped(key_of, label_of):
        groups: Dict[str, list] = defaultdict(list)
        for f in equity:
            groups[key_of(f)].append(f)
        rows = [{'key': k, 'label': label_of(k), **_totals(v)} for k, v in groups.items()]
        return sorted(rows, key=lambda r: (-r['amount'], -r['rounds'], r['label']))

    def metal_label(code: str) -> str:
        # A company with no metal on file yet (no flagship, no project
        # metals): said as that, and listed in the checks to be settled.
        return _metal_label(code) if code else 'Not classified'

    by_metal = grouped(lambda f: metal_of.get(f.company_id, NOT_ASSIGNED), metal_label)
    by_exchange = grouped(lambda f: f.company.exchange or '',
                          lambda k: EXCHANGE_LABELS.get(k, k.upper() or 'Not listed'))
    by_type = grouped(lambda f: f.financing_type, lambda k: type_label.get(k, k))

    amounts = sorted((f.amount_raised_usd or Decimal(0)) for f in equity)
    bands = []
    for key, label, floor, ceiling in SIZE_BANDS:
        inside = [a for a in amounts if a >= floor and (ceiling is None or a < ceiling)]
        bands.append({'key': key, 'label': label, 'rounds': len(inside),
                      'amount': _money(sum(inside, Decimal(0)))})

    ft = [f for f in equity if _has_ft(f)]
    life = [f for f in equity if f.is_life]
    other_types = []
    for key in sorted({f.financing_type for f in other}):
        of_type = [f for f in other if f.financing_type == key]
        other_types.append({'key': key, 'label': other_label(key, 2).capitalize(), **_totals(of_type)})
    other_types.sort(key=lambda r: -r['amount'])

    def row(f) -> dict:
        return {
            'financing_id': f.id, 'company': _company(f),
            'metal': metal_label(metal_of.get(f.company_id, NOT_ASSIGNED)),
            'type': f.financing_type,
            # What is not equity goes by the report's own words ("Loan
            # facility"), as its sentences and its CSV say it.
            'type_label': (type_label.get(f.financing_type, f.financing_type)
                           if f.financing_type in Financing.EQUITY_TYPES
                           else other_label(f.financing_type, 1).capitalize()),
            'amount': _money(f.amount_raised_usd),
            'announced_date': f.announced_date.isoformat(),
            'closing_date': f.closing_date.isoformat(),
            'is_life': bool(f.is_life), 'flow_through': _has_ft(f),
            'release_url': f.press_release_url or None,
        }

    by_size = sorted(equity, key=lambda f: (-(f.amount_raised_usd or Decimal(0)), f.id))
    other_by_size = sorted(other, key=lambda f: (-(f.amount_raised_usd or Decimal(0)), f.id))

    announced = _once(
        Financing.objects.filter(is_deleted=False, financing_type__in=Financing.EQUITY_TYPES,
                                 announced_date__gte=lo, announced_date__lte=hi)
        .exclude(status='cancelled').select_related('company').prefetch_related('amendments')
    )
    announced_amount = sum(((first_announced(f) or f.amount_raised_usd or Decimal(0)) for f in announced),
                           Decimal(0))

    series = _series(year, month)
    py, pm = previous_month(year, month)
    previous = next((s for s in series if s['month'] == month_key(py, pm)), None)
    eq = _totals(equity)
    figures = {
        'month': month_key(year, month), 'label': month_label(year, month),
        'from': lo.isoformat(), 'to': hi.isoformat(), 'as_of': today.isoformat(),
        'currency': 'CAD',
        'equity': {**eq,
                   'median': _money(statistics.median(amounts)) if amounts else None,
                   'largest': _money(amounts[-1]) if amounts else None},
        'other': {**_totals(other), 'types': other_types},
        'by_metal': by_metal, 'by_exchange': by_exchange, 'by_type': by_type,
        'size_bands': bands,
        'flow_through': {'rounds': len(ft), 'amount': _money(sum((_ft_dollars(f) for f in ft), Decimal(0))),
                         'share_of_rounds': round(len(ft) / len(equity), 4) if equity else None},
        'life': {**_totals(life), 'share_of_rounds': round(len(life) / len(equity), 4) if equity else None},
        'up_to': _up_to(equity),
        'announced': {'rounds': len(announced), 'amount': _money(announced_amount),
                      'companies': len({f.company_id for f in announced})},
        'largest': [row(f) for f in by_size[:LARGEST]],
        'largest_other': [row(f) for f in other_by_size[:5]],
        'previous': ({'month': previous['month'], 'label': previous['label'],
                      'equity_rounds': previous['equity_rounds'],
                      'equity_amount': previous['equity_amount']} if previous else None),
        'series': series,
    }

    # Checks: the same totals by the database's own sums and what was left
    # out, as the year in review prints them.
    base = Financing.objects.filter(is_deleted=False, status='closed',
                                    closing_date__gte=lo, closing_date__lte=hi)
    agg_eq = base.filter(financing_type__in=Financing.EQUITY_TYPES).aggregate(n=Count('id'), s=Sum('amount_raised_usd'))
    agg_all = base.aggregate(n=Count('id'), s=Sum('amount_raised_usd'))
    open_in_window = (Financing.objects.filter(is_deleted=False, closing_date__gte=lo, closing_date__lte=hi)
                      .exclude(status='closed').values('status').annotate(n=Count('id')).order_by('status'))
    checks = {
        'sql_equity': {'rounds': agg_eq['n'], 'amount': _money(agg_eq['s'])},
        'sql_all': {'rounds': agg_all['n'], 'amount': _money(agg_all['s'])},
        'counted_twice_removed': agg_all['n'] - len(rounds),
        'not_closed_with_a_closing_date_in_month': {r['status']: r['n'] for r in open_in_window},
        'no_release': [f.id for f in equity if not f.press_release_url and not f.source_news_flag_id],
        'no_amount': [f.id for f in rounds if not f.amount_raised_usd],
        'metal_not_assigned': [f.company.name for f in equity
                               if metal_of.get(f.company_id, NOT_ASSIGNED) == NOT_ASSIGNED],
        'bands_add_up': sum(b['rounds'] for b in bands) == len(equity),
    }
    return figures, checks


# ---------------------------------------------------------------------------
# Words made here, so the page, the CSV, the picture and the press note agree.
# ---------------------------------------------------------------------------

def fmt_money(amount: float) -> str:
    """C$1.23 billion / C$412.3 million / C$850,000."""
    a = float(amount or 0)
    if a >= 1_000_000_000:
        return f'C${a / 1_000_000_000:.2f} billion'
    if a >= 1_000_000:
        return f'C${a / 1_000_000:.1f} million'
    return f'C${a:,.0f}'


def fmt_short(amount: float) -> str:
    """C$1.23B / C$412M / C$4.6M / C$850K: titles and tables."""
    a = float(amount or 0)
    if a >= 1_000_000_000:
        return f'C${a / 1_000_000_000:.2f}B'
    if a >= 100_000_000:
        return f'C${a / 1_000_000:.0f}M'
    if a >= 1_000_000:
        return f'C${a / 1_000_000:.1f}M'
    if a >= 1_000:
        return f'C${a / 1_000:.0f}K'
    return f'C${a:,.0f}'


def _rounds(n: int, noun: str = 'equity round') -> str:
    return f'{n} {noun}' + ('' if n == 1 else 's')


def other_label(key: str, n: int) -> str:
    one, many = OTHER_LABELS.get(key, (key.replace('_', ' '), key.replace('_', ' ') + 's'))
    return one if n == 1 else many


def title(figures: dict) -> str:
    eq = figures['equity']
    return (f"Junior Mining Financings, {figures['label']}: "
            f"{_rounds(eq['rounds'], 'Equity Round')}, {fmt_short(eq['amount'])}")


def summary_lines(figures: dict) -> List[str]:
    """The report in sentences: the page's lead, the press note's body and
    the description are cut from these."""
    eq, other = figures['equity'], figures['other']
    label = figures['label']
    lines = [
        f"In {label}, {eq['companies']} junior mining compan{'y' if eq['companies'] == 1 else 'ies'} "
        f"on file closed {_rounds(eq['rounds'])} for {fmt_money(eq['amount'])}."
    ]
    if eq['rounds'] and eq.get('median'):
        lines.append(f"The median round was {fmt_money(eq['median'])}; the largest, {fmt_money(eq['largest'])}.")
    prev = figures.get('previous')
    if prev and prev['equity_rounds']:
        lines.append(f"{prev['label']} had {_rounds(prev['equity_rounds'])} for {fmt_money(prev['equity_amount'])}.")
    if other['rounds']:
        parts = [f"{t['rounds']} {other_label(t['key'], t['rounds'])} ({fmt_money(t['amount'])})"
                 for t in other['types']]
        lines.append('Counted separately and not in those totals: ' + '; '.join(parts) + '.')
    ft, life = figures['flow_through'], figures['life']
    if eq['rounds']:
        lines.append(
            f"{ft['rounds']} of the {eq['rounds']} equity rounds sold a flow-through class "
            f"({fmt_money(ft['amount'])} of flow-through securities), and {life['rounds']} "
            f"used the Listed Issuer Financing Exemption ({fmt_money(life['amount'])})."
        )
    up = figures['up_to']
    if up['rounds']:
        lines.append(
            f"Of the {up['rounds']} closed rounds that were announced as \"up to\" an amount, "
            f"{up['below']} closed below the amount first announced, {up['at']} at it and {up['above']} above it."
        )
    return lines


def press_note(figures: dict, page_url: str) -> dict:
    """The monthly note to trade press as the plan words it (owner's send:
    nothing here sends it)."""
    eq, other, up = figures['equity'], figures['other'], figures['up_to']
    loans = next((t for t in other['types'] if t['key'] == 'debt'), None)
    subject = (f"{figures['label'].split()[0]} junior mining financings: "
               f"{_rounds(eq['rounds'])}, {fmt_short(eq['amount'])}")
    body = [
        '{Name}, {one line on their recent piece}.',
        '',
        'We record every financing the junior miners we cover announce, from their own releases. '
        f"{figures['label']}: {_rounds(eq['rounds'])} raised {fmt_money(eq['amount'])}"
        + (f"; {loans['rounds']} {other_label('debt', loans['rounds'])} "
           f"({fmt_money(loans['amount'])}) counted separately" if loans else '')
        + '.',
    ]
    if up['rounds']:
        body.append(f"Of the \"up to\" rounds that closed, {up['below']} closed below the first amount, "
                    f"{up['at']} at it, {up['above']} above.")
    body += [
        f'Chart, free to embed with a link, the method and every row: {page_url}',
        '',
        'The Editor, Junior Mining Intelligence',
        '[CASL footer, opt-out line]',
    ]
    return {'subject': subject, 'body': '\n'.join(body)}


def csv_rows(figures: dict) -> List[List[str]]:
    """The summary as rows of (section, item, rounds, amount in C$)."""
    eq, other = figures['equity'], figures['other']
    rows = [['section', 'item', 'rounds', 'amount_cad'],
            ['equity', 'all equity rounds closed', eq['rounds'], f"{eq['amount']:.2f}"],
            ['equity', 'companies', eq['companies'], ''],
            ['equity', 'median round', '', f"{eq['median']:.2f}" if eq.get('median') else ''],
            ['equity', 'largest round', '', f"{eq['largest']:.2f}" if eq.get('largest') else '']]
    for t in other['types']:
        rows.append(['not equity (counted separately)', t['label'], t['rounds'], f"{t['amount']:.2f}"])
    for name in ('by_metal', 'by_exchange', 'by_type', 'size_bands'):
        for r in figures[name]:
            rows.append([name.replace('_', ' '), r['label'], r['rounds'], f"{r['amount']:.2f}"])
    ft, life, up, ann = figures['flow_through'], figures['life'], figures['up_to'], figures['announced']
    rows += [
        ['flow-through', 'rounds with a flow-through class', ft['rounds'], f"{ft['amount']:.2f}"],
        ['LIFE', 'rounds under the Listed Issuer Financing Exemption', life['rounds'], f"{life['amount']:.2f}"],
        ['up to', 'closed below the amount first announced', up['below'], ''],
        ['up to', 'closed at the amount first announced', up['at'], ''],
        ['up to', 'closed above the amount first announced', up['above'], ''],
        ['announced', 'equity rounds first announced in the month', ann['rounds'], f"{ann['amount']:.2f}"],
    ]
    for s in figures['series']:
        rows.append(['equity by month', s['month'], s['equity_rounds'], f"{s['equity_amount']:.2f}"])
    for s in figures['series']:
        rows.append(['not equity by month', s['month'], s['other_rounds'], f"{s['other_amount']:.2f}"])
    return [[str(c) for c in r] for r in rows]


# ---------------------------------------------------------------------------
# Storing and serving
# ---------------------------------------------------------------------------

def month_due(today: date) -> Optional[Tuple[int, int]]:
    """The month whose report is due today: the one before, when today is
    the month's first trading day (January 4, 2027 for December 2026: the
    1st is a holiday and a Friday). None on any other day."""
    from core.trading_calendar import is_trading_day

    if not is_trading_day(today):
        return None
    day = today.replace(day=1)
    while day < today:
        if is_trading_day(day):
            return None
        day = day.fromordinal(day.toordinal() + 1)
    return previous_month(today.year, today.month)


def store(year: int, month: int, today: Optional[date] = None, force: bool = False):
    """(report, created). The first call freezes the month; a later one
    returns what is stored unless `force`, which builds it again and stamps
    `revised_at`."""
    from django.utils import timezone

    from core.models import MonthlyFinancingReport

    first = date(year, month, 1)
    existing = MonthlyFinancingReport.objects.filter(month=first).first()
    if existing and not force:
        return existing, False
    figures, checks = build(year, month, today=today)
    if existing:
        existing.data = figures
        existing.checks = checks
        existing.revised_at = timezone.now()
        existing.save(update_fields=['data', 'checks', 'revised_at'])
        return existing, False
    report = MonthlyFinancingReport.objects.create(month=first, data=figures, checks=checks)
    return report, True


def weeks_in(year: int, month: int) -> List[str]:
    """The weekly roundups whose week ends inside the month, oldest first."""
    from core.models import WeeklyIndustryReport

    lo, hi = month_bounds(year, month)
    return [d.isoformat() for d in
            WeeklyIndustryReport.objects.filter(status='completed', week_ending__gte=lo, week_ending__lte=hi)
            .order_by('week_ending').values_list('week_ending', flat=True)]


def toronto_iso(moment) -> Optional[str]:
    """A stored instant as an ISO string on Toronto's clock. The page prints
    the day it reads from the string's first ten characters: served in UTC,
    a report revised at 7:24 PM on December 9 said "revised December 10"
    (2026-12-09; the droplet is a day ahead from 7 PM in winter)."""
    if not moment:
        return None
    from django.utils import timezone
    return timezone.localtime(moment).isoformat()


def public_payload(report) -> dict:
    """The snapshot as the page reads it, with the words made from it."""
    figures = dict(report.data or {})
    year, month = report.month.year, report.month.month
    return {
        **figures,
        'generated_at': toronto_iso(report.generated_at),
        'revised_at': toronto_iso(report.revised_at),
        'title': title(figures),
        'summary': summary_lines(figures),
        'weeks': weeks_in(year, month),
    }


def page_url(year: int, month: int) -> str:
    return f'https://juniorminingintelligence.com/reports/financings/{month_key(year, month)}'
