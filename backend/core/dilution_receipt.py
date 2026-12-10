"""The Dilution Receipt (2026-12-04, the Socrates Personality Layer doc,
section 4; rollout 3): a company's closed rounds as a till receipt, oldest
first, each with the securities it issued and the price paid, all in today's
shares, and the totals under them.

What the picture at /embed/receipt/<company id> and the page
/investor-tools/dilution-tracker/receipt/<company id> print. The personality
is the receipt itself; every line is a row on file and the arithmetic is the
reader's to redo.

Rules it keeps:

- `Financing.securities_issued`, never the flat `shares_issued` (the first
  class alone), restated through core/share_terms.py as the Dilution Tracker
  restates them. A consolidation prints as a line of its own.
- A round counts in the totals only when it is closed, has a count on file
  that agrees with its amount and price (the Warrant Radar's sanity check),
  and has a release or a source flag behind it. Any other round is printed
  with the reason and left out of every total (seven seeded rounds with no
  release were quoted as history until 2026-11-27).
- No "shares then" and no "other issuance" line: no history of share counts
  is stored (ShareCountSnapshot begins with the index in October 2026 and
  covers its members on review days only). The receipt states the rounds on
  file against today's count, which is the Dilution Tracker's own reading.
  The doc's 20% hold on "Other" has nothing to read; in its place the
  receipt is HELD (no picture) when the rounds on file exceed today's count
  or a release in the window names a consolidation that is not on record:
  either way something is missing.
- Warrants are the live classes of the counted rounds (the Warrant Radar's
  `_warrant_classes`), in today's shares; "about" when a class has no
  warrants-per-unit on file and the radar's half-warrant assumption is used.
- Amounts are the rounds' recorded amounts, which the owner's convention
  keeps in Canadian dollars.
- Subscription receipts still in escrow (`Financing.receipts_in_escrow`, the
  owner's choice of 2026-12-10) are not shares yet: such a round is printed
  with "receipts in escrow" and left out of every total, and a company whose
  only rounds are in escrow has no receipt (Luca's C$211M of receipts for its
  Cozamin purchase read as 76.4% of today's count).
- A round dated before a consolidation and sold in the new shares
  (subscription receipts: Strike Point's C$190M of 2026-09-09, a month
  before its 10:1) is not restated; it is starred and a note says so, since
  it sits above a line that reads "lines above restated".
- Every word the picture and the page print is made here (`header`, each
  line's `*_text`, `totals_lines`, `summary`, `caption`), so the picture,
  the page and a share cannot disagree; the frontend only draws.
"""
from datetime import date
from decimal import Decimal
from typing import List, Optional

# Rounds printed line by line; older ones fold into one line above them.
MAX_LINES = 16
SHARE_TYPES = ('private_placement', 'bought_deal', 'rights_offering', 'warrant_exercise', 'other')
TYPE_LABELS = {
    'private_placement': 'Placement', 'bought_deal': 'Bought deal', 'rights_offering': 'Rights offering',
    'warrant_exercise': 'Warrant exercise', 'other': 'Other issue',
}
KIND_LABELS = {'wc_shares': 'Shares', 'wc_units': 'Units'}
EXCHANGE_LABELS = {'tsx': 'TSX', 'tsxv': 'TSXV', 'cse': 'CSE', 'asx': 'ASX', 'nyse': 'NYSE', 'nasdaq': 'NASDAQ'}
SOURCE_LABELS = {'tmx': 'TMX', 'yahoo': 'Yahoo', 'admin': 'on file', 'filing': 'filing'}
FOOTER = "THANK YOU FOR YOUR PARTICIPATION"
BRAND = "JUNIOR MINING INTELLIGENCE"
TITLE = "DILUTION RECEIPT"
COLUMNS = ['DATE', 'ROUND', 'SHARES', 'PRICE']
NEW_SHARES_NOTE = "* Sold in post-consolidation shares before the consolidation took effect; not restated."
AVERAGE_NOTE = "~ An average over the round's classes of security."
ESCROW = 'receipts in escrow'
ESCROW_NOTE = "Subscription receipts in escrow are not yet shares; they count once they convert."
MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
MONTHS_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
               'October', 'November', 'December']


def _mon_year(d: date) -> str:
    return f'{MONTHS[d.month - 1]} {d.year}'


def _day(d: date) -> str:
    return f'{MONTHS[d.month - 1]} {d.day}, {d.year}'


def price_text(price) -> str:
    """"1.25", "0.60", "0.025", "0.0525": two decimals, up to four where the
    price has them (a C$0.025 unit printed as 0.03 would not reproduce the
    round's amount)."""
    if price is None:
        return ''
    whole, _, frac = f'{float(price):.4f}'.partition('.')
    return f"{whole}.{frac.rstrip('0').ljust(2, '0')}"


def money_text(amount: float, currency: str = 'C$') -> str:
    """"C$21.1M", "C$1.2B", "C$735,000"."""
    amount = float(amount or 0)
    if amount >= 1_000_000_000:
        return f'{currency}{amount / 1_000_000_000:.1f}B'
    if amount >= 1_000_000:
        return f'{currency}{amount / 1_000_000:.1f}M'
    return f'{currency}{amount:,.0f}'


def _plural(n: int, word: str) -> str:
    return f'{n} {word}' if n == 1 else f'{n} {word}s'


def _ratio_label(ratio) -> str:
    if ratio is None:
        return 'wts'
    r = float(ratio)
    if r == 1:
        return '1 wt'
    if r == 0.5:
        return '1/2 wt'
    return f'{r:g} wt'


def _class_label(structure) -> str:
    name = KIND_LABELS.get(structure.kind) or ('FT units' if structure.is_units else 'FT shares')
    if structure.is_units:
        return f'{name}, {_ratio_label(structure.warrants_per_unit)}'
    return name


def round_label(fin) -> str:
    """"Units, 1 wt", "FT shares", "Units, 1/2 wt + FT shares": the classes
    the round sold, or its type when it has no structure rows."""
    labels = []
    for s in fin.structures.all():
        label = _class_label(s)
        if label not in labels:
            labels.append(label)
    if not labels:
        base = TYPE_LABELS.get(fin.financing_type, 'Round')
        return f'{base}, wts' if fin.has_warrants and fin.financing_type != 'warrant_exercise' else base
    if len(labels) > 2:
        return f'{labels[0]} + {len(labels) - 1} more'
    return ' + '.join(labels)


def _price(fin, original: int, restated: int):
    """(price in today's shares, True when it is an average over classes)."""
    structures = [s for s in fin.structures.all() if s.price]
    average = False
    if len({s.price for s in structures}) > 1 and fin.amount_raised_usd and original:
        price, average = Decimal(fin.amount_raised_usd) / Decimal(original), True
    elif structures:
        price = Decimal(structures[0].price)
    elif fin.price_per_share:
        price = Decimal(fin.price_per_share)
    else:
        return None, False
    if original and restated and original != restated:
        price = price * Decimal(original) / Decimal(restated)
    return float(round(price, 4)), average


def _has_release(fin) -> bool:
    return bool((fin.press_release_url or '').strip() or fin.source_news_flag_id
                or len(fin.source_flag.all()))


def _live_warrants(fin, original: int, restated: int, today: date):
    """(warrants in today's shares, True when a ratio was assumed)."""
    from core.views.warrant_radar import DEFAULT_WARRANT_COVERAGE, _warrant_classes

    total, assumed = 0, False
    for _key, units, ratio, on_file, strike, expiry in _warrant_classes(fin, DEFAULT_WARRANT_COVERAGE, today):
        if not units or strike is None or expiry is None or expiry < today:
            continue
        if not fin.structures.all() and not fin.has_warrants:
            continue
        warrants = int(units * ratio)
        if original and restated and original != restated:
            warrants = int(warrants * restated / original)
        total += warrants
        assumed = assumed or not on_file
    return total, assumed


def listing(company) -> str:
    if not company.ticker_symbol:
        return ''
    exchange = EXCHANGE_LABELS.get((company.exchange or '').lower(), (company.exchange or '').upper())
    return f'{exchange}: {company.ticker_symbol}' if exchange else company.ticker_symbol


def receipt_data(company, today: Optional[date] = None) -> dict:
    """What the receipt prints. Always a dict: `reason` when there is no
    receipt (nothing to itemise, or held because something is missing),
    else the lines and the totals."""
    from core.models import Financing
    from core.share_terms import current_counts, financing_day, unrecorded_consolidation_releases
    from core.trading_calendar import today_et
    from core.views.warrant_radar import _units_look_sane

    today = today or today_et()
    base = {'company': {'id': company.id, 'name': company.name, 'ticker': company.ticker_symbol or '',
                        'listing': listing(company), 'path': company.profile_path}}
    financings = [f for f in (Financing.objects.filter(company=company, is_deleted=False, status='closed',
                                                       financing_type__in=SHARE_TYPES)
                              .prefetch_related('structures', 'source_flag'))
                  if financing_day(f)]
    financings.sort(key=lambda f: (financing_day(f), f.id))
    if not financings:
        return {**base, 'reason': 'no_rounds'}
    shares_out = company.shares_outstanding
    if not shares_out:
        return {**base, 'reason': 'no_share_count'}
    in_current_terms, known = current_counts(company.id, financings)
    first_day = financing_day(financings[0])

    rounds: List[dict] = []
    from_rounds = gross = warrants = 0
    warrants_assumed = False
    for f in financings:
        original = f.securities_issued or 0
        restated = in_current_terms.get(f.id) or 0
        price, average = _price(f, original, restated)
        note = ''
        if f.receipts_in_escrow:
            note = ESCROW
        elif not _has_release(f):
            note = 'no release on file'
        elif not restated:
            note = 'count not on file'
        elif not _units_look_sane(f):
            note = 'count under review'
        counted = not note
        if counted:
            from_rounds += restated
            gross += float(f.amount_raised_usd or 0)
            live, assumed = _live_warrants(f, original, restated, today)
            warrants += live
            warrants_assumed = warrants_assumed or (assumed and live > 0)
        was_restated = bool(original and restated and original != restated)
        rounds.append({
            'kind': 'round', 'financing_id': f.id, 'date': financing_day(f).isoformat(), 'label': round_label(f),
            'shares': restated or None, 'price': price, 'price_average': average,
            'restated': was_restated,
            # Dated in a consolidation's old-share days and left as issued:
            # sold in the new shares (share_terms.priced_in_new_shares).
            'new_shares': bool(restated and not was_restated
                               and any(financing_day(f) <= through for _a, _b, through in known)),
            'counted': counted, 'note': note, 'url': (f.press_release_url or '').strip() or None,
        })

    counted = [r for r in rounds if r['counted']]
    if not counted:
        return {**base, 'reason': 'no_rounds'}
    if from_rounds > shares_out:
        # More shares sold than exist today: a consolidation is not on record.
        return {**base, 'reason': 'held_rounds_exceed_count'}
    if unrecorded_consolidation_releases(company.id, first_day, today):
        return {**base, 'reason': 'held_unrecorded_consolidation'}

    # The oldest rounds past MAX_LINES fold into one line; they stay in the totals.
    lines: List[dict] = []
    folded = rounds[:-MAX_LINES] if len(rounds) > MAX_LINES else []
    shown = rounds[len(folded):]
    if folded:
        lines.append({
            'kind': 'earlier', 'date': folded[0]['date'], 'date_to': folded[-1]['date'],
            'label': f'{len(folded)} earlier rounds', 'count': len(folded),
            'shares': sum(r['shares'] or 0 for r in folded if r['counted']) or None,
        })
    marks = sorted((through, a, b) for a, b, through in known if through >= first_day)
    for r in shown:
        day = date.fromisoformat(r['date'])
        while marks and marks[0][0] < day:
            through, a, b = marks.pop(0)
            lines.append({'kind': 'consolidation', 'date': through.isoformat(),
                          'label': f'CONSOLIDATION {float(a):g}:{float(b):g}', 'note': 'lines above restated'})
        lines.append(r)
    for through, a, b in marks:
        lines.append({'kind': 'consolidation', 'date': through.isoformat(),
                      'label': f'CONSOLIDATION {float(a):g}:{float(b):g}', 'note': 'lines above restated'})

    left_out = [r for r in rounds if not r['counted']]
    open_rounds = Financing.objects.filter(company=company, is_deleted=False,
                                           financing_type__in=SHARE_TYPES,
                                           status__in=('announced', 'closing')).count()
    notes = []
    if any(line['kind'] == 'consolidation' for line in lines) or any(r['restated'] for r in rounds):
        notes.append("All counts and prices in today's shares.")
    if any(r['new_shares'] for r in shown):
        notes.append(NEW_SHARES_NOTE)
    if any(r['price_average'] and r['price'] is not None for r in shown):
        notes.append(AVERAGE_NOTE)
    if any(r['note'] == ESCROW for r in rounds):
        notes.append(ESCROW_NOTE)
    if left_out:
        notes.append(f"{len(left_out)} round{'s' if len(left_out) != 1 else ''} printed and left out of the totals.")
    if open_rounds:
        notes.append(f"{open_rounds} open round{'s' if open_rounds != 1 else ''} not yet closed "
                     f"{'are' if open_rounds != 1 else 'is'} not on this receipt.")
    as_of = company.shares_outstanding_as_of
    source = SOURCE_LABELS.get(company.shares_outstanding_source or '', '')
    pct = round(from_rounds / float(shares_out) * 100, 1)

    # What is printed, word for word (the frontend only draws).
    for line in lines:
        if line['kind'] == 'earlier':
            y0, y1 = line['date'][:4], line['date_to'][:4]
            line['date_text'] = y0 if y0 == y1 else f'{y0}-{y1}'
            line['shares_text'] = f"{line['shares']:,}" if line['shares'] else ''
            line['price_text'] = ''
        elif line['kind'] == 'consolidation':
            line['date_text'] = line['date']
        else:
            line['date_text'] = line['date']
            line['label_text'] = line['label'] + (' *' if line['new_shares'] else '')
            line['shares_text'] = f"{line['shares']:,}" if line['shares'] else ''
            line['price_text'] = ('~' if line['price_average'] else '') + price_text(line['price'])
            line['excluded_text'] = f"{line['note']}, not counted" if line['note'] else ''
    totals_lines = [
        {'label': 'FROM ROUNDS ON FILE', 'value': f'{from_rounds:,}', 'note': _plural(len(counted), 'round')},
        {'label': f'SHARES OUT, {_mon_year(as_of).upper()}' if as_of else 'SHARES OUT',
         'value': f'{int(shares_out):,}', 'note': source},
        {'label': "ROUNDS AS A SHARE OF TODAY'S COUNT", 'value': f'{pct}%', 'note': ''},
        {'label': 'WARRANTS, NOT YET SHARES',
         'value': (f"about {warrants:,}" if warrants_assumed else f'{warrants:,}') if warrants else 'none live on file',
         'note': ''},
        {'label': 'GROSS RAISED', 'value': money_text(gross), 'note': ''},
    ]
    since = f'{MONTHS_LONG[first_day.month - 1]} {first_day.year}'
    figures = (f"issued {from_rounds:,} shares in today's terms, {pct}% of the {int(shares_out):,} outstanding, "
               f"for {money_text(gross)}")
    if left_out:
        summary = (f"{_plural(len(counted), 'closed round')} counted since {since} {figures}; "
                   f"{_plural(len(left_out), 'more round')} on file {'is' if len(left_out) == 1 else 'are'} "
                   f"printed and left out.")
    else:
        summary = f"{_plural(len(counted), 'closed round')} on file since {since} {figures}."
    return {
        **base,
        'from': first_day.isoformat(), 'printed': today.isoformat(),
        'header': {
            'brand': BRAND, 'title': TITLE, 'company': company.name, 'listing': listing(company),
            'window': f'{_mon_year(first_day)} to {_mon_year(today)}', 'printed': f'printed {_day(today)}',
            'columns': COLUMNS,
        },
        'lines': lines,
        'totals': {
            'rounds_listed': len(rounds), 'rounds_counted': len(counted),
            'from_rounds': from_rounds,
            'shares_out': int(shares_out),
            'shares_out_source': source,
            'shares_out_as_of': as_of.isoformat() if as_of else None,
            'pct_of_today': pct,
            'warrants': warrants, 'warrants_assumed': warrants_assumed,
            'gross_raised': round(gross, 2), 'currency': 'C$',
        },
        'totals_lines': totals_lines,
        # A sentence of figures for the page's lead and its description.
        'summary': summary,
        # The share text: what the picture is, never a reading of it.
        'caption': (f"{company.name}: {_plural(len(rounds), 'financing round')} since {first_day.year}, "
                    f"itemised with the price paid."),
        # Under the totals of the preview card (the picture a link shows).
        'card_line': f"{_plural(len(rounds), 'round')} itemised by date and price at the link.",
        'notes': notes,
        'footer': FOOTER,
        'disclaimer': 'Rounds on file only. Data only, not investment advice.',
    }
