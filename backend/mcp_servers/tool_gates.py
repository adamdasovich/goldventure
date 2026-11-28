"""
Tier rules for Socrates' tool results, in one place (2026-11-07).

The site gates its data views with ``core.entitlements.tier_gated``: below
Prospector a caller sees the first FREE_PREVIEW_COUNT rows of each list in
full and the rest cut to the row's identity. The open-financings list shows
five rows. The Financial Statements tab lists every filing but withholds the
balance-sheet figures, and the MD&A tab withholds the section text. Socrates
reached the same rows through its own tools and returned all of them, so the
model could read out what the page locks. Only the insider tools applied the
rules (``insiders_tools.gate_result``, 2026-10-24).

``gate_tool_result`` applies each view's rule to the matching tool's result
after the tool runs, before the model, the result cache or the Evidence panel
sees it. The chat client calls it for every tool
(``OptimizedClaudeClient._route_tool_call``), so a new tool is gated by adding
its rule to RULES, not by remembering to gate inside its handler.

Which view each rule copies:

    people_search_person          insider_people        stub=('filings',)
    screen_companies              insider_activity_board: insider figures on
                                  the first three rows only
    documents_search              company_financial_statements / company_mda: no text
    reports_get_content           from a financial filing; the PDF link stays
    financial_list_financings     open_financings: five open rounds in full
    insights_compare_stock_performance  stock_comparison  stub=('series', 'summary')
    insights_resource_growth      resource_growth       stub=('projects',)
    insights_daily_briefing       daily_briefing        stub=('companies',)
    insights_unusual_activity     unusual_activity      truncate=('unusual_days',)
    insights_dilution_history     dilution_tracker      stub=('financings',)
    insights_peer_valuation       peer_comparison       stub=('peers',)

Tools with no rule have no gated counterpart on the site and pass through:
the screener's own columns, news, prices and movers, the indexes, metals,
guides, the glossary, technical reports (their PDFs are linked free on every
profile), the economic re-rate, catalyst impact by release type and the
sector capital-flow aggregates (catalyst_impact and financing_flow gate only
their per-event and per-company rows, which these tools do not return). The
insiders_* tools gate themselves, because they also withhold dollar windows.

``resolve_effective_tier`` carries the beta override, so while
BETA_FREE_ACCESS is on every signed-in account is Prospector and nothing here
changes an answer. It takes effect the day the beta ends.
"""

from typing import Any, Callable, Dict, List, Tuple

from core.entitlements import FREE_PREVIEW_COUNT, IDENTITY_FIELDS, TIER_RANK

REQUIRED_TIER = 'prospector'

# core/views/open_financings.py FREE_PREVIEW_COUNT: that list shows more
# before locking than the investor tools do.
OPEN_FINANCINGS_PREVIEW = 5

# Tool rows name their subject under 'company' and 'project', which the views'
# IDENTITY_FIELDS do not list. A locked row keeps them, and its page link.
TOOL_IDENTITY_FIELDS = IDENTITY_FIELDS | {'company', 'project', 'url'}

# Document.document_type codes of financial filings, and their display labels
# (the report vector search's rows carry the label).
FINANCIAL_DOC_TYPES = frozenset({'financial_stmt', 'mda', 'annual_report'})
FINANCIAL_DOC_LABELS = frozenset({'Financial Statements', 'MD&A', 'Annual Report'})

# screen_companies' insider columns (insider_signals.net_by_company).
SCREEN_INSIDER_FIELDS = ('insider_net_value', 'insider_buys', 'insider_sells')

LOCKED_NOTE = ('The reader is below the Prospector tier: rows past the preview, and figures or text the '
               'site locks, are withheld here as on the site. Say so if they matter to the answer.')

Rule = Callable[[Dict[str, Any]], Tuple[Dict[str, Any], int]]


def entitled(user_tier: str) -> bool:
    """Prospector or above. `user_tier` is resolve_effective_tier's answer."""
    return TIER_RANK.get(user_tier or 'explorer', 0) >= TIER_RANK[REQUIRED_TIER]


def locked_row(row: Any):
    """A row cut to its identity, as entitlements.locked_row does for a view.
    None for anything that is not a dict."""
    if not isinstance(row, dict):
        return None
    stub = {k: (v if k in TOOL_IDENTITY_FIELDS else None) for k, v in row.items()}
    stub['is_locked'] = True
    return stub


def _stub_rows(rows: Any, keep: int = FREE_PREVIEW_COUNT) -> Tuple[Any, int]:
    """(rows, how many were locked): the first `keep` intact, the rest
    identity only. A non-list comes back unchanged."""
    if not isinstance(rows, list) or len(rows) <= keep:
        return rows, 0
    out: List[Any] = list(rows[:keep])
    for row in rows[keep:]:
        stub = locked_row(row)
        if stub is not None:
            out.append(stub)
    return out, len(rows) - keep


def _stub(*keys: str, also_lock: Tuple[str, ...] = (), clear: Tuple[str, ...] = ()) -> Rule:
    """tier_gated(stub=keys) for a tool result. The single-row keys in
    `also_lock` (a best or worst performer drawn from the whole list) are cut
    to identity when any row was locked, or when they are not one of the
    preview rows; when anything was locked the keys in `clear` (a ranking of
    every row) are set to None, so the withheld rows do not leak through a
    summary of them."""
    def rule(result):
        out, withheld = dict(result), 0
        for key in keys:
            rows, n = _stub_rows(out.get(key))
            if n:
                out[key] = rows
                withheld += n
        # A single-row summary is open only when it is one of the preview
        # rows. It is drawn from the whole list, which a `limit` can make
        # longer than the rows returned (peer valuation's most_expensive is
        # the last of every company ranked, not of the `results` sent).
        preview = [r for key in keys if isinstance(result.get(key), list)
                   for r in result[key][:FREE_PREVIEW_COUNT]]
        rows_locked = withheld > 0
        for key in also_lock:
            row = out.get(key)
            if isinstance(row, dict) and (rows_locked or row not in preview):
                out[key] = locked_row(row)
                withheld += 1
        if not withheld:
            return result, 0
        for key in clear:
            if key in out:
                out[key] = None
        return out, withheld
    return rule


def _truncate(*keys: str) -> Rule:
    """tier_gated(truncate=keys): rows past the preview are dropped."""
    def rule(result):
        out, withheld = dict(result), 0
        for key in keys:
            rows = out.get(key)
            if isinstance(rows, list) and len(rows) > FREE_PREVIEW_COUNT:
                withheld += len(rows) - FREE_PREVIEW_COUNT
                out[key] = rows[:FREE_PREVIEW_COUNT]
        return (out, withheld) if withheld else (result, 0)
    return rule


def _person(result):
    """insider_people: stub=('filings',). The per-company counts stay, as the
    insider board's teaser keeps its counts."""
    insider = result.get('insider')
    if not isinstance(insider, dict):
        return result, 0
    latest, n = _stub_rows(insider.get('latest'))
    if not n:
        return result, 0
    return {**result, 'insider': {**insider, 'latest': latest}}, n


def _screen(result):
    """The insider board shows its first three rows in full. The screener's
    own columns are free (the /companies directory), so only the insider
    figures go past the third row."""
    rows = result.get('rows')
    if not isinstance(rows, list):
        return result, 0
    out, withheld = [], 0
    for i, row in enumerate(rows):
        if (i >= FREE_PREVIEW_COUNT and isinstance(row, dict)
                and any(row.get(f) is not None for f in SCREEN_INSIDER_FIELDS)):
            row = {**row, **{f: None for f in SCREEN_INSIDER_FIELDS if f in row}, 'insider_locked': True}
            withheld += 1
        out.append(row)
    return ({**result, 'rows': out}, withheld) if withheld else (result, 0)


def _withhold_text(rows: List[Any], is_filing: Callable[[Dict], bool]) -> Tuple[List[Any], int]:
    out, withheld = [], 0
    for row in rows:
        if isinstance(row, dict) and row.get('text') and is_filing(row):
            row = {**row, 'text': None, 'is_locked': True}
            withheld += 1
        out.append(row)
    return out, withheld


def _is_filing_passage(row: Dict) -> bool:
    source = row.get('source') or {}
    return (source.get('document_type_code') in FINANCIAL_DOC_TYPES
            or source.get('document_type') in FINANCIAL_DOC_LABELS)


def _documents_search(result):
    """company_financial_statements and company_mda: below Prospector a filing is listed
    (its PDF is free) but neither its balance-sheet figures nor its MD&A text
    are shown. A passage is extracted text, so a passage from a financial
    filing keeps its source and loses its text. The technical arm can return
    filing passages too (TECHNICAL_REPORT_TYPES includes the filing types)."""
    out, withheld = dict(result), 0
    for arm, is_filing in (('technical', _is_filing_passage), ('financial', lambda row: True)):
        block = out.get(arm)
        if isinstance(block, dict) and isinstance(block.get('results'), list):
            rows, n = _withhold_text(block['results'], is_filing)
            if n:
                out[arm] = {**block, 'results': rows}
                withheld += n
    return (out, withheld) if withheld else (result, 0)


def _report_content(result):
    """The whole text of a financial filing: withheld, with the PDF link the
    profile gives everyone. Technical reports pass."""
    meta = result.get('metadata') or {}
    if result.get('content_type') != 'full_text' or meta.get('document_type_code') not in FINANCIAL_DOC_TYPES:
        return result, 0
    out = {k: v for k, v in result.items() if k not in ('content', 'char_count', 'truncated', 'note')}
    out.update({'content_type': 'url', 'content': None, 'file_url': meta.get('file_url')})
    return out, 1


def _financings(result):
    """open_financings: the first five open rounds in full, the rest cut to
    company and type. Closed rounds are free to any signed-in reader
    (/closed-financings), and Socrates requires one."""
    rows = result.get('financings')
    if not isinstance(rows, list):
        return result, 0
    out, open_seen, withheld = [], 0, 0
    for row in rows:
        if isinstance(row, dict) and row.get('is_closed') is False:
            open_seen += 1
            if open_seen > OPEN_FINANCINGS_PREVIEW:
                row = {**locked_row(row), 'type': row.get('type'), 'is_closed': False}
                withheld += 1
        out.append(row)
    return ({**result, 'financings': out}, withheld) if withheld else (result, 0)


RULES: Dict[str, Rule] = {
    'people_search_person': _person,
    'screen_companies': _screen,
    'documents_search': _documents_search,
    'reports_get_content': _report_content,
    'financial_list_financings': _financings,
    'insights_compare_stock_performance': _stub(
        'results', also_lock=('best_performer', 'worst_performer'), clear=('ranking_best_to_worst',)),
    'insights_resource_growth': _stub('projects'),
    'insights_daily_briefing': _stub('companies'),
    'insights_unusual_activity': _truncate('unusual_days'),
    'insights_dilution_history': _stub('financings'),
    'insights_peer_valuation': _stub('results', also_lock=('most_expensive',)),
    # The pages' own gates (tier_gated(stub=...) on their views), 2026-11-28.
    'insights_liquidity': _stub('results', also_lock=('company',)),
    'insiders_placement_takeup': _stub('rounds'),
}


def gate_tool_result(tool_name: str, result: Any, user_tier: str) -> Any:
    """`result` as a reader of `user_tier` may see it.

    Unchanged for Prospector and above, for a tool with no rule, and when the
    rule withheld nothing. Otherwise a gated copy (the tool's own result is
    never mutated) carrying the flags the insider tools set: is_locked,
    required_tier, preview_count, locked_count and a note for the model.
    """
    if entitled(user_tier) or not isinstance(result, dict):
        return result
    rule = RULES.get(tool_name)
    if rule is None:
        return result
    gated, withheld = rule(result)
    if not withheld:
        return result
    return {
        **gated,
        'is_locked': True,
        'required_tier': REQUIRED_TIER,
        'preview_count': FREE_PREVIEW_COUNT,
        'locked_count': withheld,
        'locked_note': LOCKED_NOTE,
    }
