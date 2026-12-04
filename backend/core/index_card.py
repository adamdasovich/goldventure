"""The "What moved the JMI" card (2026-12-04, the Socrates Personality Layer
doc, section 4; rollout 1).

What the picture at /embed/moved/<code> and the page /indexes/<code>/moved
print: the index's level, its change in points and percent over the seven
days to its last published close, the metal beside it, the three members
that moved it most by absolute index points with their own price change,
and one dry note. Read from index_calc.contributions, the numbers the
"What moved it" block and the Monday post already use.

Rules the card keeps:

- Figures, never a reason. No note says why a member moved.
- A note is a fixed template filled with the card's own printed numbers
  (never free text), shown only when its precondition holds, and picked by
  the close's date, so every reload and both pm2 instances show the same
  one. With nothing eligible the card has no note.
- A member whose price is held for review, or whose share count or price
  history was restated or corrected since the window opened, is left out
  of the three and named in a footnote: its points are approximate.
- The window ends on the last PUBLISHED close. A carried or held day gets
  no card of its own; the card stays on the close before it.
- The arithmetic a reader can redo holds: points print to one decimal, and
  "x of the y points" adds the printed figures, not the unrounded ones.
"""
import hashlib
from datetime import date, timedelta
from typing import List, Optional

WINDOW_DAYS = 7
ROWS = 3
# Under this many index points a member's move prints as 0.0 (as the
# Monday post's MIN_POINTS).
MIN_POINTS = 0.05
# The change less the members' points, past which the card says so (the
# "What moved it" block's own threshold: rounding and today's share counts
# stay under it; a review, a deletion or a correction goes over).
GAP_POINTS = 0.5
FOOTNOTES_MAX = 2
DISCLAIMER = "Data only, not investment advice."
MINUS = "−"


def signed(value: float, digits: int = 1) -> str:
    """+2.1 / −2.1 / 0.0, with the typographic minus the site prints."""
    shown = round(value, digits)
    text = f"{abs(shown):.{digits}f}"
    if shown > 0:
        return f"+{text}"
    if shown < 0:
        return f"{MINUS}{text}"
    return text


def _tickers(items: List[dict]) -> str:
    names = [i['ticker'] or i['name'] for i in items]
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _restated_ids(index, since: date) -> set:
    """Members whose count or price history changed after `since`: a
    consolidation restated (share_change) or a listing corrected
    (correction). Spells carry today's counts, so their points for the days
    before are approximate."""
    from core.models import IndexEvent

    ids = set()
    for detail in (IndexEvent.objects.filter(index=index, kind__in=('share_change', 'correction'),
                                             date__gt=since).values_list('detail', flat=True)):
        cid = (detail or {}).get('company_id')
        if cid is not None:
            ids.add(int(cid))
    return ids


def _breadth(index, start: date, end: date) -> Optional[dict]:
    """How many members closed higher, lower and unchanged over the window,
    and how many have no close dated inside it. None when a member cannot
    be placed (a close at the end and none at the start): the line would
    not add up to the membership."""
    from core import index_calc as ic

    ids = [r.company_id for r in ic.basket_on(index, end)]
    if not ids:
        return None
    c_from, c_to = ic.closes_as_of(ids, start), ic.closes_as_of(ids, end)
    out = {'up': 0, 'down': 0, 'flat': 0, 'no_close': 0}
    for cid in ids:
        to = c_to.get(cid)
        if to is None or to[1] <= start:
            out['no_close'] += 1
            continue
        frm = c_from.get(cid)
        if frm is None:
            return None
        if to[0] > frm[0]:
            out['up'] += 1
        elif to[0] < frm[0]:
            out['down'] += 1
        else:
            out['flat'] += 1
    return out


def _notes(card: dict, clean: bool) -> List[dict]:
    """Every note whose precondition holds, in a fixed order. `clean` is
    False when a held or restated member is in the basket's figures."""
    out = []
    rows, change = card['rows'], card['change_points']
    gap = abs(card['change_points_exact'] - card['explained_points'])
    if len(rows) == ROWS and change != 0 and gap < GAP_POINTS:
        # The printed figures, so the card's own sum checks out.
        three = round(sum(r['points'] for r in rows), 1)
        if three != 0 and (three > 0) == (change > 0) and abs(three) <= abs(change):
            out.append({'key': 'three_of', 'text': (
                f"Three of {card['members']} members: "
                f"{abs(three):.1f} of the {abs(change):.1f} points.")})
    if card['metal'] and card['metal_change_pct'] is not None:
        out.append({'key': 'index_vs_metal', 'text': (
            f"The index moved {signed(card['change_pct'])}%. "
            f"{card['metal']} moved {signed(card['metal_change_pct'])}%. "
            f"The arithmetic is above.")})
    b = card['breadth']
    if clean and b and b['up'] + b['down'] > 0:
        text = f"{b['up']} members up, {b['down']} down"
        if b['flat']:
            text += f", {b['flat']} unchanged"
        if b['no_close']:
            text += f", {b['no_close']} with no close on file"
        out.append({'key': 'breadth', 'text': text + "."})
    return out


def pick_note(notes: List[dict], code: str, close: str) -> Optional[dict]:
    """One of the eligible notes, the same one for a given index and close
    wherever and whenever it is asked."""
    if not notes:
        return None
    digest = hashlib.sha256(f"{code}:{close}".encode()).hexdigest()
    return notes[int(digest, 16) % len(notes)]


def card_data(code: str = 'jmi') -> dict:
    """What the card prints, read from the database. Always a dict: `reason`
    when there is no card (the index is not public, has no published close,
    not two levels a week apart, or no member moved a tenth of a point),
    else the figures."""
    from core import index_calc as ic
    from core.models import IndexConstituent, IndexDefinition, IndexValue, MetalPrice
    from core.social.index_post import _metal_change

    idx = IndexDefinition.objects.filter(code=code, is_published=True).first()
    if idx is None:
        return {'code': code, 'reason': 'no_index'}
    base = {'code': idx.code, 'name': idx.name}
    if not IndexConstituent.objects.filter(index=idx, effective_to__isnull=True).exists():
        return {**base, 'reason': 'not_calculated'}
    end = IndexValue.objects.filter(index=idx, status='published').order_by('-date').first()
    if end is None:
        return {**base, 'reason': 'no_value'}
    moved = ic.contributions(idx, end.date - timedelta(days=WINDOW_DAYS), end.date, top=100000)
    if not moved or not moved['level_from']:
        return {**base, 'reason': 'no_week', 'to': end.date.isoformat()}
    since, until = date.fromisoformat(moved['from']), date.fromisoformat(moved['to'])

    held = set(IndexConstituent.objects.filter(index=idx, effective_to__isnull=True, held_price__isnull=False)
               .values_list('company_id', flat=True))
    restated = _restated_ids(idx, since)
    ranked = sorted(moved['up'] + moved['down'], key=lambda i: abs(i['points']), reverse=True)
    rows, left_out = [], []
    for i in ranked:
        if len(rows) == ROWS or abs(i['points']) < MIN_POINTS:
            break
        if i['company_id'] in held or i['company_id'] in restated:
            # Reached before the three were full: it would have been one.
            left_out.append(i)
            continue
        rows.append({'company_id': i['company_id'], 'ticker': i['ticker'] or '', 'name': i['name'],
                     'path': i['path'], 'points': round(i['points'], 1), 'ret_pct': i['ret_pct']})
    if not rows:
        return {**base, 'reason': 'no_rows', 'to': moved['to']}

    footnotes = []
    held_out = [i for i in left_out if i['company_id'] in held]
    restated_out = [i for i in left_out if i['company_id'] not in held]
    if held_out:
        one = len(held_out) == 1
        footnotes.append(f"{_tickers(held_out)}: priced at a held close under review, "
                         f"so {'it is' if one else 'they are'} left out of the three.")
    if restated_out:
        one = len(restated_out) == 1
        footnotes.append(f"{_tickers(restated_out)}: count or prices restated in the window, "
                         f"so {'its' if one else 'their'} points are approximate; left out of the three.")
    gap = moved['change_points'] - moved['explained_points']
    if abs(gap) >= GAP_POINTS:
        footnotes.append(f"About {signed(gap)} of the points are not any member's move: "
                         f"a divisor change or a share count restated since.")

    symbol = idx.metal_symbol or 'XAU'
    card = {
        **base,
        'label': 'JMI' if idx.is_master else idx.name,
        'title': 'What moved the JMI' if idx.is_master else f'What moved {idx.name}',
        'from': moved['from'], 'to': moved['to'], 'days': WINDOW_DAYS,
        'level': moved['level_to'], 'level_from': moved['level_from'],
        'change_points': round(moved['change_points'], 1),
        'change_points_exact': moved['change_points'],
        'explained_points': moved['explained_points'],
        'change_pct': round((moved['level_to'] / moved['level_from'] - 1) * 100, 2),
        'metal': dict(MetalPrice.METAL_CHOICES).get(symbol, ''),
        'metal_change_pct': None,
        'members': ic.basket_on(idx, until).count(),
        'rows': rows,
        'breadth': _breadth(idx, since, until),
        'footnotes': footnotes[:FOOTNOTES_MAX],
        'disclaimer': DISCLAIMER,
    }
    metal = _metal_change(symbol, since, until)
    if metal is not None:
        card['metal_change_pct'] = round(metal, 2)
    in_basket = set(ic.basket_on(idx, until).values_list('company_id', flat=True))
    clean = not ((held | restated) & in_basket)
    card['note'] = pick_note(_notes(card, clean), idx.code, moved['to'])
    return card
