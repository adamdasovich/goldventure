"""
The share count a company's own filing states, read from the processed
MD&A's "outstanding share data" section, as a check on the exchange's
figure the weekly refresh writes (tasks_share_counts).

Why: TMX Money's count lags the issuer's filings. On 2026-10-15 it still
had Strike Point at 7,239,241 (the post-consolidation count) when 95M
receipts had converted on 2026-10-06 and the company's own MD&A said
102,239,241; the admin had to set the count by hand and hold it. The
filing says what the exchange has not caught up with, and 158 companies
have an `mda_share_data` section on file (2026-10-19).

What the sections look like (prod, 2026-10-19), and the three rules:

- A sentence: "As at August 13, 2026, there were 577,819,843 outstanding
  Common Shares compared to 532,845,270 outstanding shares at December
  31, 2025" (Freegold); "As at the date of this MD&A, September 16, 2026,
  the Company had 258,799,171 common shares issued and outstanding"
  (Canada Nickel); "As of the date of this Interim MD&A ... (a)
  236,945,816 Common Shares" (Power Metallic, no date: the report date).
  The first figure followed by "shares" in the sentence, dated by the
  sentence's first date; the comparative comes second by convention.
- A table row: "| Common Shares | $ 483,598,209 | $ 487,630,909 |" under
  a header "| | As at February 28, 2026 | Date of this MD&A |" (Outcrop),
  or "| Common shares | 156,563,934 | 175,611,888 |" under "| Security
  description | June 30, 2026 | Date of report |" (Blue Lagoon). The
  column is chosen from the header: a "date of this MD&A / report"
  column first, else the latest date or year, else the first cell (a
  note's comparative is the older figure and comes second).
- A roll-forward: "| Balance, August 28, 2026 | 147,961,825 |" rows
  (Peruvian Metals, Sun Peak): the latest dated Balance row, and only
  when the heading or the table's header names common shares, because
  option and RSU tables roll forward the same way (E3, Nicola).

A figure with no date is as at the report date, after the period end, so
it outranks one dated at the period end (Lode Gold: "As at December 31,
2025 ... 50,773,166 shares" then "since the ... year end, the Company has
61,967,636 shares"). Counts outside 1M-20B are ignored. Nothing here
writes: the refresh reports a filing that disagrees with the exchange by
more than FILING_TOLERANCE, and `manage.py share_count_filings` lists the
figures.
"""
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Tuple

from core.trading_calendar import today_et
from mcp_servers.financial_hunter import _dates_with_pos as dates_with_pos

MIN_COUNT = 1_000_000
MAX_COUNT = 20_000_000_000
# The exchange's count and the filing's differ by more than this: reported.
FILING_TOLERANCE = Decimal('0.25')
# A filing older than this says nothing about today's count.
MAX_FILING_AGE_DAYS = 270

_NUMBER = r'\d{1,3}(?:,\d{3}){2,}'
_SHARES_AFTER = re.compile(
    rf'(?<![\d,.$])(?P<n>{_NUMBER})(?!,\d)\s+(?:issued\s+and\s+outstanding\s+|outstanding\s+|issued\s+)?'
    r'(?:common\s+|ordinary\s+)?shares?\b(?!\s+(?:options?|purchase|units?|rights?|warrants?|capital))',
    re.IGNORECASE)
# A figure introduced by an issuance, a grant or an instrument is not the
# count: "granted options exercisable to acquire 3,100,000 common shares",
# "issued 3,622,500 common shares", "options to purchase an aggregate of
# 3,200,000 common shares" (Aston Bay, Nuvau, Metals Creek 2026-10-19).
# "issued and outstanding" is the count's own phrase and is removed first.
_ISSUED_AND_OUTSTANDING = re.compile(r'issued\s+and\s+outstanding', re.IGNORECASE)
_NOT_A_COUNT = re.compile(
    r'\b(?:issued?|issuance|issuing|grant(?:ed|s)?|acquire|purchase|exercis\w*|receive|convert\w*|'
    r'cancel\w*|settle\w*|subscri\w*|options?|warrants?|units?|rsus?|dsus?|psus?|debentures?)\b',
    re.IGNORECASE)
_OUTSTANDING = re.compile(r'outstanding', re.IGNORECASE)
_SHARES_BEFORE = re.compile(
    rf'(?:common\s+|ordinary\s+)?shares?\s+(?:issued\s+and\s+)?outstanding\s*(?:of|was|were|is|:|totall?ed)?\s*'
    rf'(?P<n>{_NUMBER})(?!,\d)', re.IGNORECASE)
_ROW_SHARES = re.compile(
    r'^\|\s*(?:total\s+)?(?:number\s+of\s+)?(?:common|ordinary)?\s*shares?'
    r'(?:\s+(?:issued\s+and\s+outstanding|issued|outstanding))?\s*(?:\([^)]*\))?\s*\|(?P<cells>.+)$',
    re.IGNORECASE | re.MULTILINE)
_ROW_BALANCE = re.compile(r'^\|\s*(?:closing\s+|ending\s+)?balance\b(?P<rest>[^|]*)\|(?P<cells>.+)$',
                          re.IGNORECASE | re.MULTILINE)
_REPORT_DATE = re.compile(r'date\s+of\s+(?:this\s+|the\s+)?(?:interim\s+|annual\s+)?(?:md\s*&\s*a|mda|report|filing)',
                          re.IGNORECASE)
_SHARE_CONTEXT = re.compile(r'common\s+shares|ordinary\s+shares|shares?\s+(?:issued|outstanding)|share\s+capital|'
                            r'outstanding\s+share', re.IGNORECASE)
_NOT_SHARES = re.compile(r'options?|warrants?|units?|rsu|dsu|psu|debenture|exercise\s+price|weighted',
                         re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r'(?<=[.;])\s+|\n')
_SINCE = re.compile(r'(?:since|after|subsequent\s+to|following|from|between)\s+(?:the\s+)?$', re.IGNORECASE)
_YEAR = re.compile(r'(?<!\d)((?:19|20)\d{2})(?!\d)')


def _to_int(cell: str) -> Optional[int]:
    m = re.search(_NUMBER, cell.replace('$', '').replace(' ', ''))
    if not m:
        return None
    n = int(m.group(0).replace(',', ''))
    return n if MIN_COUNT <= n <= MAX_COUNT else None


def _cells(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip('|').split('|')]


def _first_date(text: str) -> Optional[date]:
    found = [d for _, d in dates_with_pos(text) if d]
    return found[0] if found else None


def _header_for(text: str, row_start: int) -> Optional[str]:
    """The header line of the table a row at `row_start` belongs to: the
    first '|' line of the block of consecutive '|' lines above it."""
    lines = text[:row_start].split('\n')
    header = None
    for line in reversed(lines[:-1] if lines and lines[-1] == '' else lines):
        if not line.lstrip().startswith('|'):
            break
        header = line
    return header


def _column_choice(header: Optional[str], ncells: int) -> Tuple[Optional[int], Optional[date]]:
    """(column index, as_of) the header picks: a report-date column, else
    the latest dated or year-labelled column, else None (first cell)."""
    if not header:
        return None, None
    cells = _cells(header)
    best: Optional[Tuple[Tuple[int, date], int, Optional[date]]] = None
    for i, cell in enumerate(cells):
        if i >= ncells:
            break
        if _REPORT_DATE.search(cell):
            return i, None
        d = _first_date(cell)
        if d is None:
            y = _YEAR.search(cell)
            if y:
                d = date(int(y.group(1)), 12, 31)
                key = ((0, d), i, None)
            else:
                continue
        else:
            key = ((0, d), i, d)
        if best is None or key[0] > best[0]:
            best = key
    if best is None:
        return None, None
    return best[1], best[2]


def extract_share_count(text: str, heading: str = '') -> List[Dict]:
    """Every share-count figure the text states, as {'count', 'as_of',
    'how'}; `as_of` None means as at the report date."""
    out: List[Dict] = []
    if not text:
        return out
    share_context = bool(_SHARE_CONTEXT.search(heading or ''))

    # Sentences.
    for sentence in _SENTENCE_SPLIT.split(text):
        if sentence.lstrip().startswith('|') or not _OUTSTANDING.search(sentence):
            continue
        m = _SHARES_AFTER.search(sentence) or _SHARES_BEFORE.search(sentence)
        if not m:
            continue
        n = _to_int(m.group('n'))
        # The 45 characters before the figure: "granted ... exercisable to
        # acquire N" and "issued N" are in them; a clause earlier in a long
        # sentence ("warrant exercise activity ... since the year end, the
        # Company has N shares", Lode Gold) is not.
        lead = _ISSUED_AND_OUTSTANDING.sub('', sentence[max(0, m.start() - 45):m.start()])
        if n is None or _NOT_A_COUNT.search(lead):
            continue
        dates = [(p, d) for p, d in dates_with_pos(sentence) if d]
        # "since the December 31, 2025 year end, the Company has N shares":
        # a date introduced as a starting point is not the figure's.
        before = [d for p, d in dates if p < m.start()
                  and not _SINCE.search(sentence[max(0, p - 25):p])]
        after = [d for p, d in dates if p >= m.start()]
        if before:
            as_of = before[0]
        elif _REPORT_DATE.search(sentence[:m.start()]):
            # "As of the date of this MD&A, the Company has N shares ...
            # compared to M at June 30, 2025": the date after is the
            # comparative's, not this figure's.
            as_of = None
        else:
            as_of = after[0] if after else None
        out.append({'count': n, 'as_of': as_of, 'how': 'sentence'})

    # Table rows naming shares.
    for m in _ROW_SHARES.finditer(text):
        cells = _cells('|' + m.group('cells'))
        numeric = [(i, _to_int(c)) for i, c in enumerate(cells)]
        numeric = [(i, n) for i, n in numeric if n is not None]
        if not numeric:
            continue
        header = _header_for(text, m.start())
        col, as_of = _column_choice(header, len(cells) + 1)
        chosen = None
        if col is not None:
            # Header cells include the label column; the row's cells here
            # start after the label, so the header index is one ahead.
            chosen = next((n for i, n in numeric if i + 1 == col), None)
        if chosen is None:
            chosen, as_of = numeric[0][1], None
        out.append({'count': chosen, 'as_of': as_of, 'how': 'table'})

    # Roll-forwards: the latest dated Balance row of a share table. The
    # shares column is the header cell that names shares; without a header
    # the section heading must, and the first numeric cell is taken.
    balances: List[Tuple[date, int]] = []
    for m in _ROW_BALANCE.finditer(text):
        header = _header_for(text, m.start()) or ''
        header_cells = _cells(header) if header else []
        share_col = next((i for i, c in enumerate(header_cells)
                          if _SHARE_CONTEXT.search(c) and not _NOT_SHARES.search(c)), None)
        if share_col is None and not (share_context and not _NOT_SHARES.search(header)):
            continue
        d = _first_date(m.group('rest'))
        if d is None:
            continue
        cells = _cells('|' + m.group('cells'))
        if share_col is not None:
            n = _to_int(cells[share_col - 1]) if 0 < share_col <= len(cells) else None
        else:
            n = next((_to_int(c) for c in cells if _to_int(c) is not None), None)
        if n is not None:
            balances.append((d, n))
    if balances:
        d, n = max(balances, key=lambda t: t[0])
        out.append({'count': n, 'as_of': d, 'how': 'rollforward'})
    return out


def choose(candidates: Iterable[Dict], period_end: Optional[date]) -> Optional[Dict]:
    """The latest-dated figure; an undated one is as at the report date,
    after the period end."""
    floor = (period_end + timedelta(days=1)) if period_end else date.min
    best = None
    for c in candidates:
        key = c['as_of'] or floor
        if best is None or key > best[0]:
            best = (key, c)
    return best[1] if best else None


def filing_share_count(company) -> Optional[Dict]:
    """The latest processed filing's stated count for a company, or None."""
    from django.db.models import F
    from .models import DocumentChunk, FinancialDocument, FinancialDocumentSection
    # nulls_last: a row with no period end would sort first on Postgres.
    fd = (FinancialDocument.objects
          .filter(company=company, status='processed', document__isnull=False,
                  sections__section_type='mda_share_data')
          .order_by(F('period_end').desc(nulls_last=True), '-id').first())
    if fd is None:
        return None
    candidates: List[Dict] = []
    for s in FinancialDocumentSection.objects.filter(financial_document=fd, section_type='mda_share_data'):
        text = '\n'.join(DocumentChunk.objects
                         .filter(document_id=fd.document_id, chunk_index__gte=s.first_chunk_index,
                                 chunk_index__lte=s.last_chunk_index)
                         .order_by('chunk_index').values_list('text', flat=True))
        candidates += extract_share_count(text, s.heading)
    best = choose(candidates, fd.period_end)
    if best is None:
        return None
    return {'count': best['count'], 'as_of': best['as_of'], 'how': best['how'],
            'document_id': fd.document_id, 'financial_document_id': fd.id,
            'doc_kind': fd.doc_kind, 'period_end': fd.period_end, 'fiscal_year': fd.fiscal_year,
            'period_label': fd.period_label}


def judge(company, f: Dict, tolerance: Decimal, today: date) -> Tuple[str, Optional[Decimal], str]:
    """(verdict, ratio, why) for a filing's figure against the count on
    file: 'ok' within tolerance; 'old' when the filing is past
    MAX_FILING_AGE_DAYS (the count has had time to move; Prospector
    Metals' latest processed MD&A is Q2 2021); 'consolidation' when a
    restatement of the price history with the same ratio, reaching the
    filing's date, explains it (CopperEx 10:1, 2026-09-17); else
    'disagrees'."""
    if not company.shares_outstanding:
        return 'no_count', None, 'no count on file'
    ratio = Decimal(f['count']) / Decimal(company.shares_outstanding)
    if 1 - tolerance < ratio < 1 + tolerance:
        return 'ok', ratio, ''
    # A row with no period end (Faraday's Q2 2024 MD&A) is dated by its
    # fiscal year's end at the latest.
    effective = f['as_of'] or f['period_end'] or (date(f['fiscal_year'], 12, 31) if f.get('fiscal_year') else None)
    if effective and (today - effective).days > MAX_FILING_AGE_DAYS:
        return 'old', ratio, f"the filing is {(today - effective).days} days old"
    from .index_calc import split_markers
    for marker, a, b, through in split_markers([company.id]).get(company.id, []):
        if a > 0 and b > 0 and (effective is None or effective <= through) \
                and abs(ratio * b / a - 1) < Decimal('0.1'):
            return 'consolidation', ratio, f"the {marker} restatement explains it"
    return 'disagrees', ratio, ''


def filing_row(company, f: Dict, verdict: str, ratio: Optional[Decimal], why: str) -> Dict:
    return {'company_id': company.id, 'name': company.name, 'ticker': company.ticker_symbol,
            'exchange': company.exchange, 'ours': company.shares_outstanding or 0,
            'ours_source': company.shares_outstanding_source, 'ours_as_of': company.shares_outstanding_as_of,
            'filing': f['count'], 'as_of': f['as_of'], 'period_label': f['period_label'],
            'period_end': f['period_end'], 'document_id': f['document_id'], 'how': f['how'],
            'ratio': ratio if ratio is not None else Decimal(0), 'verdict': verdict, 'why': why}


def filing_disagreements(companies, tolerance: Decimal = FILING_TOLERANCE, today: Optional[date] = None) -> List[Dict]:
    """Companies whose latest filing states a count more than `tolerance`
    away from the one on file, the filing recent and the gap not a
    restated consolidation. Reads only."""
    today = today or today_et()
    out: List[Dict] = []
    for c in companies:
        if not c.shares_outstanding:
            continue
        f = filing_share_count(c)
        if f is None:
            continue
        verdict, ratio, why = judge(c, f, tolerance, today)
        if verdict == 'disagrees':
            out.append(filing_row(c, f, verdict, ratio, why))
    return out


def format_disagreement(d: Dict) -> str:
    when = d['as_of'].isoformat() if d['as_of'] else f"the report date of its {d['period_label']} filing"
    stale = ''
    if d['as_of'] and d['ours_as_of'] and d['as_of'] < d['ours_as_of']:
        stale = f"; the filing's date is {(d['ours_as_of'] - d['as_of']).days} days before the exchange's"
    why = f"; {d['why']}" if d.get('why') else ''
    if d.get('verdict') == 'disagrees':
        why += ("; the exchange is below the filing: it may lag the filing" if d['ratio'] > 1 else
                "; the exchange is above the filing: shares issued since, or the wrong issuer's count")
    return (f"{d['name']} ({d['exchange'].upper()}:{d['ticker']}, id {d['company_id']}): on file "
            f"{d['ours']:,} ({d['ours_source'] or 'unknown'} {d['ours_as_of'] or ''}); filing says "
            f"{d['filing']:,} as at {when} ({d['ratio']:.2f}x, document {d['document_id']}, {d['how']}){stale}{why}")
