"""
Claude narrative generation for the weekly industry report.

Single API call produces the executive summary plus a one-sentence gloss for
each of the top developments, grounded in the release/report/financing
attached by scoring.py and every release of the company in the window.

The gloss used to be asked "why this company moved, citing its catalyst", so
it asserted a cause for whatever the type-weight picker attached (GENM
"despite - or in reaction to - dilution", BYN's LIFE offering read as life of
mine), and said "move appears technical" whenever the only releases were not
is_material. It now states what coincided with the move, with the price
change that followed each release, and never a cause (2026-09-28).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import anthropic
from django.conf import settings

from core.models import Financing, NewsRelease


logger = logging.getLogger(__name__)

NARRATIVE_MODEL = 'claude-sonnet-4-6'

DOCUMENT_TYPE_LABELS = {
    'ni43101': 'NI 43-101 technical report',
    'pea': 'Preliminary economic assessment (PEA)',
}

SYSTEM_PROMPT = (
    "You are a mining-industry analyst writing the executive section of a "
    "weekly market report for institutional investors and mining "
    "professionals. Output must be factual, sourced from the provided data, "
    "and free of speculation, marketing language, or generic commentary. "
    "Do not invent numbers. If a data point isn't provided, omit the claim."
)


def _round2(value: Any) -> float | None:
    """Two decimals for a figure the model will quote verbatim; None stays None."""
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _digest_for_prompt(data: dict[str, Any]) -> dict[str, Any]:
    """
    Trim the full data_snapshot to just what narrative needs. Keeps the
    prompt small and deterministic.
    """
    breadth = (data.get('breadth') or {})
    prev = (data.get('previous_week') or {})
    return {
        'week_ending': data.get('week_ending'),
        # Market breadth across every priced junior, so the summary can speak
        # to the whole market rather than the five biggest moves.
        'breadth': breadth.get('summary'),
        'breadth_prior_week': prev.get('breadth'),
        'commodity_cohorts': [
            {'commodity': c['commodity'], 'n': c['n'], 'median_return_pct': c['median'],
             'pct_up': c['pct_up'], 'metal_wow_change_pct': c.get('metal_wow')}
            for c in breadth.get('cohorts', [])
        ],
        'metals': [
            {
                'label': m['label'],
                'end_price': m['end_price'],
                'unit': m['unit'],
                'wow_change_pct': m['wow_change_pct'],
                'trend_4w': m['trend_4w'],
            }
            for m in data.get('metals', [])
        ],
        # The snapshot's *_usd names are historical: the amounts are each
        # issuer's own currency, CAD for nearly every row. Passed to the model
        # under honest names so it does not print US$.
        'financings_summary': {
            'count': data.get('financings', {}).get('count', 0),
            'total_amount_cad': data.get('financings', {}).get('total_amount_usd', 0),
            'by_commodity': [
                {'commodity': c.get('commodity'), 'count': c.get('count'),
                 'amount_cad': c.get('amount_usd')}
                for c in data.get('financings', {}).get('by_commodity', [])
            ],
        },
        # The JMI indexes: the platform's own price indexes of the juniors,
        # so the summary can put the week's breadth on a level.
        'jmi_indexes': [
            {
                'name': ix.get('name'),
                # Rounded here as well as in the collector: the model quotes
                # what it is given, and older snapshots carry raw floats.
                'level': _round2(ix.get('level')),
                'wow_change_pct': _round2(ix.get('wow_change_pct')),
                'since_base_pct': _round2(ix.get('since_base_pct')),
                'base': ix.get('base_label'),
                'members': ix.get('members'),
                'equal_weighted_small_sample': bool(ix.get('small_sample')),
                'new_this_month': bool(ix.get('is_new')),
                'best_member': (
                    {'name': ix['best'].get('name'), 'ticker': ix['best'].get('ticker'),
                     'weekly_return_pct': ix['best'].get('ret_pct')}
                    if ix.get('best') else None
                ),
                'worst_member': (
                    {'name': ix['worst'].get('name'), 'ticker': ix['worst'].get('ticker'),
                     'weekly_return_pct': ix['worst'].get('ret_pct')}
                    if ix.get('worst') else None
                ),
                'added': ix.get('added') or [],
                'removed': ix.get('removed') or [],
            }
            for ix in data.get('indexes', []) or []
        ],
        'technical_reports_count': len(data.get('technical_reports', [])),
        'financial_filings': {
            'count': (data.get('financial_filings') or {}).get('count', 0),
            'companies': (data.get('financial_filings') or {}).get('companies', 0),
            'material_uncertainty_count': (data.get('financial_filings') or {}).get('material_uncertainty_count', 0),
            # due is capped for display; due_total is the real count.
            'due_within_30_days': (
                (data.get('financial_filings') or {}).get('due_total')
                if (data.get('financial_filings') or {}).get('due_total') is not None
                else len((data.get('financial_filings') or {}).get('due', []))
            ),
            'overdue': (data.get('financial_filings') or {}).get('overdue_count', 0),
            'flagged_companies': [
                {'ticker': f.get('ticker'), 'company_name': f.get('company_name'),
                 'cash': f.get('cash'), 'working_capital': f.get('working_capital'),
                 'currency': f.get('currency')}
                for f in (data.get('financial_filings') or {}).get('items', [])
                if f.get('material_uncertainty')
            ][:5],
        },
        'material_releases_count': len(data.get('material_releases', [])),
        'emerging_themes': [
            {'token': t['token'], 'count_this_week': t['count_this_week'],
             'is_new': t['is_new']}
            for t in data.get('emerging_themes', [])[:5]
        ],
        'top_developments': [
            {
                'rank': i + 1,
                'company_name': d.get('company_name'),
                'ticker': d.get('ticker'),
                'weekly_return_pct': d.get('weekly_return_pct'),
                'window': f"close {d.get('start_date')} to close {d.get('end_date')}",
                'primary_commodity': d.get('primary_commodity'),
                'sector_zscore': d.get('sector_zscore'),
                'catalyst': _catalyst_for_prompt(d.get('catalyst')),
                'releases_in_window': [
                    {
                        'date': r.get('release_date'),
                        'title': r.get('title'),
                        'type': r.get('type_label'),
                        'on_opening_day': r.get('on_opening_day'),
                        'first_trading_day': r.get('first_trading_day'),
                        'day_return_pct': r.get('day_return_pct'),
                        'next_day_return_pct': r.get('next_day_return_pct'),
                    }
                    for r in d.get('releases_in_window') or []
                ],
            }
            for i, d in enumerate(data.get('top_developments', []))
        ],
    }


def _catalyst_for_prompt(catalyst: dict[str, Any] | None) -> dict[str, Any] | None:
    """The picked catalyst with its internal codes swapped for display words.
    The model quoted the codes: DSV's gloss said the release was 'classified
    as drill_results in the data'."""
    if not catalyst:
        return None
    out = {k: v for k, v in catalyst.items()
           if k not in ('release_type', 'financing_type', 'amount_raised_usd', 'document_type')}
    if catalyst.get('release_type'):
        out['type'] = dict(NewsRelease.RELEASE_TYPES).get(catalyst['release_type'], 'Other')
    if catalyst.get('document_type'):
        out['type'] = DOCUMENT_TYPE_LABELS.get(catalyst['document_type'], 'Technical report')
    if catalyst.get('kind') == 'financing':
        out['type'] = dict(Financing.FINANCING_TYPES).get(catalyst.get('financing_type'), 'Financing')
        if catalyst.get('amount_raised_usd') is not None:
            out['amount'] = catalyst.get('amount_raised_usd')
            out['currency'] = catalyst.get('currency') or 'CAD'
    return out


USER_PROMPT_TEMPLATE = """Below is the structured data for this week's mining industry report.

Generate a JSON response with EXACTLY this shape:
{{
  "executive_summary": "<2-3 sentence overview covering the dominant metal move, broad junior performance (use the breadth numbers: share of companies up, median move, and how that compares with the prior week; name the strongest and weakest commodity cohort), the JMI Junior Mining Index's level and week change when jmi_indexes is given (one clause; a sub-index only where its move differs from the master's), and most notable catalyst class. Reference specific numbers from the data only.>",
  "development_glosses": [
    {{"rank": 1, "gloss": "<one sentence on what the company published during its move: name the release(s) or catalyst by title and date, with the share-price change that followed (day_return_pct / next_day_return_pct). State timing only, never cause.>"}},
    ...
  ],
  "theme_note": "<one optional sentence on the strongest emerging theme, or null if none stand out>",
  "filings_note": "<one optional sentence on the week's financial filings: how many companies filed statements, and any whose auditor flagged a material uncertainty about going concern, naming them with their cash position if provided; null if no filings>"
}}

Rules:
- Use exact ticker symbols and numeric values from the data; do not round to different precision.
- Glosses describe what coincided with a move, not why it happened. Never write that a release caused, drove, triggered or explained a move, or that shares moved "on", "after", "despite" or "in reaction to" it; write that the move came in a week in which the company released X on DATE, and give the day_return_pct that followed. Do not speculate about motives, dilution or market reaction.
- A top development's releases are `catalyst` plus `releases_in_window` (every release of the company in the week, of any type). A release with on_opening_day true was published on the day the week's opening close was struck and belongs to this week only if issued after that close; say so if you cite it.
- If a top development has no catalyst and no releases_in_window, say plainly that the company published no news release in the window and there is no clear company catalyst. Do not call the move "technical".
- Refer to releases by their titles. Never mention data fields, types or classifications (no "classified as", no labels such as drill_results).
- "LIFE" in a financing means the Listed Issuer Financing Exemption, a Canadian prospectus exemption; it has nothing to do with life of mine.
- Financing amounts are in the stated currency: write C$ for CAD, never a bare $ or US$ for them.
- jmi_indexes are this platform's own price indexes of TSX, TSX-V and CSE junior miners (the JMI Junior Mining Index and its commodity sub-indexes), in Canadian dollars; each row's `base` says the level it was set to and when. Call each by its name exactly; never call one an ETF, a fund or a third party's index. Where new_this_month is true, one phrase may say the index is new. A sub-index marked equal_weighted_small_sample has too few members to be capitalisation-weighted; do not read a sector call into it.
- The executive_summary must NOT use generic phrases like "the mining sector saw mixed action".
- Reply with JSON only, no markdown fences, no prose before or after.

DATA:
{data_json}
"""


def _empty_narrative(reason: str) -> dict[str, Any]:
    return {
        'executive_summary': f'(narrative generation skipped: {reason})',
        'development_glosses': [],
        'theme_note': None,
    }


def generate_narrative(data: dict[str, Any]) -> dict[str, Any]:
    """
    Call Claude to produce executive summary + per-development glosses.
    Returns a dict with keys: executive_summary, development_glosses, theme_note.

    Failure-tolerant: any error returns a stub so the report still renders.
    """
    api_key = getattr(settings, 'ANTHROPIC_API_KEY', '') or ''
    if not api_key:
        logger.warning("ANTHROPIC_API_KEY missing — skipping narrative generation")
        return _empty_narrative('ANTHROPIC_API_KEY missing')

    digest = _digest_for_prompt(data)
    if not digest['top_developments']:
        return _empty_narrative('no top developments to narrate')

    prompt = USER_PROMPT_TEMPLATE.format(data_json=json.dumps(digest, indent=2))

    try:
        client = anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=NARRATIVE_MODEL,
            max_tokens=1500,
            system=SYSTEM_PROMPT,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = ''.join(
            block.text for block in response.content
            if getattr(block, 'type', None) == 'text'
        ).strip()

        # Strip accidental fences just in case the model adds them
        if text.startswith('```'):
            text = text.split('\n', 1)[1].rsplit('```', 1)[0].strip()
            if text.startswith('json'):
                text = text[4:].lstrip()

        parsed = json.loads(text)
        # Coerce expected shape
        return {
            'executive_summary': str(parsed.get('executive_summary', '')).strip(),
            'development_glosses': [
                {'rank': int(g.get('rank', 0)), 'gloss': str(g.get('gloss', '')).strip()}
                for g in parsed.get('development_glosses', []) or []
            ],
            'theme_note': (parsed.get('theme_note') or None),
            'filings_note': (parsed.get('filings_note') or None),
        }

    except json.JSONDecodeError as e:
        logger.error("Narrative JSON parse failed: %s; raw=%r", e, text[:500])
        return _empty_narrative('LLM returned non-JSON')
    except Exception as e:
        logger.exception("Narrative generation failed")
        return _empty_narrative(f'API error: {type(e).__name__}')


# A top development with no catalyst and no gloss fell through to render.py's
# 'No material release in window — move appears technical.' That is the false
# claim b80 was about (VLI +50% had an option release typed 'other'), and it
# still printed whenever the Sonnet call failed, returned bad JSON or skipped
# a rank. Every such development now gets a gloss written from the data in
# code: timing only, like the prompt asks for, and never 'technical'.
NO_RELEASE_GLOSS = 'No news release in the window; no clear company catalyst.'


def _signed_pct(value: Any) -> str | None:
    try:
        return f'{float(value):+.1f}%'
    except (TypeError, ValueError):
        return None


def fallback_gloss(dev: dict[str, Any]) -> str:
    """The newest release in the window with the price change around it, or
    the plain no-release sentence. Plain text: render.py escapes glosses."""
    releases = dev.get('releases_in_window') or []
    if not releases:
        return NO_RELEASE_GLOSS
    r = releases[0]   # get_mover_releases lists newest first
    text = f'Latest release in the window: "{r.get("title") or "untitled"}"'
    if r.get('release_date'):
        text += f' ({r["release_date"]})'
    if r.get('on_opening_day'):
        text += ', on the opening day, so it counts only if issued after that close'
    day, nxt = _signed_pct(r.get('day_return_pct')), _signed_pct(r.get('next_day_return_pct'))
    moves = []
    if day and r.get('first_trading_day'):
        moves.append(f'{day} on {r["first_trading_day"]}')
    if nxt:
        moves.append(f'{nxt} the session after')
    if moves:
        text += '; shares ' + ' and '.join(moves)
    return text + '.'


def fill_missing_glosses(narrative: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """Give every top development without a catalyst a gloss when the model
    did not. One with a catalyst keeps render.py's catalyst-title fallback."""
    glosses = [g for g in narrative.get('development_glosses') or [] if g.get('gloss')]
    have = {g.get('rank') for g in glosses}
    added = [
        {'rank': i, 'gloss': fallback_gloss(dev)}
        for i, dev in enumerate(data.get('top_developments') or [], start=1)
        if i not in have and not (dev.get('catalyst') or {}).get('title')
    ]
    if not added:
        return narrative
    return {**narrative, 'development_glosses': sorted(glosses + added, key=lambda g: g['rank'])}


def attach_narrative(data: dict[str, Any]) -> dict[str, Any]:
    """Returns a new dict with `narrative` populated."""
    return {**data, 'narrative': fill_missing_glosses(generate_narrative(data), data)}
