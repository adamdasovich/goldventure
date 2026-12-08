"""
The Friday Weekly Snapshot's watchlist block (2026-12-02).

The Snapshot is the one email every account gets (opt-out, CASL footer and
one-click unsubscribe), and in the 28 days to 2026-11-25 about 600 sends of
it brought 2 visits: it says the same thing to everyone. The Saturday
watchlist briefing, which is about the reader's own companies, is opt-in and
was on for 6 of 179 accounts. This block puts the reader's own week at the
top of the email they already receive: what was recorded at their watched
companies in the seven days to the send (releases, financing events, insider
trades, new technical reports and filings: core/tasks_alerts.collect_alerts
with fixed settings, so a reader's digest choices do not empty it). A reader
who watches nothing gets one line and a link to pick their metals.

Put in at send time beside the Socrates block (the template's
`<!-- socrates-block -->` comment, core/socrates_emails.py), so the stored
report, its PDF and the browser view are unchanged.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from django.utils import timezone
from django.utils.html import escape

SITE_URL = 'https://juniorminingintelligence.com'
CAMPAIGN = 'snapshot_watchlist'
WINDOW = timedelta(days=7)
MAX_COMPANIES = 5
# Every event kind, no price alert: the Saturday briefing has the prices.
PREFS = {'news': True, 'financings': True, 'insiders': True, 'documents': True,
         'price_move_pct': None}


def _href(path: str) -> str:
    """`path` on the site with the campaign's tags, before any #fragment."""
    path, _, fragment = path.partition('#')
    tags = f'utm_source=email&utm_medium=email&utm_campaign={CAMPAIGN}'
    url = f'{SITE_URL}{path}{"&" if "?" in path else "?"}{tags}'
    return f'{url}#{fragment}' if fragment else url


def _plural(n: int, one: str, many: str) -> str:
    return f'{n} {one if n == 1 else many}'


def _counts_line(block: dict) -> str:
    parts = []
    if block.get('news'):
        parts.append(_plural(len(block['news']), 'release', 'releases'))
    if block.get('financings'):
        parts.append(_plural(len(block['financings']), 'financing event', 'financing events'))
    if block.get('insiders'):
        buys = sum(1 for t in block['insiders'] if t.get('is_buy'))
        sells = len(block['insiders']) - buys
        bits = []
        if buys:
            bits.append(_plural(buys, 'insider buy', 'insider buys'))
        if sells:
            bits.append(_plural(sells, 'insider sell', 'insider sells'))
        parts.extend(bits)
    if block.get('documents'):
        parts.append(_plural(len(block['documents']), 'new report or filing', 'new reports or filings'))
    return ' · '.join(parts)


def week_at_watched(user, now=None) -> Optional[dict]:
    """{'watched': n, 'companies': [...busiest first]} for the seven days to
    `now`, or None when the reader watches nothing."""
    from .tasks_alerts import _watched_companies, collect_alerts
    from .trading_calendar import today_et

    watched = _watched_companies(user)
    if not watched:
        return None
    now = now or timezone.now()
    digest = collect_alerts(user, now - WINDOW, now, today_et(), prefs=PREFS)
    return {'watched': len(watched), 'companies': (digest or {}).get('companies') or []}


PREVIEW_ROWS = 3


def preview(user, now=None) -> dict:
    """The same seven days for the email offers on the site (2026-12-08):
    the first-Watch prompt (components/WatchEmailPrompt.tsx) and Start
    here's email step show the reader what the email would have said about
    their own companies before asking. Since 2026-12-02, 5 of 10 new
    accounts watched five companies and 1 switched an email on.

    {'watched': n, 'active': companies with anything, 'window_days': 7,
     'companies': [{company_id, name, ticker, line}] busiest first, three}.
    Counts only: no headline or insider value, so the tier gate on insider
    amounts has nothing to withhold here.
    """
    week = week_at_watched(user, now=now)
    if week is None:
        return {'watched': 0, 'active': 0, 'window_days': WINDOW.days, 'companies': []}
    rows = week['companies']
    return {
        'watched': week['watched'],
        'active': len(rows),
        'window_days': WINDOW.days,
        'companies': [{'company_id': b['company_id'], 'name': b['name'],
                       'ticker': b.get('ticker') or '', 'line': _counts_line(b)}
                      for b in rows[:PREVIEW_ROWS]],
    }


def _box(heading: str, body: str) -> str:
    """The Socrates block's light frame (core/socrates_emails.snapshot_block_html)."""
    return (
        '<div style="background:#faf6ec;border:1px solid #e6d9b8;border-left:3px solid #b8860b;'
        'padding:9px 11px;margin:10px 0 6px 0;font-family:Helvetica,Arial,sans-serif;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:.06em;'
        f'text-transform:uppercase;color:#8a6508;">{heading}</div>{body}</div>'
    )


def watchlist_block_html(user, now=None) -> str:
    """The block for one recipient. '' only on an error the caller logs."""
    week = week_at_watched(user, now=now)
    if week is None:
        return _box(
            'Your companies',
            '<div style="font-size:13px;line-height:1.45;color:#1a1a1a;margin-top:5px;">'
            'Watch the companies you follow and this email opens with what happened '
            'at them each week: releases, financings, insider trades and new reports.</div>'
            f'<div style="margin-top:6px;"><a href="{escape(_href("/dashboard#start-here"))}" '
            'style="color:#8a6508;font-weight:700;font-size:13px;">Pick your metals &rarr;</a></div>',
        )

    rows = week['companies']
    if not rows:
        body = (
            '<div style="font-size:13px;line-height:1.45;color:#1a1a1a;margin-top:5px;">'
            f'Nothing was recorded at your {_plural(week["watched"], "watched company", "watched companies")} '
            'in the past seven days.</div>'
        )
    else:
        items = ''.join(
            '<div style="font-size:13px;line-height:1.45;color:#1a1a1a;margin-top:5px;">'
            f'<a href="{escape(_href(f"/companies/{b["company_id"]}"))}" '
            f'style="color:#1a1a1a;font-weight:700;text-decoration:none;">{escape(b["name"])}</a>'
            + (f' <span style="color:#666;">{escape(b["ticker"])}</span>' if b.get('ticker') else '')
            + f'<br><span style="color:#444;">{escape(_counts_line(b))}</span></div>'
            for b in rows[:MAX_COMPANIES]
        )
        more = len(rows) - MAX_COMPANIES
        if more > 0:
            items += (f'<div style="font-size:12px;color:#666;margin-top:5px;">'
                      f'and {_plural(more, "more company", "more companies")}.</div>')
        body = items
    body += (f'<div style="margin-top:8px;"><a href="{escape(_href("/dashboard"))}" '
             'style="color:#8a6508;font-weight:700;font-size:13px;">Open your briefing &rarr;</a></div>')
    return _box('At your companies this week', body)
