"""
The briefing's opening line (2026-12-08; the growth brief of that day,
rollout of the personality layer's rule: personality in a frame, never in a
claim about an issuer).

One dry line above the dashboard briefing's headline, chosen from fixed
templates filled with the briefing's own counts. Each template has a
condition, and is offered only when its condition holds on the briefing it
opens, so every number and every "no" in it is true of the window shown
below it. No model writes any of it. When several hold, one is picked by a
hash of the reader and the day: the same line on every reload and on both
pm2 instances, another line another day. None holding means no line.

Counts only (no company named), so the tier gate's teaser, which keeps the
stats and withholds the companies, has nothing to withhold here.

Four more on 2026-12-08 (the growth plan doc's "Copy adopted"): insider
sales with no buys, five or more releases (counted as the briefing lists
them, at most four a company), a technical report or financial filing, and a
Monday whose weekend brought no release or financing. The doc's "up to" line
is not built: the briefing does not carry how a round was announced.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

# The briefing lists four releases a company at most; five or more is a busy
# window.
MANY_RELEASES = 5
# Documents a reader reads for figures: reports and financial filings, not
# decks, fact sheets, maps or circulars.
LONG_DOCUMENTS = frozenset({'ni43101', 'pea', 'technical_report', 'financial_stmt',
                            'financial_statement', 'mda', 'annual_report'})


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _none_or(count: int) -> str:
    return 'none' if count == 0 else str(count)


def _weekday(iso: Optional[str]) -> Optional[str]:
    try:
        return date.fromisoformat(iso).strftime('%A') if iso else None
    except ValueError:
        return None


def _dates(blocks: List[Dict[str, Any]], kind: str) -> List[str]:
    return [str(item.get('date') or '') for b in blocks for item in (b.get(kind) or [])
            if isinstance(item, dict)]


def candidates(briefing: Dict[str, Any], today: Optional[date] = None) -> List[Tuple[str, str]]:
    """Every (key, text) whose condition holds on `briefing` (the dict
    build_briefing returns for a reader with a watchlist). `today` is the
    Toronto day the reader opens it, for the Monday line."""
    if not briefing.get('has_watchlist'):
        return []
    stats = briefing.get('stats') or {}
    blocks = briefing.get('companies') or []
    n = int(briefing.get('company_count') or len(blocks))
    if n < 1:
        return []
    days = int(briefing.get('window_days') or 7)
    window = f"the past {days} days"
    releases = int(stats.get('news_count') or 0)
    financings = int(stats.get('financing_count') or 0)
    documents = int(stats.get('document_count') or 0)
    buys = int(stats.get('insider_buy_count') or 0)
    sells = int(stats.get('insider_sell_count') or 0)
    with_financing = sum(1 for b in blocks if b.get('financings'))
    with_buys = sum(1 for b in blocks if (b.get('insider') or {}).get('buy_count'))
    with_sells = sum(1 for b in blocks if (b.get('insider') or {}).get('sell_count'))
    up, down = int(stats.get('day_up') or 0), int(stats.get('day_down') or 0)
    weekday = _weekday(briefing.get('session_date'))
    them = 'your company' if n == 1 else f"your {n} companies"

    out: List[Tuple[str, str]] = []
    if not (releases or financings or documents or buys or sells):
        out.append(('quiet', f"Nothing filed at {them} in {window}. "
                             "Nobody is obliged to have news."))
    if releases and not financings:
        out.append(('releases_no_financing',
                    f"{_n(releases, 'release', 'releases')} and no financings at {them} in {window}. "
                    "Read the tables before the headlines."))
    if with_financing:
        who = ('Your company' if n == 1
               else f"{with_financing} of your companies")
        out.append(('financing',
                    f"{who} recorded a financing in {window}. "
                    "The terms are below; the adjectives stayed in the release."))
    if with_buys or with_sells:
        if n > 1:
            text = (f"Insiders filed buys at {_none_or(with_buys)} of your {n} companies and sales "
                    f"at {_none_or(with_sells)} in {window}. Filings, not feelings.")
        else:
            text = (f"Insiders filed {_n(buys, 'buy', 'buys')} and {_n(sells, 'sale', 'sales')} "
                    f"at your company in {window}. Filings, not feelings.")
        out.append(('insiders', text))
    if weekday and not releases and (up or down):
        out.append(('tape', f"{up} up, {down} down at {weekday}'s close, and no releases in {window}. "
                            "The tape has spoken; the filings have not."))
    if with_sells and not with_buys:
        if n > 1:
            text = (f"Insiders filed sales at {with_sells} of your {n} companies and no buys in {window}. "
                    "The form has no field for reasons.")
        else:
            text = (f"Insiders filed {_n(sells, 'sale', 'sales')} and no buys at your company in {window}. "
                    "The form has no field for reasons.")
        out.append(('insider_sales', text))
    if releases >= MANY_RELEASES:
        out.append(('many_releases', f"{releases} releases below from {them}. "
                                     "Start with the ones that have tables."))
    long_docs = sum(1 for b in blocks for d in (b.get('documents') or [])
                    if isinstance(d, dict) and d.get('document_type') in LONG_DOCUMENTS)
    if long_docs:
        what = ('a technical report or financial filing' if long_docs == 1
                else f"{long_docs} technical reports and financial filings")
        out.append(('documents', f"{what[0].upper()}{what[1:]} arrived at {them} in {window}. "
                                 "They are where the numbers live."))
    if today is not None and today.weekday() == 0:
        weekend = {(today - timedelta(days=d)).isoformat() for d in (1, 2)}
        if not any(d in weekend for d in _dates(blocks, 'news') + _dates(blocks, 'financings')):
            out.append(('quiet_weekend', f"The weekend brought no release or financing at {them}. "
                                         "It usually doesn't."))
    return out


def opener(briefing: Dict[str, Any], user_id: int, today: date) -> Optional[Dict[str, str]]:
    """{'key', 'text'} for this reader today, or None. Never raises."""
    try:
        options = candidates(briefing, today)
        if not options:
            return None
        digest = hashlib.sha256(f"{user_id}:{today.isoformat()}".encode()).hexdigest()
        key, text = options[int(digest[:8], 16) % len(options)]
        return {'key': key, 'text': text}
    except Exception:  # noqa: BLE001 - a line is never worth a failed briefing
        return None
