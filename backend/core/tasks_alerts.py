"""
Daily watchlist alerts digest: one email an evening to each reader with it
on (User.email_alerts_enabled; opt-in until 2026-12-08, on by default since
and switched on that day for every account that had not said no to email,
the owner's decision), listing what
was recorded at their watched companies since their previous digest:

  news        new NewsRelease rows (title, Haiku summary, link)
  financings  rounds recorded, closed, upsized, tranche-closed (FinancingAmendment)
  insiders    open-market common-share trades by insiders (InsiderFiling.signal())
  documents   a technical report or financial filing processed for the company
              (Document, since 2026-12-02)
  price       a close-to-close move of at least the reader's threshold, today

`User.alert_settings()` says which of the four a reader wants. A reader with
nothing to report gets no email. Beat runs it at 6:15 PM ET every day on the
`default` queue: after the 4:30 PM price fetch and the 6 PM index retry, so
the day's closes are in. The 9:30 PM insider fetch lands in the next day's
digest.

Windows are fixed, not "since the last run": each digest covers up to the
day's 6 PM Toronto cutoff, and the next one starts at the previous digest's
cutoff (or its send time, when it went out early from the command). Nothing
recorded between two digests is skipped or sent twice, whatever time the
task actually starts. No previous digest: the last 24 hours. A reader away
for a week gets at most three days back.

One digest per reader per Toronto day, logged in WeeklyMailLog(kind='alerts',
week_ending=<the digest's date>) exactly as the weekly mails are, so a
redelivery under acks_late does not mail anyone twice.

`manage.py send_watchlist_alerts` prints who would get what (dry run by
default); `--apply` sends.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Callable, Dict, Optional

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.db.models import Q
from django.utils import timezone

from .tasks import (
    WEEKLY_MAIL_SOFT_LIMIT, WEEKLY_MAIL_TIME_LIMIT, _log_weekly_mail, log_task_failure,
)
from .money import financing_amount as _money, scaled as _scaled
from .trading_calendar import PRICE_JUMP_RATIO, today_et

logger = logging.getLogger(__name__)

ALERTS_KIND = 'alerts'
# The day's window closes at 6 PM Toronto, before the 6:15 PM run.
DIGEST_CUTOFF = time(18, 0)
DEFAULT_WINDOW = timedelta(hours=24)
MAX_WINDOW = timedelta(hours=72)
# A release first seen today but dated weeks ago is an onboarding backfill
# or a late crawl of an old page, not news.
NEWS_RELEASE_MAX_AGE_DAYS = 7
# Same idea for SEDI: a trade filed months late is recorded but not "today".
INSIDER_TRANSACTION_MAX_AGE_DAYS = 60
# And for financings: the onboarding backfill and the flag auto-fill record
# rounds announced months ago, and a late close or upsize can be entered for
# an old round. Only events dated inside this window are news.
FINANCING_EVENT_MAX_AGE_DAYS = 7
# Documents (2026-12-02): what a reader of a junior acts on, a new NI 43-101
# / PEA / technical report or a quarterly or annual filing. Decks, fact
# sheets and circulars are left out (a deck is refreshed every few weeks).
# The pipelines also store old filings (the financial hunt backfills two
# years; a crawl fix finds an old report), so a document is news only when
# its own date is recent. A technical report the worker stored with no date
# yet counts: a report's date is filled in after it is stored, and a new
# report is rare enough to mention.
DOCUMENT_LABELS = {
    'ni43101': 'NI 43-101 technical report',
    'pea': 'Preliminary economic assessment',
    'technical_report': 'Technical report',
    'financial_stmt': 'Financial statements',
    'mda': 'MD&A',
    'annual_report': 'Annual report',
}
TECHNICAL_DOCUMENT_TYPES = ('ni43101', 'pea', 'technical_report')
DOCUMENT_MAX_AGE_DAYS = 120
PER_COMPANY_LIMIT = 5
PRICE_LOOKBACK_DAYS = 10

AMENDMENT_VERBS = {
    'upsize': 'Upsized',
    'downsize': 'Downsized',
    'reprice': 'Repriced',
    'tranche': 'Tranche closed',
    'close': 'Closed',
    'extend': 'Closing extended',
}


def _cutoff(day):
    """6 PM in Toronto (settings.TIME_ZONE) on `day`, as an aware datetime."""
    return timezone.make_aware(datetime.combine(day, DIGEST_CUTOFF))


def digest_window(user, today, now):
    """(since, until) for this reader's digest dated `today`."""
    from .models.users import WeeklyMailLog

    until = min(now, _cutoff(today))
    prev = (WeeklyMailLog.objects.filter(user=user, kind=ALERTS_KIND, week_ending__lt=today)
            .order_by('-week_ending').first())
    if prev is not None:
        # run_alerts records the end of the window that digest covered
        # (6 PM, or the run's start for an early manual send) in window_end,
        # so the next window begins exactly where it stopped. A row without
        # one falls back to its sent_at.
        since = min(_cutoff(prev.week_ending), prev.window_end or prev.sent_at)
    else:
        since = until - DEFAULT_WINDOW
    return max(since, until - MAX_WINDOW), until


def _when(dt) -> str:
    """'6:00 PM ET on Monday, November 2' (no %-d: glibc-only)."""
    local = timezone.localtime(dt)
    hour = local.hour % 12 or 12
    return (f"{hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'} ET on "
            f"{local.strftime('%A, %B')} {local.day}")


def _watched_companies(user):
    """The briefing's watchlist, found without creating one (the same rule
    as the briefing and the header badge: company_scope)."""
    from .company_scope import find_default_watchlist

    watchlist = find_default_watchlist(user)
    if watchlist is None:
        return []
    return list(watchlist.companies.filter(is_deleted=False)
                .only('id', 'name', 'ticker_symbol', 'exchange', 'website'))


def collect_alerts(user, since, until, today, prefs: Optional[Dict] = None) -> Optional[Dict]:
    """
    The digest for one reader over (since, until], or None when the
    watchlist is empty or nothing the reader asked for happened. `prefs`
    replaces the reader's own digest settings (the Friday Snapshot's
    watchlist block passes its own, core/snapshot_watchlist.py).
    {'date', 'date_label', 'since', 'since_label', 'until', 'counts',
     'insider_values_withheld', 'companies': [{company_id, name, ticker,
     news[], financings[], insiders[], documents[], price_move}]}, busiest
    company first.
    """
    from .entitlements import meets_tier
    from .models import (
        Document, Financing, FinancingAmendment, InsiderFiling, NewsRelease, StockPrice,
    )
    from .views.dashboard import _ticker_display

    companies = _watched_companies(user)
    if not companies or since >= until:
        return None
    prefs = prefs or user.alert_settings()
    ids = [c.id for c in companies]
    exchange_of = {c.id: c.exchange for c in companies}
    blocks = {
        # No ticker means no ticker: _ticker_display falls back to the name,
        # which the email printed twice beside the name.
        c.id: {'company_id': c.id, 'name': c.name,
               'ticker': _ticker_display(c) if (c.ticker_symbol or '').strip() else '',
               'website': (c.website or '').strip(),
               'news': [], 'financings': [], 'insiders': [], 'documents': [],
               'price_move': None}
        for c in companies
    }
    window = {'created_at__gt': since, 'created_at__lte': until}

    if prefs['news']:
        releases = (NewsRelease.objects
                    .filter(NewsRelease.shown_q(), company_id__in=ids,
                            release_date__gte=today - timedelta(days=NEWS_RELEASE_MAX_AGE_DAYS),
                            **window)
                    .only('id', 'company_id', 'title', 'summary', 'url', 'release_date')
                    .order_by('-release_date', '-id'))
        for n in releases:
            items = blocks[n.company_id]['news']
            if len(items) < PER_COMPANY_LIMIT:
                items.append({'title': n.title, 'summary': (n.summary or '').strip(),
                              'url': n.url, 'date': n.release_date.isoformat()})

    if prefs['financings']:
        events = defaultdict(list)  # company_id -> [(date, text)]
        closed_by_amendment = set()
        recent = today - timedelta(days=FINANCING_EVENT_MAX_AGE_DAYS)
        amendments = (FinancingAmendment.objects
                      .filter(financing__company_id__in=ids, financing__is_deleted=False,
                              effective_date__gte=recent, **window)
                      .exclude(kind='supersede')
                      .select_related('financing')
                      .order_by('effective_date', 'id'))
        for a in amendments:
            f = a.financing
            ex = exchange_of.get(f.company_id)
            verb = AMENDMENT_VERBS.get(a.kind, a.get_kind_display())
            if a.kind in ('upsize', 'downsize') and a.previous_amount is not None:
                detail = f'{_money(a.previous_amount, ex)} to {_money(a.new_amount, ex)}'
            elif a.kind == 'tranche':
                # financing_lifecycle.record_tranche stores the running
                # total: previous_amount before this tranche, new_amount
                # after it. The tranche is the difference, and the total is
                # this amendment's, not the round's latest (a later tranche
                # in the same window would overstate this one).
                if a.new_amount is not None and a.previous_amount is not None:
                    detail = (f'{_money(a.new_amount - a.previous_amount, ex)}, '
                              f'{_money(a.new_amount, ex)} closed to date')
                else:
                    detail = _money(a.new_amount, ex)
            else:
                detail = _money(a.new_amount if a.new_amount is not None else f.amount_raised_usd, ex)
            events[f.company_id].append(
                (a.effective_date, f'{verb}: {f.get_financing_type_display()}, {detail}'))
            if a.kind == 'close':
                closed_by_amendment.add(f.id)
        for f in Financing.objects.filter(company_id__in=ids, is_deleted=False,
                                          announced_date__gte=recent, **window):
            # The amount as announced: amount_raised_usd is rewritten in
            # place by an upsize or a close (financing_lifecycle), which
            # kept the original in original_amount.
            announced = f.original_amount if f.original_amount is not None else f.amount_raised_usd
            events[f.company_id].append(
                (f.announced_date, f'Announced: {f.get_financing_type_display()}, '
                                   f'{_money(announced, exchange_of.get(f.company_id))}'))
        for f in (Financing.objects
                  .filter(company_id__in=ids, is_deleted=False, is_closed=True,
                          closed_at__gt=since, closed_at__lte=until)
                  .filter(Q(closing_date__gte=recent)
                          | Q(closing_date__isnull=True, announced_date__gte=recent))):
            if f.id not in closed_by_amendment:
                events[f.company_id].append(
                    (f.closing_date or f.announced_date,
                     f'Closed: {f.get_financing_type_display()}, '
                     f'{_money(f.amount_raised_usd, exchange_of.get(f.company_id))}'))
        for cid, rows in events.items():
            # Newest first, as news and insiders are: on a busy day the cut
            # drops the oldest steps, never the close.
            rows.sort(key=lambda r: r[0] or date.min, reverse=True)
            blocks[cid]['financings'] = [{'date': d.isoformat() if d else None, 'text': t}
                                         for d, t in rows[:PER_COMPANY_LIMIT]]

    # Below Prospector the briefing says that insiders traded, not for how
    # much (views/dashboard._redact_insider_money); the digest keeps the line.
    entitled = meets_tier(user)
    withheld = False
    if prefs['insiders']:
        filings = (InsiderFiling.objects
                   .filter(company_id__in=ids,
                           transaction_date__gte=today - timedelta(days=INSIDER_TRANSACTION_MAX_AGE_DAYS),
                           first_seen_at__gt=since, first_seen_at__lte=until)
                   .signal()
                   .order_by('-transaction_date', '-tmx_transaction_id'))
        for f in filings:
            items = blocks[f.company_id]['insiders']
            if len(items) >= PER_COMPANY_LIMIT:
                continue
            units = abs(f.amount)
            text = f'{f.insider_name or "An insider"}'
            if f.relationship:
                text += f' ({f.relationship})'
            text += f', {units:,.0f} shares'
            if entitled and f.unit_price:
                currency = f.price_currency or 'CAD'
                text += f' at {f.unit_price:.3f} {currency}'
                if f.market_value:
                    text += f' ({_scaled(f.market_value)} {currency})'
            elif not entitled:
                withheld = True
            text += f', traded {f.transaction_date.isoformat()}'
            items.append({'is_buy': f.amount > 0, 'text': text})

    if prefs['documents']:
        recent_doc = today - timedelta(days=DOCUMENT_MAX_AGE_DAYS)
        docs = (Document.objects
                .filter(company_id__in=ids, is_public=True,
                        document_type__in=list(DOCUMENT_LABELS), **window)
                .filter(Q(document_date__gte=recent_doc)
                        | Q(document_date__isnull=True,
                            document_type__in=TECHNICAL_DOCUMENT_TYPES))
                .only('id', 'company_id', 'title', 'document_type', 'document_date', 'file_url')
                .order_by('-created_at', '-id'))
        for d in docs:
            items = blocks[d.company_id]['documents']
            if len(items) < PER_COMPANY_LIMIT:
                items.append({
                    'kind': DOCUMENT_LABELS.get(d.document_type, 'Document'),
                    'title': d.title,
                    'date': d.document_date.isoformat() if d.document_date else None,
                    'url': d.file_url,
                })

    threshold = prefs['price_move_pct']
    if threshold:
        latest_two = defaultdict(list)
        for row in (StockPrice.objects
                    .filter(company_id__in=ids, date__gte=today - timedelta(days=PRICE_LOOKBACK_DAYS),
                            date__lte=today)
                    .order_by('company_id', '-date')
                    .values('company_id', 'date', 'close_price', 'currency')):
            if len(latest_two[row['company_id']]) < 2:
                latest_two[row['company_id']].append(row)
        for cid, rows in latest_two.items():
            # Only today's close: yesterday's move went out yesterday.
            if len(rows) < 2 or rows[0]['date'] != today:
                continue
            close, prev = rows[0]['close_price'], rows[1]['close_price']
            if not prev or not close:
                continue
            ratio = close / prev
            # A 5x print is a feed error or an unrestated consolidation (the
            # index freezes such a name too), not a move to email about.
            if ratio >= PRICE_JUMP_RATIO or ratio <= Decimal(1) / PRICE_JUMP_RATIO:
                continue
            change = float((close - prev) / prev * 100)
            if abs(change) >= float(threshold):
                blocks[cid]['price_move'] = {
                    'close': float(close), 'previous_close': float(prev),
                    'previous_date': rows[1]['date'].isoformat(),
                    'currency': rows[0]['currency'] or 'CAD',
                    'change_pct': round(change, 2),
                }

    def weight(b):
        return (len(b['news']) + 2 * len(b['financings']) + 2 * len(b['insiders'])
                + 2 * len(b['documents']) + (3 if b['price_move'] else 0))

    active = sorted((b for b in blocks.values() if weight(b)), key=weight, reverse=True)
    if not active:
        return None
    local_today = timezone.localtime(until)
    return {
        'date': today.isoformat(),
        'date_label': f"{local_today.strftime('%A, %B')} {local_today.day}",
        'since': since.isoformat(),
        'since_label': _when(since),
        'until': until.isoformat(),
        'insider_values_withheld': withheld,
        'counts': {
            'news': sum(len(b['news']) for b in active),
            'financings': sum(len(b['financings']) for b in active),
            'insiders': sum(len(b['insiders']) for b in active),
            'documents': sum(len(b['documents']) for b in active),
            'price_moves': sum(1 for b in active if b['price_move']),
        },
        'companies': active,
    }


def _describe(digest: Dict) -> str:
    c = digest['counts']
    names = ', '.join(b['ticker'] or b['name'] for b in digest['companies'])
    return (f"{c['news']} releases, {c['financings']} financing events, "
            f"{c['insiders']} insider trades, {c.get('documents', 0)} documents, "
            f"{c['price_moves']} price moves ({names})")


def run_alerts(apply: bool = False, user_id: Optional[int] = None,
               report: Optional[Callable[[str], None]] = None, now=None) -> Dict:
    """
    Build (and with `apply`, send and log) today's digests. `report` gets
    one line per reader; the management command passes its stdout.
    """
    from .email_service import SITE_URL, EmailService
    from .models import User
    from .models.users import WeeklyMailLog
    from .views.dashboard import alerts_email_token

    say = report or (lambda line: logger.info('[ALERTS] %s', line))
    now = now or timezone.now()
    today = today_et()
    users = (User.objects.filter(email_alerts_enabled=True, is_active=True)
             .exclude(email='').order_by('id'))
    if user_id:
        users = users.filter(pk=user_id)
    done = set(WeeklyMailLog.objects.filter(kind=ALERTS_KIND, week_ending=today)
               .values_list('user_id', flat=True))

    sent = skipped = failed = already = would_send = 0
    try:
        for user in users:
            if user.id in done:
                already += 1
                continue
            try:
                since, until = digest_window(user, today, now)
                digest = collect_alerts(user, since, until, today)
                if digest is None:
                    skipped += 1
                    continue
                # The address only on the command's screen (an operator asked
                # for it); the beat run logs ids, so journald holds no
                # subscriber list.
                who = f"user {user.id} <{user.email}>" if report else f"user {user.id}"
                line = f"{who}: {_describe(digest)}"
                if not apply:
                    would_send += 1
                    say(f"would send to {line}")
                    continue
                unsubscribe_url = (f'{SITE_URL}/api/alerts-email/unsubscribe/'
                                   f'?token={alerts_email_token(user)}')
                if EmailService.send_watchlist_alerts(user, digest, unsubscribe_url):
                    _log_weekly_mail(user, ALERTS_KIND, today)
                    # The window's end, not the moment the loop reached this
                    # reader, is where the next digest starts: in a long run
                    # those differ, and rows recorded in between would fall
                    # into neither digest.
                    (WeeklyMailLog.objects
                     .filter(user=user, kind=ALERTS_KIND, week_ending=today)
                     .update(window_end=until))
                    sent += 1
                    say(f"sent to {line}")
                else:
                    failed += 1
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:  # noqa: BLE001
                logger.exception("Watchlist alerts failed for user %s: %s", user.id, e)
                failed += 1
    except SoftTimeLimitExceeded:
        logger.error(f"Watchlist alerts: soft time limit after sent={sent}; "
                     f"the rest go out on the redelivery or tomorrow")

    result = {'date': today.isoformat(), 'apply': apply, 'sent': sent,
              'would_send': would_send, 'skipped_nothing_new': skipped,
              'failed': failed, 'already_sent': already}
    logger.info("Watchlist alerts: %s", result)
    return result


@shared_task(bind=True, time_limit=WEEKLY_MAIL_TIME_LIMIT, soft_time_limit=WEEKLY_MAIL_SOFT_LIMIT,
             on_failure=log_task_failure)
def send_watchlist_alerts_task(self):
    """Beat, 6:15 PM ET daily, `default` queue. See the module docstring."""
    return run_alerts(apply=True)
