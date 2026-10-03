"""
Financial filings for the weekly industry report.

The financial-document pipeline (core/tasks_financials.py, live 2026-09-23)
catalogues every company's annual and interim statements and MD&A, processes
the recent ones on the GPU, and classifies their chunks into statement and
MD&A sections. This module turns that into three things the Friday report
can show:

  filed    the current-period filings first seen in the window: which
           company filed what, for which period, with the cash position,
           working capital and any going-concern language read straight
           out of the processed statement.
  due      companies whose next filing deadline under NI 51-102 falls within
           30 days of the anchor (venture issuers: 120 days after year-end,
           60 days after quarter-end), and those already past it.
  coverage how many companies the hunt reaches, so the reader knows what
           "none filed" means.

Extraction is deliberately plain regex over the classified sections rather
than a model call: a balance sheet is a table whose first numeric column is
the current period, and auditors use fixed language ("material uncertainty
... significant doubt") when they doubt the going concern. Anything the
regexes cannot read is left null, never guessed.

"Filed this week" uses discovered_at, which is when the hunter first saw the
document, not the regulatory filing date (the catalogue does not carry one).
The period filter keeps the initial crawl of a company from dumping years of
history into one week: only statements whose period ended within 120 days of
the anchor count, which is the longest NI 51-102 allows between period end
and filing.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Any

from django.db.models import Max
from django.utils import timezone

from core.models import (
    DocumentChunk,
    FinancialDocument,
    FinancialDocumentSection,
    FinancialHuntState,
)

CURRENT_PERIOD_DAYS = 120       # NI 51-102 annual deadline for venture issuers
DUE_HORIZON_DAYS = 30
FILED_STATUSES = ('discovered', 'queued', 'processed')
# December year-ends cluster the deadlines, so one week can owe a filing for
# a large share of the companies hunted. The page shows this many and says
# how many more there are.
DUE_LIST_CAP = 25

# Labels may carry a note reference: "Cash (Note 3)", "Cash and cash
# equivalents (Note 12)".
# One level of nesting, because Freegold's label reads "Cash and cash
# equivalents (Note 2 (c))" and a flat [^)|]* stops at the inner ")",
# leaving a stray one before the cell boundary and failing the match.
# `|` stays excluded in both branches so a reference cannot span cells.
_NOTE_REF = r'(?:\s*\((?:[^()|]|\([^()|]*\))*\))?'
_ROW_LABELS = {
    # "equivalents?" for Nicola Mining's singular, "&" for Omai's ampersand,
    # and the French label for Québec issuers who file in both languages
    # (Puma Exploration's statements are headed "Trésorerie et équivalents
    # de trésorerie").
    'cash': re.compile(
        r'^\|\s*(?:cash(?:\s*(?:and|&)\s*(?:cash\s+)?equivalents?)?'
        r'|tr[ée]sorerie(?:\s+et\s+[ée]quivalents(?:\s+de\s+tr[ée]sorerie)?)?)'
        + _NOTE_REF + r'\s*\|', re.I,
    ),
    'total_current_assets': re.compile(r'^\|\s*total\s+current\s+assets' + _NOTE_REF + r'\s*\|', re.I),
    'total_current_liabilities': re.compile(r'^\|\s*total\s+current\s+liabilities' + _NOTE_REF + r'\s*\|', re.I),
}
# "1,234,567", "(1,234)", "$ 1,234", "1,234 $" — Docling keeps the currency
# sign in the cell on either side of the amount.
# Thousands separators: a comma, or the space French-language statements
# use, including the non-breaking and narrow non-breaking forms.
_SEP = r'[,   ]'
# A number groups with ONE separator throughout: the first is captured and
# every later one must match it. Letting them mix read a cell holding two
# merged periods, "386,757 421,989", as the single figure 386,757,421,989.
# A decimal tail, because a statement in millions writes "654.8" where one in
# dollars writes "654,800,000".
_AMOUNT = (r'(\d{1,3}(?:(' + _SEP + r')\d{3})(?:\2\d{3})*(?:\.\d+)?'
           r'|\d+(?:\.\d+)?)')
_NUMBER_CELL = re.compile(r'^\(?\s*\$?\s*' + _AMOUNT + r'\s*\$?\s*\)?$')


def _to_float(text: str) -> float:
    """A matched amount to a number, with any thousands separator removed."""
    return float(re.sub(_SEP, '', text))


def _norm_label(text: str) -> str:
    """A row label with its spacing flattened, for comparing two cells."""
    return re.sub(r'\s+', ' ', text or '').strip().lower()


def _drop_repeated_label(label: str, cells: list[str]) -> list[str]:
    """The row's cells without the label, when Docling repeated it into the
    first one (Revival Gold). Left in, the repeat reads as an unparseable
    figure and ends the row before the amounts."""
    if cells and label.strip() and _norm_label(cells[0]) == _norm_label(label):
        return cells[1:]
    return cells


def _scale_multiplier(text: str) -> int | None:
    """The multiplier a statement's wording implies: 1, 1,000 or 1,000,000,
    or None when it names both scales and nothing says which is the money's.

    No fixed precedence between the two is safe. "In thousands of Canadian
    dollars, except shares outstanding, which are in millions" is a thousands
    statement, and a producer's "(in millions of United States dollars)" with
    "shares (in thousands)" further down is a millions one; either order
    misreads one of them by a factor of a thousand. So a phrase tied to dollars
    decides first, a bare "in thousands" counts only when it is not about
    shares or units, and a tie is left unread: a wrong figure on a public page
    is worse than the dash it replaces.
    """
    def found(pattern: re.Pattern, units_matter: bool) -> set[int]:
        out: set[int] = set()
        for m in pattern.finditer(text):
            if units_matter:
                before = text[max(0, m.start() - 40):m.start()].rsplit('\n', 1)[-1]
                if _SCALE_UNITS.search(before) or _SCALE_UNITS_AFTER.match(text, m.end()):
                    continue
            word = next((g for g in m.groups() if g), 'thousands')
            out.add(1_000_000 if word.lower() == 'millions' else 1000)
        return out

    scales = found(_SCALE_DOLLARS, False) or found(_SCALE_BARE, True)
    if len(scales) > 1:
        return None
    return scales.pop() if scales else 1
_SIGN_ONLY_CELL = re.compile(r'^\$?$')
# Both period columns merged into one cell, the currency sign left between
# them: Silvercorp's cash row reads "| 26 $ | 386,757 $ 421,989 |". The
# current period is the first amount. Tried only after _NUMBER_CELL has
# failed, so an ordinary cell never reaches it.
_MERGED_PERIODS = re.compile(
    r'^\(?\s*\$?\s*' + _AMOUNT + r'\s*\$\s*[\d,]{3,}\s*\$?\s*\)?$'
)
# A note-reference column: "5", "14", or several notes on one row, "4, 7".
# Tested before _NUMBER_CELL, because "4, 7" carries a comma and would
# otherwise read as a thousands separator.
#
# The trailing currency sign is Docling putting the amount column's "$" in the
# note column: Silvercorp's cash row reads "| Cash and cash equivalents | 26 $ |
# 386,757 $ 421,989 |", where 26 is note 26 and the two periods were merged
# into one cell. Without it that row published $26,000 of cash against $386.8M
# held. _NUMBER_CELL also accepts "26 $", so this has to be tested first.
# A lettered sub-note, "3(e)", is Lavras Gold's note column.
_NOTE_CELL = re.compile(
    r'^\d{1,2}(?:\([a-z]\))?(?:\s*,\s*\d{1,2}(?:\([a-z]\))?)*\s*\$?$', re.I
)
# Scale phrases tied to money: "thousands of Canadian dollars", "(US$
# millions)", "$000", "(000's)". Producers report in millions: OceanaGold's
# balance sheet is headed "(in millions of United States dollars)" and its cash
# reads "$ 654.8", which without this publishes as $654.80 against $654.8M held.
_SCALE_DOLLARS = re.compile(
    r'(thousands|millions)\s+of\s+(?:[\w.$]+\s+){0,3}dollars'
    r'|(?:\$|dollars)\s*(?:in\s+)?(thousands|millions)'
    r'|\(000s?\)|000\'s|\$\s*000', re.I,
)
# A bare "(in thousands)", which can be about the money or about a share count.
_SCALE_BARE = re.compile(r'in\s+(thousands|millions)|(thousands|millions)\s+of', re.I)
# What makes a bare phrase a share count: the thing counted just before it on
# the same line ("Weighted average shares (in thousands)", "shares
# outstanding, which are in millions") or right after it ("thousands of
# shares").
_SCALE_UNITS = re.compile(r'\b(?:shares?|units|ounces|oz|options|warrants|tonnes)\b', re.I)
_SCALE_UNITS_AFTER = re.compile(
    r'\s*(?:of\s+)?(?:common\s+)?(?:shares?|units|ounces|oz|options|warrants|tonnes)\b', re.I)
_CURRENCY = re.compile(r'\b(canadian|united\s+states|u\.?s\.?|australian)\s+dollars', re.I)
_MATERIAL_UNCERTAINTY = re.compile(r'material\s+uncertaint(?:y|ies)', re.I)
_GOING_CONCERN = re.compile(r'going\s+concern', re.I)

# --- Block structure of a statement of financial position -------------------
# Only a minority of Canadian junior statements carry a row literally labelled
# "Total current assets" (64 of the 164 processed on 2026-09-27). The usual
# shape is a section heading, the line items, and then a subtotal whose label
# is empty, abbreviated, misspelled, or merged into the next section's total.
# So the current subtotal is found by walking the table rather than by label:
# open a block at the "Current assets" / "Current" heading, add up the line
# items, and close it at the first row that ends the block.
#
# Side headings, matched against the whole label. "Assets" and "Liabilities"
# have to end there or run into an "and": "Assets held for sale" and
# "Liabilities held for sale" are line items inside the current block, and
# reading them as the next heading dropped $19.5M of held-for-sale assets out
# of Aldebaran's current total. Likewise "Equity (note 8)" is a heading while
# "Equity securities (note 6)" is a current asset CanAlaska holds.
_ASSETS_HEADING = re.compile(r'^assets(?:\s*[:.]?$|\s+and\b)', re.I)
_LIABILITIES_HEADING = re.compile(r'^liabilit(?:y|ies)(?:\s*[:.]?$|\s+and\b)', re.I)
_EQUITY_HEADING = re.compile(
    r"^(?:(?:total|and)\s+)?(?:share|stock)holders"
    r"|^equity(?:\s*[:.]?$|\s+and\b|\s*\()"
    r"|^capital\s+and\s+reserves", re.I
)
# "Current assets", "CURRENT LIABILITIES", "Current", "Current:" — matched
# against the whole label, so "Current portion of lease liabilities" stays a
# line item. A colon lets the first line item share the heading's row, which is
# how Docling read CopperEx's annual statements: "Current liabilities: Accounts
# payable and accrued liabilities | 670,521".
_CURRENT_HEADING = re.compile(
    r'^current(?:\s+(assets|liabilit(?:y|ies)))?\s*(?:[:.](?P<rest>.*))?\s*$', re.I
)
# "assts" is Apollo Silver's typo, which the pipeline has processed six times.
_TOTAL_CURRENT = re.compile(r'^total\s+current\s+(assets|assts|asstes|liabilit(?:y|ies))', re.I)
_TOTAL_ROW = re.compile(r'^total\b', re.I)
_NONCURRENT_HEADING = re.compile(r'^(?:non-?\s*current|long[\s-]?term)\b', re.I)
_NONCURRENT_IN_LABEL = re.compile(r'non-?\s*current', re.I)
# Equity line items. Share capital is never a current liability, so one of
# these ends the block: Docling turns "LIABILITIES AND SHAREHOLDERS' EQUITY
# (DEFICIENCY)" into "ENCY)" often enough that the equity heading cannot be
# relied on, and without this the unlabelled row below the equity items reads
# as the current-liability subtotal (Prince Silver's annual statements put
# total equity of $9,741,117 where $199,547 of payables belonged).
_EQUITY_ITEM = re.compile(
    r'^(?:share\s+capital|capital\s+stock|common\s+shares'
    r'|share[\s-]?(?:premium|based|option|warrant|compensation|subscriptions?)'
    r'|reserves?\s*(?:\(|$)|contributed\s+surplus|retained\s+earnings'
    r'|accumulated\s+(?:deficit|other|surplus)|deficit\b'
    r'|non-?controlling\s+interest)', re.I
)
# ...except where the row says it is a liability. Share-based compensation and
# the obligation to issue shares are settled in shares but sit above the equity
# line, and Blackrock Silver, Nuvau Minerals and Blue Lagoon all carry one
# inside current liabilities.
_LIABILITY_WORD = re.compile(r'liabilit(?:y|ies)\b|obligation', re.I)
_TOTAL_ASSETS = re.compile(r'^total\s+assets' + _NOTE_REF + r'\s*$', re.I)
_TOTAL_LIABILITIES = re.compile(r'^total\s+liabilit(?:y|ies)' + _NOTE_REF + r'\s*$', re.I)
# Line items that belong under non-current on any junior's balance sheet. One
# of these inside the current block means the "Non-current" heading was never
# emitted, so the running sum has swallowed long-lived rows and must not be
# published — and no total row can vouch for it either, since such a total is
# the total of exactly those rows and agrees trivially. A subtotal row read
# before that point is still good.
_NONCURRENT_ITEM = re.compile(
    # Assets
    r'mineral\s+(?:propert|interest|explorat)'
    r'|exploration\s+and\s+evaluation'
    r'|property,?\s+plant|plant\s+and\s+equipment|equipment,?\s+net'
    r'|right[\s-]?of[\s-]?use'
    r'|reclamation\s+(?:bond|deposit)|security\s+deposit'
    r'|intangible|goodwill|deferred\s+(?:income\s+)?tax'
    r'|investment\s+in\s+(?:associate|subsidiar|joint)'
    # Liabilities
    r'|asset\s+retirement|decommissioning'
    r'|convertible\s+(?:note|debenture|loan)|debenture'
    r'|warrant\s+liabilit|lease\s+liabilit|lease\s+obligation'
    r'|long[\s-]?term',
    re.I,
)
# ...unless the row says it is the current part of one. "Current portion of
# lease liabilities" and "Current deferred payments" are current liabilities
# that CanAlaska, Blue Lagoon and Heliostar all carry.
_CURRENT_PART = re.compile(r'\bcurrent\b', re.I)
# A dash or "nil" where the amount goes is zero, not an unreadable row.
_NIL_CELL = re.compile(r'^[-–—]$|^nil$', re.I)
_HAS_DIGIT = re.compile(r'\d')


def _is_non_current(label: str) -> bool:
    return bool(_NONCURRENT_ITEM.search(label)) and not _CURRENT_PART.search(label)


def _row_is_unreadable(cells: list[str]) -> bool:
    """True when a row was meant to carry an amount and none could be read.

    Apollo Silver's "| Lease liability | 8(b) | 88,112 |" is the case: the
    "8(b)" note aborts the cell scan, so the row contributes nothing to the
    block's sum and the total comes out short by $88,112 with nothing to show
    for it. A row whose amount column holds a dash is a genuine zero and not
    this, and a row of prose carries no figures at all.
    """
    first = None
    for cell in cells:
        cell = cell.strip()
        if _SIGN_ONLY_CELL.match(cell):
            continue
        first = cell
        break
    if first is None or _NIL_CELL.match(first):
        return False
    return any(_HAS_DIGIT.search(c) for c in cells)
# A markdown separator row: |-----|------|
_SEPARATOR_ROW = re.compile(r'^\|[\s:|-]*\|\s*$')
# A printed subtotal may differ from the sum of the items it covers by a unit
# of rounding when the statement is expressed in thousands.
_SUBTOTAL_TOLERANCE = 1.0


def _first_number(cells: list[str]) -> float | None:
    """The current period's amount from a balance-sheet row. Parentheses
    mean negative.

    Statements that give the note reference its own column put a bare one-
    or two-digit integer ahead of the money:

        | Cash and cash equivalents | 5 | $ 56,390,654 | $ 31,702,286 |

    Three figures whose first is note-shaped are a note, the current period
    and the prior one: the middle figure, whatever it looks like. Otherwise
    the amount is the first figure that is not note-shaped. Preferring the
    first money-shaped cell instead would read the prior period whenever
    the current one carries no thousands separator. Reading the note number
    as the balance published cash of $5 for a company holding $56.4M, and
    $14 for one holding $984K, until 2026-09-27.

    Known limit: with an EMPTY note column and a current amount under 100
    ('| Cash | | 56 | 1,234 |', a statement in thousands) the 56 is
    note-shaped and the prior period is returned; a two-figure row cannot
    say which it is, and the parked two-figure case ('| Cash | 5 | 84 |',
    BACKLOG) must not be re-opened without a filing.
    """
    figures: list[tuple[float, bool]] = []  # (value, is_note_reference)
    complete = True
    for cell in cells:
        cell = cell.strip()
        if _SIGN_ONLY_CELL.match(cell):
            continue  # empty, or a lone currency sign in its own column
        if _NOTE_CELL.match(cell):
            # The note's own number, without its "(e)" or a stray sign.
            figures.append((float(re.match(r'\d+', cell).group()), True))
            continue
        m = _NUMBER_CELL.match(cell)
        if not m:
            merged = _MERGED_PERIODS.match(cell)
            if merged:
                figures.append((_to_float(merged.group(1)), False))
                continue
            complete = False
            break  # a non-numeric cell ends the row's run of figures
        value = _to_float(m.group(1))
        figures.append((-value if cell.startswith('(') else value, False))

    # A note column, the current period, the prior one: the middle figure,
    # whatever it looks like. The first figure that is not note-shaped would
    # be the prior period whenever the current amount is under 100 (a
    # statement in thousands): '| Cash | 4 | 56 | 1,234 |' is 56, not 1,234.
    if complete and len(figures) == 3 and figures[0][1]:
        return figures[1][0]
    for value, is_note in figures:
        if not is_note:
            return value

    # Nothing but note-shaped figures (one or two of them), which happens
    # when the amounts themselves are under 100 — ordinary in a statement
    # expressed in thousands. A balance sheet carries exactly two period
    # columns, so one figure is the amount and two are the periods (three
    # are handled above). Treating them all as notes returned nothing, and
    # in the block walk one unreadable line item discards the whole subtotal.
    #
    # Only when every cell parsed. If the scan stopped early the count is
    # not the row's real shape, and a note beside an unreadable amount is
    # far likelier than an amount, so a dash beats a wrong number.
    if complete and figures and len(figures) <= 2:
        return figures[0][0]
    return None


def _table_rows(text: str):
    """(label, cells) for every markdown table row, the cells split exactly as
    the row patterns split them, less a label Docling repeated into them."""
    for line in text.split('\n'):
        line = line.strip()
        if not line.startswith('|') or _SEPARATOR_ROW.match(line):
            continue
        parts = line.split('|')
        if len(parts) < 3:
            continue
        yield parts[1].strip(), _drop_repeated_label(parts[1], parts[2:])


def _current_block_totals(text: str) -> dict[str, Any]:
    """
    Total current assets and total current liabilities from a balance-sheet
    table, found by block rather than by a fixed label, plus the grand totals
    that check them. Raw table units: the caller applies the thousands scale.

    A block opens at a "Current assets" / "Current" heading and closes at the
    first row that ends it:

        an explicit subtotal      | Total current assets | 18,456,410 |
        an unlabelled subtotal    |                      | 27,276     |  1911 Gold
        a "Non-current" heading   | Non-current assets   |            |  sum the items
        any other total row       | Total assets         | 1,824,660  |  Aston Bay
        the other side's heading  | LIABILITIES AND EQUITY |          |

    `sources` records which of those answered, so a caller can tell a figure
    the statement printed from one this function added up.
    """
    out: dict[str, Any] = {
        'total_current_assets': None, 'total_current_liabilities': None,
        'total_assets': None, 'total_liabilities': None, 'sources': {},
    }
    side: str | None = None       # which half of the statement we are in
    block: dict[str, Any] | None = None
    # Sides whose current block has been opened, whether or not it produced a
    # figure. A discarded block still means its side has been passed.
    opened: set[str] = set()

    def new_block(new_side: str, items: int = 0, total: float = 0.0,
                  polluted: bool = False) -> dict[str, Any]:
        opened.add(new_side)
        return {'side': new_side, 'items': items, 'sum': total,
                'polluted': polluted, 'unreadable': False}

    def close(value: float | None, source: str) -> None:
        nonlocal block
        if block is None:
            return
        key = 'total_current_' + block['side']
        if value is None:
            # No subtotal row, so the line items are the subtotal — unless the
            # block was never properly delimited (a long-lived asset got in) or
            # a row that was meant to carry an amount could not be read, which
            # would make the sum short by exactly that row.
            if block['polluted'] or block['unreadable'] or not block['items']:
                block = None
                return
            value = block['sum']
        if out[key] is None:
            out[key] = value
            out['sources'][key] = source
        block = None

    for label, cells in _table_rows(text):
        value = _first_number(cells)

        heading = _CURRENT_HEADING.match(label)
        if heading:
            word = (heading.group(1) or '').lower()
            merged = bool((heading.group('rest') or '').strip())
            if value is not None and merged:
                # The heading and its first line item share one row: open the
                # block and count the figure as that item.
                close(None, 'sum')
                new_side = ('assets' if word.startswith('asset')
                            else 'liabilities' if word.startswith('liabilit') else side)
                if new_side in ('assets', 'liabilities'):
                    block = new_block(new_side, items=1, total=value,
                                      polluted=_is_non_current(label))
                continue
            if value is not None:
                # Canstar repeats the section's own label on its subtotal row
                # ("Current assets | 2,637,403"), so a heading carrying a
                # figure is the subtotal, whether or not the block above it
                # was recognised.
                if word.startswith('asset'):
                    key = 'total_current_assets'
                elif word.startswith('liabilit'):
                    key = 'total_current_liabilities'
                elif block is not None:
                    key = 'total_current_' + block['side']
                elif side in ('assets', 'liabilities'):
                    key = 'total_current_' + side
                else:
                    continue
                if block is not None and block['side'] == key.rsplit('_', 1)[-1]:
                    close(value, 'repeated-heading')
                else:
                    close(None, 'sum')
                    if out[key] is None:
                        out[key] = value
                        out['sources'][key] = 'repeated-heading'
                continue
            close(None, 'sum')
            if word.startswith('asset'):
                new_side = 'assets'
            elif word.startswith('liabilit'):
                new_side = 'liabilities'
            elif side == 'assets' and 'assets' in opened:
                # A bare "Current" below a block of assets already walked is
                # the liabilities of a statement that printed no LIABILITIES
                # heading of its own. Keyed on the block having been opened
                # rather than on it having produced a figure: a discarded
                # assets block would otherwise leave this reading the
                # liabilities and filing them under current assets.
                new_side = 'liabilities'
            else:
                new_side = side
            if new_side in ('assets', 'liabilities'):
                block = new_block(new_side)
            continue

        if block is not None:
            explicit = _TOTAL_CURRENT.match(label)
            if explicit:
                want = 'assets' if explicit.group(1).lower().startswith('ass') else 'liabilities'
                if want == block['side'] and value is not None:
                    close(value, 'labelled')
                else:
                    close(None, 'sum')
            elif not label and value is not None:
                close(value, 'unlabelled')
                continue
            elif _NONCURRENT_HEADING.match(label):
                close(None, 'sum')
            elif _TOTAL_ROW.match(label):
                if _NONCURRENT_IN_LABEL.search(label) or block['polluted']:
                    # "Total non-current assets" with the current block still
                    # open: the rows above it are a mix of both. And a total
                    # cannot confirm a block that already swallowed a
                    # long-lived item — it would agree with it trivially,
                    # because it is the total of exactly those rows.
                    block['polluted'] = True
                    close(None, 'sum')
                elif value is not None and abs(value - block['sum']) <= _SUBTOTAL_TOLERANCE:
                    # The statement's own total agrees with the items counted:
                    # a misspelled current subtotal, or the grand total of a
                    # company that holds nothing outside the block.
                    close(value, 'sum-confirmed')
                else:
                    close(None, 'sum')
            elif (_ASSETS_HEADING.match(label) or _LIABILITIES_HEADING.match(label)
                    or _EQUITY_HEADING.match(label)
                    or (_EQUITY_ITEM.match(label) and not _LIABILITY_WORD.search(label))):
                close(None, 'sum')
            elif value is not None:
                block['items'] += 1
                block['sum'] += value
                if _is_non_current(label):
                    block['polluted'] = True
                continue
            else:
                # A wrapped label or a text-only row is nothing; a row that was
                # meant to carry an amount and could not be read leaves the sum
                # short by exactly that row, which no later check would catch,
                # because it understates rather than overstates.
                if _row_is_unreadable(cells):
                    block['unreadable'] = True
                continue

        if value is not None:
            if out['total_assets'] is None and _TOTAL_ASSETS.match(label):
                out['total_assets'] = value
            elif out['total_liabilities'] is None and _TOTAL_LIABILITIES.match(label):
                out['total_liabilities'] = value
        else:
            if _ASSETS_HEADING.match(label):
                side = 'assets'
            elif _LIABILITIES_HEADING.match(label):
                side = 'liabilities'
            elif _EQUITY_HEADING.match(label):
                side = 'equity'
    close(None, 'sum')
    return out


def _check_current_totals(out: dict[str, Any], blocks: dict[str, Any], scale: int) -> None:
    """Drop a current total the rest of the statement contradicts.

    Working capital goes on a public page, so a figure that cannot be true is
    worse than the dash it replaces. Three things must hold on any balance
    sheet: current assets cover the cash they include, and neither current
    total exceeds its own side's grand total.
    """
    tca, tcl = out['total_current_assets'], out['total_current_liabilities']
    total_assets = blocks['total_assets']
    total_liabilities = blocks['total_liabilities']
    tolerance = _SUBTOTAL_TOLERANCE * scale
    if tca is not None and (
        tca < 0
        or (out['cash'] is not None and tca < out['cash'] - tolerance)
        or (total_assets is not None and tca > total_assets * scale + tolerance)
    ):
        out['total_current_assets'] = None
    if tcl is not None and (
        tcl < 0
        or (total_liabilities is not None and tcl > total_liabilities * scale + tolerance)
    ):
        out['total_current_liabilities'] = None


def _section_chunks(fd: FinancialDocument, section_type: str, limit: int = 4,
                    lead_in: int = 0) -> list[str]:
    """Text of the first `limit` chunks of each section of the given type,
    plus `lead_in` chunks before it (the "expressed in thousands" line often
    sits on the cover page just ahead of the classified range)."""
    if not fd.document_id:
        return []
    sections = FinancialDocumentSection.objects.filter(
        financial_document=fd, section_type=section_type,
    ).order_by('order')
    texts: list[str] = []
    for s in sections:
        first = max(0, s.first_chunk_index - lead_in)
        last = min(s.last_chunk_index, s.first_chunk_index + limit - 1)
        texts.extend(
            DocumentChunk.objects
            .filter(document_id=fd.document_id, chunk_index__gte=first, chunk_index__lte=last)
            .order_by('chunk_index')
            .values_list('text', flat=True)
        )
    return texts


def _scale_and_currency(heading: str, filing: str) -> tuple[bool, str | None]:
    """Whether the figures are in thousands, and which dollar, from the
    statement's own heading plus the rest of the filing around it.

    The filing text only ever adds evidence: a scale found there cannot cancel
    one the heading gave, because every statement in a filing is expressed in
    the same units. Currency takes the nearest mention, so the heading wins
    when both carry one.
    """
    text = heading + '\n' + filing
    in_thousands = _scale_multiplier(text) == 1000
    currency = None
    cur = _CURRENCY.search(text)
    if cur:
        word = cur.group(1).lower()
        currency = ('CAD' if word.startswith('can')
                    else 'AUD' if word.startswith('aus') else 'USD')
    return in_thousands, currency


# The primary statements of a filing, which share one scale and one currency.
# The notes and the MD&A do not count: each states the scale of its own tables,
# so a note preamble read as the balance sheet's scale would multiply it by a
# thousand.
_PRIMARY_STATEMENTS = frozenset((
    'balance_sheet', 'income_statement', 'cash_flow', 'equity_changes',
    'auditor_report',
))


def _note_and_mda_chunks(sections: list[tuple[str, int, int]]) -> set[int]:
    """Chunk indices belonging to the notes or an MD&A.

    Neither may set a statement's scale: each states the scale of its own
    tables. The window around the statements uses the stricter
    _PRIMARY_STATEMENTS allow-list; the lead-in cannot, because the cover page
    it exists to read is front matter, so it excludes these instead.
    """
    out: set[int] = set()
    for section_type, first, last in sections:
        if section_type == 'notes' or section_type.startswith('mda_'):
            out.update(range(first, last + 1))
    return out


def _scale_chunk_indices(sections: list[tuple[str, int, int]], section_type: str,
                         before: int, after: int) -> set[int]:
    """Which chunk indices may carry the scale line for `section_type`.

    A window of `before`/`after` chunks either side of each such section,
    narrowed to the chunks that belong to a primary statement.
    """
    ranges = [(f, l) for t, f, l in sections if t == section_type]
    if not ranges:
        return set()
    allowed: set[int] = set()
    for t, f, l in sections:
        if t in _PRIMARY_STATEMENTS:
            allowed.update(range(f, l + 1))
    window: set[int] = set()
    for first, last in ranges:
        window.update(range(max(0, first - before), last + after + 1))
    return window & allowed


def _scale_window(fd: FinancialDocument, section_type: str, before: int = 3,
                  after: int = 3) -> list[str]:
    """Chunks around every section of the given type, for the scale and
    currency line.

    Every statement in one filing is expressed in the same units, and Docling
    does not always keep that line on the statement it belongs to: Heliostar's
    "(Unaudited - Presented in thousands of US dollars)" sits on the income
    statement, the cash-flow statement and the notes, but not on the statement
    of financial position, whose figures it governs. Read without it, $43.0M of
    cash publishes as $43,047.

    Only ever used to add evidence to what the statement's own heading says, so
    widening the search cannot take a scale away — which is why only the other
    primary statements count. The notes and an MD&A both state the scale of
    their own tables ("tabular amounts are in thousands"), and in a combined
    filing either can sit within a few chunks of the balance sheet; read as the
    balance sheet's scale it multiplies a whole-dollar statement by a thousand,
    and a wrong figure is worse than the dash it replaces. The cover page, which
    states the scale that does govern the statements, is read by the caller
    through _lead_in_chunks instead.
    """
    if not fd.document_id:
        return []
    sections = list(
        FinancialDocumentSection.objects
        .filter(financial_document=fd)
        .values_list('section_type', 'first_chunk_index', 'last_chunk_index')
    )
    wanted = _scale_chunk_indices(sections, section_type, before, after)
    if not wanted:
        return []
    return [
        text for index, text in DocumentChunk.objects
        .filter(document_id=fd.document_id,
                chunk_index__gte=min(wanted), chunk_index__lte=max(wanted))
        .order_by('chunk_index').values_list('chunk_index', 'text')
        if index in wanted
    ]


def _lead_in_chunks(fd: FinancialDocument, section_type: str, n: int) -> list[str]:
    """The n chunks immediately before the first section of the given type,
    less any that belong to the notes or an MD&A.

    This is where the cover page is picked up, and the cover of a set of
    financial statements states the scale that governs them. But the chunk
    before a balance sheet is not always the cover: Silvercorp's statement of
    financial position is preceded by a note, and in a combined filing an MD&A
    section can sit there. Either states the scale of its own tables, so
    excluding them here is the same rule _scale_window applies on the other
    side — otherwise narrowing only that side would have left the leak open.
    """
    if not fd.document_id:
        return []
    sections = list(
        FinancialDocumentSection.objects
        .filter(financial_document=fd)
        .values_list('section_type', 'first_chunk_index', 'last_chunk_index')
    )
    first = min((f for t, f, l in sections if t == section_type), default=None)
    if first is None or first == 0:
        return []
    excluded = _note_and_mda_chunks(sections)
    return [
        text for index, text in DocumentChunk.objects
        .filter(document_id=fd.document_id, chunk_index__gte=max(0, first - n),
                chunk_index__lt=first)
        .order_by('chunk_index').values_list('chunk_index', 'text')
        if index not in excluded
    ]


def extract_statement_metrics(fd: FinancialDocument) -> dict[str, Any]:
    """
    Cash, current assets and liabilities from the balance sheet (first
    numeric column = current period), working capital derived, plus whether
    the auditor's report or the notes carry the material-uncertainty
    going-concern language. Nulls where nothing readable.
    """
    out: dict[str, Any] = {
        'cash': None, 'total_current_assets': None, 'total_current_liabilities': None,
        'working_capital': None, 'currency': None, 'in_thousands': False,
        'in_millions': False, 'material_uncertainty': None,
    }
    balance = _section_chunks(fd, 'balance_sheet')
    if balance:
        text = '\n'.join(balance)
        # The scale and currency line ("expressed in thousands of Canadian
        # dollars") can be on the cover a few chunks before the classified
        # range, in the statement heading, or in the table header: scan the
        # lead-in chunks in full and the statement up to its first rows.
        first_row = text.find('\n|')
        header = '\n'.join(_lead_in_chunks(fd, 'balance_sheet', 3)) + '\n' + (
            text if first_row < 0 else text[: first_row + 400]
        )
        # The statement's own heading, then the rest of the filing around it:
        # the sibling statements carry the same scale and currency line, and
        # Docling sometimes drops it from the balance sheet alone.
        window = '\n'.join(_scale_window(fd, 'balance_sheet'))
        out['in_thousands'], out['currency'] = _scale_and_currency(header, window)
        # Producers report in millions. Read from the same text and the same
        # primary-statement window, so a note's own table cannot set it.
        scale = _scale_multiplier(header + '\n' + window)
        out['in_millions'] = scale == 1_000_000
        # A statement that names both scales with nothing to say which is the
        # money's publishes no figures rather than guessing.
        if scale is not None:
            for line in text.split('\n'):
                for key, pattern in _ROW_LABELS.items():
                    if out[key] is None and pattern.match(line):
                        parts = line.split('|')
                        value = _first_number(_drop_repeated_label(parts[1], parts[2:]))
                        if value is not None:
                            out[key] = value * scale
            # Most statements label no current subtotal at all, so walk the
            # table's blocks for whatever the labels did not answer.
            blocks = _current_block_totals(text)
            for key in ('total_current_assets', 'total_current_liabilities'):
                if out[key] is None and blocks[key] is not None:
                    out[key] = blocks[key] * scale
            _check_current_totals(out, blocks, scale)
            if out['total_current_assets'] is not None and out['total_current_liabilities'] is not None:
                out['working_capital'] = out['total_current_assets'] - out['total_current_liabilities']

    audit_text = '\n'.join(_section_chunks(fd, 'auditor_report', limit=3) + _section_chunks(fd, 'notes', limit=3))
    if audit_text:
        out['material_uncertainty'] = bool(
            _MATERIAL_UNCERTAINTY.search(audit_text) and _GOING_CONCERN.search(audit_text)
        )
    return out


def _aware(d: date, end_of_day: bool = False) -> datetime:
    return timezone.make_aware(datetime.combine(d, time.max if end_of_day else time.min))


def get_financial_filings(week_ending: date, window_days: int = 7) -> dict[str, Any]:
    start = week_ending - timedelta(days=window_days)
    period_floor = week_ending - timedelta(days=CURRENT_PERIOD_DAYS)

    qs = (
        FinancialDocument.objects
        .filter(discovered_at__gt=_aware(start, end_of_day=True),
                discovered_at__lte=_aware(week_ending, end_of_day=True),
                status__in=FILED_STATUSES,
                period_end__gte=period_floor,
                company__is_active=True, company__is_deleted=False)
        .select_related('company')
        .order_by('company__name', '-period_end', 'doc_kind')
    )

    # One row per (company, period): the statements and the MD&A for a
    # quarter are one filing to the reader. Balance-sheet figures come from
    # whichever document of the pair carries a balance sheet.
    grouped: dict[tuple[int, str], dict[str, Any]] = {}
    by_kind: Counter = Counter()
    flagged: set[tuple[int, str]] = set()
    metric_keys = (
        'cash', 'total_current_assets', 'total_current_liabilities',
        'working_capital', 'currency', 'material_uncertainty',
    )
    for fd in qs:
        c = fd.company
        key = (fd.company_id, fd.period_end.isoformat() if fd.period_end else '')
        row = grouped.get(key)
        if row is None:
            row = grouped[key] = {
                'company_id': fd.company_id,
                'company_name': c.name,
                'ticker': c.ticker_symbol,
                'slug': c.slug,
                'fiscal_year': fd.fiscal_year,
                'fiscal_quarter': fd.fiscal_quarter,
                'period_end': key[1] or None,
                'discovered_at': fd.discovered_at.date().isoformat(),
                'filings': [],
                **{k: None for k in metric_keys},
            }
        by_kind[fd.doc_kind] += 1
        row['filings'].append({
            'financial_document_id': fd.id,
            'doc_kind': fd.doc_kind,
            'includes_mda': fd.includes_mda,
            'status': fd.status,
            'url': fd.canonical_url or fd.source_url,
        })
        if fd.status == 'processed':
            metrics = extract_statement_metrics(fd)
            for k in metric_keys:
                if k == 'material_uncertainty':
                    continue
                if row[k] is None and metrics.get(k) is not None:
                    row[k] = metrics[k]
            # Going concern is OR across the pair, not first-non-null: a
            # False read from the statements must not mask a True from the
            # MD&A, which would leave the counter above the pills shown.
            if metrics.get('material_uncertainty') is not None:
                row['material_uncertainty'] = bool(
                    row['material_uncertainty'] or metrics['material_uncertainty']
                )
            if metrics.get('material_uncertainty'):
                flagged.add(key)
    filed = list(grouped.values())
    companies = {r['company_id'] for r in filed}

    prior4_count = FinancialDocument.objects.filter(
        discovered_at__gt=_aware(start - timedelta(days=28), end_of_day=True),
        discovered_at__lte=_aware(start, end_of_day=True),
        status__in=FILED_STATUSES,
        period_end__gte=start - timedelta(days=CURRENT_PERIOD_DAYS),
        company__is_active=True, company__is_deleted=False,
    ).count()

    due: list[dict[str, Any]] = []
    overdue = 0
    hs_qs = (
        FinancialHuntState.objects
        .filter(awaiting_deadline__isnull=False, hunt_status='active',
                company__is_active=True, company__is_deleted=False)
        .select_related('company')
        .order_by('awaiting_deadline')
    )
    # The catalogue is the truth about what has been filed; the hunt state's
    # latest_period_end can lag it by a run (1911 Gold sat "overdue" for the
    # quarter whose statements were already processed).
    # order_by() clears the model's default ordering, which would otherwise
    # join the GROUP BY and return one row per document.
    latest_catalogued: dict[int, date] = dict(
        FinancialDocument.objects
        .exclude(status='rejected').filter(period_end__isnull=False)
        .order_by().values('company_id').annotate(latest=Max('period_end'))
        .values_list('company_id', 'latest')
    )
    for hs in hs_qs:
        latest = max(
            hs.latest_period_end or date.min,
            latest_catalogued.get(hs.company_id, date.min),
        )
        if hs.awaiting_period_end and latest >= hs.awaiting_period_end:
            continue  # already filed
        if hs.awaiting_deadline < week_ending:
            overdue += 1
            days_left = (hs.awaiting_deadline - week_ending).days
        elif hs.awaiting_deadline <= week_ending + timedelta(days=DUE_HORIZON_DAYS):
            days_left = (hs.awaiting_deadline - week_ending).days
        else:
            continue
        c = hs.company
        due.append({
            'company_id': c.id,
            'company_name': c.name,
            'ticker': c.ticker_symbol,
            'slug': c.slug,
            'period_end': hs.awaiting_period_end.isoformat() if hs.awaiting_period_end else None,
            'deadline': hs.awaiting_deadline.isoformat(),
            'days_left': days_left,
            'overdue': days_left < 0,
            'is_annual': bool(
                hs.awaiting_period_end and hs.fiscal_year_end_month
                and hs.awaiting_period_end.month == hs.fiscal_year_end_month
            ),
        })

    return {
        'count': len(filed),
        'documents': sum(by_kind.values()),
        'companies': len(companies),
        'by_kind': dict(by_kind),
        'material_uncertainty_count': len(flagged),
        'prior4_weekly_avg': round(prior4_count / 4, 1),
        'items': filed,
        'due': due[:DUE_LIST_CAP],
        'due_total': len(due),
        'overdue_count': overdue,
        # Counted over the same companies the lists above can draw from, so
        # "N companies tracked" cannot exceed what the reader could ever see.
        'coverage': {
            'companies_hunted': FinancialHuntState.objects.filter(
                hunt_status='active',
                company__is_active=True, company__is_deleted=False,
            ).count(),
            'documents_catalogued': FinancialDocument.objects.exclude(status='rejected').filter(
                company__is_active=True, company__is_deleted=False,
            ).count(),
            'documents_processed': FinancialDocument.objects.filter(
                status='processed',
                company__is_active=True, company__is_deleted=False,
            ).count(),
        },
    }
