"""The JMI's year in review (growth plan week 3, 2026-12-04).

One page a year, /indexes/<year>, for writers' year-end issues and the
index's own record: the five indexes' levels, the members that moved the
master since it went live, the financings closed in the year and the
technical reports dated in it. `build()` reads the tables; the command
(`manage.py index_year_review`) prints every figure, stores the snapshot on
`IndexYearReview` with --apply, and publishes it with --publish. The page
shows the stored snapshot, never the live tables.

Rules the page keeps (the owner's, 2026-12-04):
- An index return in the year is said beside "live since Oct 13": levels
  before `live_from` were reconstructed from stored closes with today's
  share counts, so the change from the base to `live_from` is given apart
  and labelled reconstructed.
- What moved the master is given since `live_from` only. Since the base,
  the members' points explained -443.81 of a -396.97 change on 2026-12-04
  (reconstitutions are no member's move, and the spells carry today's share
  counts), and a member's price change over the whole window is not its
  change inside the index (Aldebaran added 4.32 points while its price fell
  14.4%). A member whose price is held for review is not named, as in the
  Monday post.
- Financings: closed rounds only (`status` closed, closing date in the
  year up to `through`): an open round's `closing_date` is the day it
  expects to close. Equity rounds (Financing.EQUITY_TYPES) are given apart
  from debt, royalties and streams, warrant exercises and other kinds:
  together they would read as money raised from investors (gold's
  C$6.18B was C$3.32B of equity on 2026-12-04). Amounts are each round's
  own figure as recorded (C$ by the recording convention).
- A company's metal is the index's own rule (`index_calc.assign_commodity`),
  for financings and reports alike.
- Technical reports by the date they carry (`Document.document_date`), not
  the day they were filed here: the catalogue itself was built in 2026.
- No TMX insider figures: the page is syndicated.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

TOP = 5
LARGEST_ROWS = 15
REPORT_TYPES = ('ni43101', 'pea', 'technical_report')
# Two reports of one company with one date whose chunk counts are this close
# are one report stored twice (a second address, the SEDAR+ copy beside the
# company's PDF). On 2026-12-04, 7 of the 8 such pairs dated 2026 were copies
# (125/125, 122/120, 281/280, 171/171, 158/158, 209/208, 171/171 chunks) and
# the eighth two reports (Erdene's Altan Nar and Ulaan, 138/96).
COPY_CHUNK_SLACK = 2
NOT_ASSIGNED = ''


def _ratio(a, b) -> Optional[float]:
    """b / a - 1, rounded to six places; None without both."""
    if a is None or b is None or Decimal(a) <= 0:
        return None
    return round(float(Decimal(b) / Decimal(a) - 1), 6)


def _money(v) -> float:
    return round(float(v or 0), 2)


def _value_on_or_before(idx, day: date):
    from core.models import IndexValue
    return IndexValue.objects.filter(index=idx, date__lte=day).order_by('-date').first()


def _point(v) -> Optional[dict]:
    return {'date': v.date.isoformat(), 'level': round(float(v.level), 2), 'status': v.status} if v else None


def default_through(year: int) -> Optional[date]:
    """The master's last value in the year: the last close covered."""
    from core.models import IndexDefinition, IndexValue
    from core.models.indexes import MASTER_CODE
    v = (IndexValue.objects.filter(index__code=MASTER_CODE, date__lte=date(year, 12, 31))
         .order_by('-date').first())
    if v is None or not IndexDefinition.objects.filter(code=MASTER_CODE).exists():
        return None
    return v.date


def levels(through: date) -> List[dict]:
    """Each published index: its base, its level on `live_from` and on
    `through`, the change between them (the live year), the reconstructed
    change from the base to `live_from`, and the live window's low and
    high."""
    from core.models import IndexValue
    from core.index_calc import ensure_definitions

    out = []
    for idx in ensure_definitions():
        if not idx.is_published:
            continue
        end = _value_on_or_before(idx, through)
        if end is None:
            continue
        base = IndexValue.objects.filter(index=idx, date__gte=idx.base_date).order_by('date').first()
        live = _value_on_or_before(idx, idx.live_from) if idx.live_from else None
        window = IndexValue.objects.filter(index=idx, date__lte=through)
        if idx.live_from:
            window = window.filter(date__gte=idx.live_from)
        low = window.order_by('level', 'date').first()
        high = window.order_by('-level', 'date').first()
        out.append({
            'code': idx.code, 'name': idx.name, 'is_master': idx.is_master,
            'commodity': idx.commodity,
            'base_date': idx.base_date.isoformat(), 'base_value': round(float(idx.base_value), 2),
            'live_from': idx.live_from.isoformat() if idx.live_from else None,
            'base': _point(base), 'live': _point(live), 'end': _point(end),
            'change_live': _ratio(live.level, end.level) if live else None,
            'change_reconstructed': _ratio(base.level, live.level) if base and live else None,
            'low': _point(low), 'high': _point(high),
            'members': end.constituents,
            'equal_weighted': end.constituents < idx.equal_weight_below,
        })
    return out


def history(through: date) -> Optional[dict]:
    """The master's levels from its base to `through`, in the shape the
    index pages' chart reads (IndexHistory), frozen with the snapshot."""
    from core.models import IndexDefinition, IndexEvent, IndexValue
    from core.models.indexes import MASTER_CODE

    idx = IndexDefinition.objects.filter(code=MASTER_CODE, is_published=True).first()
    if idx is None:
        return None
    values = (IndexValue.objects.filter(index=idx, date__gte=idx.base_date, date__lte=through)
              .order_by('date').values_list('date', 'level', 'status'))
    return {
        'code': idx.code, 'name': idx.name, 'base_date': idx.base_date.isoformat(),
        'base_value': float(idx.base_value),
        'live_from': idx.live_from.isoformat() if idx.live_from else None,
        'values': [{'date': d.isoformat(), 'level': round(float(lv), 6), 'status': st} for d, lv, st in values],
        'events': [
            {'date': e.date.isoformat(), 'kind': e.kind}
            for e in IndexEvent.objects.filter(index=idx, date__gte=idx.base_date, date__lte=through,
                                               kind__in=('base', 'reconstitution')).order_by('date')
        ],
        'metal': None,
    }


def contributors(through: date) -> Optional[dict]:
    """The members that added and took the most points from the master
    between `live_from` and `through` (index_calc.contributions), less any
    whose price is held for review; five each way, with each one's price
    change over the window as a ratio."""
    from core import index_calc as ic
    from core.models import IndexConstituent, IndexDefinition
    from core.models.indexes import MASTER_CODE

    idx = IndexDefinition.objects.filter(code=MASTER_CODE, is_published=True).first()
    if idx is None or idx.live_from is None:
        return None
    moved = ic.contributions(idx, idx.live_from, through, top=50)
    if not moved:
        return None
    held = set(IndexConstituent.objects.filter(index=idx, effective_to__isnull=True, held_price__isnull=False)
               .values_list('company_id', flat=True))

    def keep(items: list) -> list:
        return [{'company_id': i['company_id'], 'name': i['name'], 'ticker': i['ticker'], 'path': i['path'],
                 'points': i['points'],
                 'price_change': round(i['ret_pct'] / 100, 6) if i['ret_pct'] is not None else None}
                for i in items if i['company_id'] not in held][:TOP]

    return {
        'from': moved['from'], 'to': moved['to'],
        'level_from': moved['level_from'], 'level_to': moved['level_to'],
        'change_points': moved['change_points'], 'explained_points': moved['explained_points'],
        'up': keep(moved['up']), 'down': keep(moved['down']),
        'held_left_out': len(held),
    }


def _metals(company_ids) -> Dict[int, str]:
    """company id -> its metal by the index's rule ('' when none)."""
    from core import index_calc as ic
    from core.models import Company, Project

    projects = defaultdict(list)
    for p in Project.objects.filter(company_id__in=company_ids):
        projects[p.company_id].append(p)
    return {c.id: ic.assign_commodity(c, projects[c.id])[0] or NOT_ASSIGNED
            for c in Company.objects.filter(id__in=company_ids)}


def _metal_label(code: str) -> str:
    from core.models import Project
    return dict(Project.COMMODITY_TYPES).get(code, code.replace('_', ' ').title()) if code else 'Not assigned'


def financings(year: int, through: date) -> Tuple[dict, dict]:
    """(figures, checks) for the rounds closed from Jan 1 to `through`."""
    from django.db.models import Count, Sum

    from core.models import Financing

    start = date(year, 1, 1)
    window = dict(closing_date__gte=start, closing_date__lte=through)
    qs = list(Financing.objects.filter(is_deleted=False, status='closed', **window)
              .select_related('company').order_by('-amount_raised_usd', 'id'))
    metal_of = _metals({f.company_id for f in qs})
    type_label = dict(Financing.FINANCING_TYPES)

    by_metal: Dict[str, dict] = {}
    equity = {'rounds': 0, 'amount': Decimal(0), 'companies': set()}
    other = {'rounds': 0, 'amount': Decimal(0), 'companies': set()}
    other_types: Dict[str, dict] = {}
    no_amount = []
    for f in qs:
        amount = f.amount_raised_usd or Decimal(0)
        if f.amount_raised_usd is None:
            no_amount.append(f.id)
        m = metal_of.get(f.company_id, NOT_ASSIGNED)
        row = by_metal.setdefault(m, {'metal': m, 'label': _metal_label(m),
                                      'equity_rounds': 0, 'equity_amount': Decimal(0), 'equity_companies': set(),
                                      'other_rounds': 0, 'other_amount': Decimal(0)})
        if f.financing_type in Financing.EQUITY_TYPES:
            row['equity_rounds'] += 1
            row['equity_amount'] += amount
            row['equity_companies'].add(f.company_id)
            equity['rounds'] += 1
            equity['amount'] += amount
            equity['companies'].add(f.company_id)
        else:
            row['other_rounds'] += 1
            row['other_amount'] += amount
            other['rounds'] += 1
            other['amount'] += amount
            other['companies'].add(f.company_id)
            t = other_types.setdefault(f.financing_type, {'type': f.financing_type,
                                                          'label': type_label.get(f.financing_type, f.financing_type),
                                                          'rounds': 0, 'amount': Decimal(0)})
            t['rounds'] += 1
            t['amount'] += amount

    metals = sorted(by_metal.values(), key=lambda r: (-r['equity_amount'], -r['other_amount'], r['label']))
    figures = {
        'from': start.isoformat(), 'to': through.isoformat(),
        'equity': {'rounds': equity['rounds'], 'amount': _money(equity['amount']),
                   'companies': len(equity['companies'])},
        'other': {'rounds': other['rounds'], 'amount': _money(other['amount']),
                  'companies': len(other['companies'])},
        'other_types': [{**t, 'amount': _money(t['amount'])}
                        for t in sorted(other_types.values(), key=lambda t: -t['amount'])],
        'by_metal': [{
            'metal': r['metal'], 'label': r['label'],
            'equity_rounds': r['equity_rounds'], 'equity_amount': _money(r['equity_amount']),
            'equity_companies': len(r['equity_companies']),
            'other_rounds': r['other_rounds'], 'other_amount': _money(r['other_amount']),
        } for r in metals],
    }

    # Checks: the same totals by the database's own sums, what was left out
    # and why, and the largest rows to read one by one.
    base = Financing.objects.filter(is_deleted=False, status='closed', **window)
    agg_all = base.aggregate(n=Count('id'), s=Sum('amount_raised_usd'))
    agg_eq = base.filter(financing_type__in=Financing.EQUITY_TYPES).aggregate(n=Count('id'), s=Sum('amount_raised_usd'))
    open_in_window = (Financing.objects.filter(is_deleted=False, **window).exclude(status='closed')
                      .values('status').annotate(n=Count('id')).order_by('status'))
    checks = {
        'sql_all': {'rounds': agg_all['n'], 'amount': _money(agg_all['s'])},
        'sql_equity': {'rounds': agg_eq['n'], 'amount': _money(agg_eq['s'])},
        'grouped_all': {'rounds': equity['rounds'] + other['rounds'],
                        'amount': _money(equity['amount'] + other['amount'])},
        'grouped_equity': {'rounds': equity['rounds'], 'amount': _money(equity['amount'])},
        'left_out': {
            'not_closed_with_a_closing_date_in_window': {r['status']: r['n'] for r in open_in_window},
            'deleted_in_window': Financing.objects.filter(is_deleted=True, **window).count(),
            'closed_with_no_amount': no_amount,
        },
        'largest': [{
            'id': f.id, 'company': f.company.name, 'ticker': f.company.ticker_symbol,
            'metal': metal_of.get(f.company_id, NOT_ASSIGNED), 'type': f.financing_type,
            'amount': _money(f.amount_raised_usd), 'announced': f.announced_date.isoformat(),
            'closed': f.closing_date.isoformat(), 'release': f.press_release_url,
        } for f in qs[:LARGEST_ROWS]],
    }
    return figures, checks


def reports(year: int, through: date) -> Tuple[dict, dict]:
    """(figures, checks) for the NI 43-101 reports and PEAs dated from
    Jan 1 to `through`, by the company's metal. A copy of a report already
    counted (COPY_CHUNK_SLACK) is counted once and listed in the checks."""
    from django.db.models import Count

    from core.models import Document

    start = date(year, 1, 1)
    rows = list(Document.objects.filter(document_type__in=REPORT_TYPES, document_date__gte=start,
                                        document_date__lte=through)
                .annotate(n_chunks=Count('chunks'))
                .select_related('company').order_by('document_date', 'id'))
    qs, copies = [], []
    kept_on = defaultdict(list)
    for d in rows:
        key = (d.company_id, d.document_date)
        twin = next((k for k in kept_on[key]
                     if d.n_chunks and k.n_chunks and abs(k.n_chunks - d.n_chunks) <= COPY_CHUNK_SLACK), None)
        if twin is not None:
            copies.append({'counted': twin.id, 'copy': d.id, 'chunks': [twin.n_chunks, d.n_chunks]})
            continue
        kept_on[key].append(d)
        qs.append(d)
    metal_of = _metals({d.company_id for d in qs})
    by_metal: Dict[str, dict] = {}
    by_type: Dict[str, int] = defaultdict(int)
    for d in qs:
        m = metal_of.get(d.company_id, NOT_ASSIGNED)
        row = by_metal.setdefault(m, {'metal': m, 'label': _metal_label(m), 'reports': 0, 'companies': set()})
        row['reports'] += 1
        row['companies'].add(d.company_id)
        by_type[d.document_type] += 1
    figures = {
        'from': start.isoformat(), 'to': through.isoformat(),
        'reports': len(qs), 'companies': len({d.company_id for d in qs}),
        'by_type': dict(sorted(by_type.items())),
        'undated_on_file': Document.objects.filter(document_type__in=REPORT_TYPES,
                                                   document_date__isnull=True).count(),
        'by_metal': [{'metal': r['metal'], 'label': r['label'], 'reports': r['reports'],
                      'companies': len(r['companies'])}
                     for r in sorted(by_metal.values(), key=lambda r: (-r['reports'], r['label']))],
    }
    seen = defaultdict(list)
    for d in qs:
        seen[(d.company_id, d.document_date)].append(d.id)
    checks = {
        'sql_count': Document.objects.filter(document_type__in=REPORT_TYPES, document_date__gte=start,
                                             document_date__lte=through).count(),
        'copies_counted_once': copies,
        'same_company_same_date_counted_apart': [ids for ids in seen.values() if len(ids) > 1],
        'rows': [{'id': d.id, 'company': d.company.name, 'metal': metal_of.get(d.company_id, NOT_ASSIGNED),
                  'type': d.document_type, 'date': d.document_date.isoformat(), 'chunks': d.n_chunks,
                  'title': d.title}
                 for d in qs],
    }
    return figures, checks


def build(year: int, through: Optional[date] = None) -> Tuple[dict, dict]:
    """(snapshot, checks). `through` defaults to the master's last value in
    the year; it can be no later than Dec 31."""
    through = through or default_through(year)
    if through is None:
        raise ValueError('no index value in that year')
    if through > date(year, 12, 31) or through < date(year, 1, 1):
        raise ValueError(f'{through} is not in {year}')
    lv = levels(through)
    moved = contributors(through)
    fin, fin_checks = financings(year, through)
    rep, rep_checks = reports(year, through)
    snapshot = {
        'year': year, 'through': through.isoformat(),
        'levels': lv, 'history': history(through), 'contributors': moved,
        'financings': fin, 'reports': rep,
    }
    checks = {'levels': _level_checks(lv), 'contributors': _contributor_checks(moved),
              'financings': fin_checks, 'reports': rep_checks}
    return snapshot, checks


def _level_checks(lv: List[dict]) -> List[dict]:
    """Each level read again by its exact date, and each change worked out
    from those reads."""
    from core.models import IndexValue

    out = []
    for r in lv:
        row = {'code': r['code']}
        for k in ('base', 'live', 'end'):
            p = r[k]
            if p:
                again = IndexValue.objects.get(index__code=r['code'], date=p['date'])
                row[k] = {'date': p['date'], 'stored': p['level'], 'read_again': round(float(again.level), 2),
                          'status': again.status}
        if r['live'] and r['end']:
            row['change_live_again'] = round(r['end']['level'] / r['live']['level'] - 1, 4)
        out.append(row)
    return out


def _contributor_checks(moved: Optional[dict]) -> dict:
    if not moved:
        return {}
    return {'change_points': moved['change_points'], 'explained_points': moved['explained_points'],
            'gap': round(moved['change_points'] - moved['explained_points'], 2),
            'held_left_out': moved['held_left_out']}
