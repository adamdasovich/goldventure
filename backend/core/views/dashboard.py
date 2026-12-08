"""
User-dashboard API endpoints.

Powers the Personalized Daily Briefing: a watchlist of companies plus a
recent-activity digest (price moves, news, financings, new documents) with
a generated headline.
"""

import logging
from datetime import date, timedelta

from django.core.cache import cache
from django.core import signing
from django.http import HttpResponse
from django.views.decorators.http import require_GET
from django.utils import timezone

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status as http_status

from ..briefing_prices import (
    add_carried_bases, closes_by_company, index_session, price_block, read_window,
    session_date,
)
from ..company_scope import find_default_watchlist, live_companies, with_commodity
from ..entitlements import FREE_PREVIEW_COUNT, tier_gated
from ..index_briefing import company_vs_index, index_strip
from ..models import (
    Company, Watchlist, NewsRelease, Financing, Document, User,
    InsiderCoverageState, InsiderFiling, Project, SocratesDialogue,
)
from ..models.indexes import ensure_definitions
from ..trading_calendar import today_et
from .query_params import int_param

logger = logging.getLogger(__name__)

BRIEFING_WINDOW_DAYS = 7
BRIEFING_CACHE_SECONDS = 1800  # 30 minutes
# While the day's closes are awaited the briefing says so (closes_pending),
# and is kept only this long, so the line cannot outlive their arrival by
# more than a few minutes.
CLOSES_PENDING_CACHE_SECONDS = 300
MARKET_CLOSE_HOUR = 16  # Toronto


def closes_pending(session, today, now=None) -> bool:
    """The market has closed for today and the briefing's figures are still
    an earlier session's: a trading day, 4 PM Toronto or later, and the
    session read is before today (the fetch runs at 4:30 PM; the index then
    takes the day). The page then names the day its figures are from
    (2026-12-04, the personality layer's error states)."""
    from ..trading_calendar import is_trading_day
    now = now or timezone.localtime(timezone.now())
    return bool(session and session < today and is_trading_day(today) and now.hour >= MARKET_CLOSE_HOUR)
NOTABLE_MOVE_PCT = 5.0         # a price move this big counts as "activity"


def _briefing_cache_key(user_id):
    # v2 (2026-11-24): the price block gained the session's move and the
    # window's base date. A new key, so no briefing built before that deploy
    # is served for its remaining half hour.
    return f'daily_briefing_v2_{user_id}'


def _day_label(day):
    """'Monday, November 23': a session as the headline names it."""
    return f"{day.strftime('%A')}, {day.strftime('%B')} {day.day}"


def _up_down(pct):
    """'up 5.3%', 'down 10.6%' or 'flat' at the one decimal the briefing prints."""
    if round(pct, 1) > 0:
        return f"up {pct:.1f}%"
    if round(pct, 1) < 0:
        return f"down {abs(pct):.1f}%"
    return "flat"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _get_default_watchlist(user):
    """Return the user's default watchlist (company_scope.find_default_watchlist),
    creating one if none exists."""
    watchlist = find_default_watchlist(user)
    if watchlist is None:
        watchlist = Watchlist.objects.create(
            user=user, name='My Watchlist', is_default=True,
        )
    return watchlist


def _ticker_display(company):
    """Human ticker, e.g. 'GROY.TSXV' — without doubling an existing suffix."""
    ticker = (company.ticker_symbol or '').strip()
    exchange = (company.exchange or '').upper()
    if not ticker:
        return company.name
    if '.' in ticker:
        return ticker
    return f"{ticker}.{exchange}" if exchange else ticker


def _company_brief(company):
    return {
        'id': company.id,
        'name': company.name,
        'slug': company.slug,
        'ticker': _ticker_display(company),
        'exchange': company.exchange,
    }


def _redact_insider_money(blocks, stats):
    """Below Prospector, the briefing says that insiders acted, not how much.

    The company profile withholds the same figures and the weekly report's
    public surfaces were capped for this reason on 2026-09-27; the briefing
    was still handing a free-tier reader the net dollar value across their
    watchlist and the top buyer's figure. Counts, tickers and the fact of a
    cluster stay, so the teaser is still worth seeing.
    """
    for block in blocks:
        insider = block.get('insider') or {}
        for key in ('buy_value', 'sell_value', 'net_value'):
            if key in insider:
                insider[key] = None
        if len(insider.get('items') or []) > FREE_PREVIEW_COUNT:
            insider['items'] = insider['items'][:FREE_PREVIEW_COUNT]
    stats['insider_net_value'] = None
    for key in ('top_insider_buyer', 'top_cluster'):
        if stats.get(key):
            stats[key]['value'] = None


def _build_headline(blocks, stats, company_count, indexes=(), session=None, weekly=False):
    """
    Compose a short, human briefing headline from the aggregated data.
    Deterministic (no LLM) but varies with what actually happened.
    `indexes` is the JMI strip (core/index_briefing.py).

    The dashboard's headline (`weekly` False) opens on the last completed
    session, named by its weekday, and gives the seven days after it as
    seven days. The Saturday email's (`weekly`) keeps to the week: on a
    Saturday the seven days to Friday's close are the week.
    """
    label = 'company' if company_count == 1 else 'companies'
    top_gainer = stats.get('top_gainer')
    top_loser = stats.get('top_loser')
    news_count = stats['news_count']
    financing_count = stats['financing_count']

    # A material news item makes the best "notably" hook.
    material = None
    for c in blocks:
        for n in c['news']:
            if n['is_material']:
                material = (c['ticker'], n['title'])
                break
        if material:
            break

    parts = []

    # Insiders paying market price with their own cash lead everything; a
    # cluster of them beats a single buyer.
    cluster = stats.get('top_cluster')
    buyer = stats.get('top_insider_buyer')
    if cluster:
        amount = f" (C${cluster['value']:,.0f})" if cluster.get('value') else ''
        parts.append(
            f"{cluster['insiders']} insiders at {cluster['ticker']} bought on the open market "
            f"within days of each other{amount}."
        )
    elif buyer:
        # value is withheld below Prospector, so the sentence carries the
        # fact without the figure.
        amount = f" of C${buyer['value']:,.0f}" if buyer.get('value') else ''
        # The insider window is the trailing seven days, which on the
        # dashboard is not "this week" from Monday to Thursday.
        when = 'over the past seven days' if session and not weekly else 'this week'
        parts.append(
            f"Insiders at {buyer['ticker']} were net buyers{amount} "
            f"of stock on the open market {when}."
        )

    # Then the strongest price signal: the session's first on the dashboard,
    # each figure with the period it was measured over.
    daily = bool(session) and not weekly
    weekday = session.strftime('%A') if daily else None
    price_parts = []
    if daily:
        day_gainer = stats.get('top_day_gainer')
        day_loser = stats.get('top_day_loser')
        if day_gainer and day_gainer['change_pct'] >= 3:
            price_parts.append(
                f"{day_gainer['ticker']} led your watchlist on {weekday}, "
                f"up {day_gainer['change_pct']:.1f}%."
            )
        elif day_loser and day_loser['change_pct'] <= -3:
            price_parts.append(
                f"{day_loser['ticker']} was the weakest name on your watchlist on {weekday}, "
                f"down {abs(day_loser['change_pct']):.1f}%."
            )
        if top_gainer and top_gainer['change_pct'] >= 3:
            price_parts.append(
                f"Over the past seven days {top_gainer['ticker']} is up "
                f"{top_gainer['change_pct']:.1f}%, the most on your watchlist."
            )
        elif top_loser and top_loser['change_pct'] <= -3:
            price_parts.append(
                f"Over the past seven days {top_loser['ticker']} is down "
                f"{abs(top_loser['change_pct']):.1f}%, the most on your watchlist."
            )
    elif top_gainer and top_gainer['change_pct'] >= 3:
        price_parts.append(
            f"{top_gainer['ticker']} led your watchlist, "
            f"up {top_gainer['change_pct']:.1f}% over the past week."
        )
    elif top_loser and top_loser['change_pct'] <= -3:
        price_parts.append(
            f"{top_loser['ticker']} had the roughest week on your watchlist, "
            f"down {abs(top_loser['change_pct']):.1f}%."
        )

    if price_parts:
        parts.extend(price_parts)
    elif news_count == 0 and financing_count == 0 and not parts:
        # `not parts`: insiders buying together is the strongest signal the
        # briefing carries, and this branch used to discard the sentence
        # already written above and call the week quiet anyway.
        # The dashboard's window is the trailing seven days, a "week" only
        # in the Saturday email.
        quiet = (
            f"A quiet {'seven days' if daily else 'week'} across your "
            f"{company_count} watched {label} — "
            f"no major news or financings. Markets don't always move; "
            f"this is a good time to scan for new ideas."
        )
        index_line = _index_headline(indexes, stats, blocks, session if daily else None)
        return f"{quiet} {index_line}" if index_line else quiet
    else:
        parts.append(f"A steady {'seven days' if daily else 'week'} across your watchlist.")

    # Follow with news / financing volume.
    bits = []
    if financing_count:
        bits.append(
            f"{financing_count} new financing"
            f"{'s' if financing_count > 1 else ''}"
        )
    if news_count:
        bits.append(
            f"{news_count} news release{'s' if news_count > 1 else ''}"
        )
    if bits:
        parts.append(f"{' and '.join(bits)} across your {label}.")

    if material:
        parts.append(f"Notably — {material[0]}: “{material[1]}”.")

    index_line = _index_headline(indexes, stats, blocks, session if daily else None)
    if index_line:
        parts.append(index_line)

    return ' '.join(parts)


# A standout within this many points of its index is "in line with" it;
# narrower gaps printed as "0.0 points behind".
IN_LINE_POINTS = 0.05


def _index_on_session(row, session):
    """True when an index strip row's level is the session's own. It is
    another day's when the index run missed the session, or when the newest
    level is not a published one and the briefing stays on the session
    before (briefing_prices.index_session). A row with no date is taken as
    the session's."""
    return row.get('date') in (None, session.isoformat())


def _index_headline(indexes, stats, blocks, session=None):
    """One sentence on the JMI Junior Mining Index, and how the watchlist's
    standout did against its own index when both are known. With `session`
    (the dashboard's headline) it gives the session's move and the seven
    days'; without it (the Saturday email's) the week's.

    When the strip's level is another day's than the session, the sentence
    gives the index over the seven days to its own date and no day move:
    until the review of 2026-11-24 it put the index's older move under the
    session's weekday."""
    master = next((ix for ix in indexes or () if ix.get('code') == 'jmi'), None)
    if not master or master.get('week_change_pct') is None:
        return None
    # Rounded before the verb is chosen: 0.04 printed "up 0.0%".
    verb = _up_down(master['week_change_pct'])
    aligned = session is None or _index_on_session(master, session)
    daily = session is not None and aligned and master.get('day_change_pct') is not None
    if daily:
        sentence = (
            f"The JMI Junior Mining Index was {_up_down(master['day_change_pct'])} "
            f"on {session.strftime('%A')} and is {verb} over seven days."
        )
    elif not aligned:
        # No standout clause either: its span ends on the session.
        return (
            f"The JMI Junior Mining Index is {verb} over the seven days to "
            f"{_day_label(date.fromisoformat(master['date']))}."
        )
    elif session is not None:
        # The dashboard's sentence with no day move to give (the index's
        # first day): still seven days, not "the week".
        sentence = f"The JMI Junior Mining Index is {verb} over seven days."
    else:
        sentence = f"The JMI Junior Mining Index is {verb} on the week."
    standout = stats.get('top_gainer') or stats.get('top_loser')
    if standout:
        block = next((b for b in blocks if b['company_id'] == standout['company_id']), None)
        vs = (block or {}).get('index')
        if vs and vs['code'] != 'jmi':
            gap = vs['company_pct'] - vs['index_pct']
            if abs(gap) < IN_LINE_POINTS:
                how = 'in line with'
            else:
                how = f"{abs(gap):.1f} points {'ahead of' if gap > 0 else 'behind'}"
            if session is not None:
                sentence += (
                    f" Over those seven days {standout['ticker']} is {how} "
                    f"{vs['short_name']} ({vs['index_pct']:+.1f}%)."
                )
            else:
                sentence += (
                    f" {standout['ticker']} finished {how} "
                    f"{vs['short_name']} ({vs['index_pct']:+.1f}%)."
                )
    return sentence


def _generate_ai_briefing(blocks, stats, company_count, indexes=(), session=None, weekly=False):
    """
    Write a short, engaging briefing narrative with Claude (Haiku — fast and
    cheap). Returns None on any failure so the caller falls back to the
    deterministic template. Only runs on a briefing cache miss.

    Every price fact names the period it was measured over. Until
    2026-11-24 the model was given "Top decliner (1 week)" and nothing for
    the last session, and wrote "fell sharply this week" on a Tuesday about
    a fall of the Wednesday to Friday before, the day after the stock rose.
    """
    from django.conf import settings
    import anthropic

    daily = bool(session) and not weekly
    facts = [f"Watchlist: {company_count} junior-mining companies."]
    if daily:
        seven = f"the {BRIEFING_WINDOW_DAYS} days to that close"
        facts.append(f"Last completed trading session: {_day_label(session)}.")
        for key, what in (('top_day_gainer', 'gainer'), ('top_day_loser', 'decliner')):
            m = stats.get(key)
            if m:
                week = m.get('week_change_pct')
                over = f" (and {week:+.1f}% over {seven})" if week is not None else ''
                facts.append(f"Top {what} in that session: {m['ticker']} {m['change_pct']:+.1f}%{over}.")
        idle = stats.get('no_trade_count') or 0
        facts.append(
            f"In that session: {stats['day_up']} up, {stats['day_down']} down"
            + (f", {idle} with no close on file for it" if idle else '') + "."
        )
        if stats.get('top_gainer'):
            g = stats['top_gainer']
            facts.append(f"Top gainer over {seven}: {g['ticker']} {g['change_pct']:+.1f}%.")
        if stats.get('top_loser'):
            ls = stats['top_loser']
            facts.append(f"Top decliner over {seven}: {ls['ticker']} {ls['change_pct']:+.1f}%.")
        facts.append(f"Over {seven}: {stats['movers_up']} up, {stats['movers_down']} down.")
    else:
        if stats.get('top_gainer'):
            g = stats['top_gainer']
            facts.append(f"Top gainer (1 week): {g['ticker']} {g['change_pct']:+.1f}%.")
        if stats.get('top_loser'):
            ls = stats['top_loser']
            facts.append(f"Top decliner (1 week): {ls['ticker']} {ls['change_pct']:+.1f}%.")
        facts.append(
            f"Price moves: {stats['movers_up']} up, {stats['movers_down']} down."
        )
    facts.append(
        f"{f'In the past {BRIEFING_WINDOW_DAYS} days' if daily else 'This week'}: "
        f"{stats['news_count']} news releases, "
        f"{stats['financing_count']} financings, "
        f"{stats['document_count']} new technical reports."
    )
    if stats.get('insider_buy_count') or stats.get('insider_sell_count'):
        # The dollar figures are withheld below Prospector; the model is
        # told the counts either way and must not invent an amount.
        net = stats.get('insider_net_value')
        net_clause = f", net C${net:,.0f}" if net is not None else ''
        facts.append(
            f"Insider trades (SEDI, open market): {stats['insider_buy_count']} buys, "
            f"{stats['insider_sell_count']} sells{net_clause}."
        )
        buyer = stats.get('top_insider_buyer')
        if buyer:
            amount = f" (C${buyer['value']:,.0f} net)" if buyer.get('value') else ''
            facts.append(f"Biggest net insider buying: {buyer['ticker']}{amount}.")
    cluster = stats.get('top_cluster')
    if cluster:
        amount = f", C${cluster['value']:,.0f} in total" if cluster.get('value') else ''
        facts.append(f"Cluster buy: {cluster['insiders']} insiders at {cluster['ticker']} bought within "
                     f"ten days of each other{amount}.")
    headlines = []
    for c in blocks:
        for n in c['news']:
            tag = ' [material]' if n['is_material'] else ''
            # Dated on the dashboard: given no date, the model placed a
            # release "early in the week" by itself.
            when = f" ({_day_label(date.fromisoformat(n['date']))})" if daily else ''
            headlines.append(f"- {c['ticker']}{when}: {n['title']}{tag}")
            if len(headlines) >= 6:
                break
        if len(headlines) >= 6:
            break
    if headlines:
        facts.append("Recent headlines:")
        facts.extend(headlines)

    # The JMI indexes: the market the watchlist sits in, and each mover
    # against its own index. The model is told what the indexes are so it
    # does not guess at a provider.
    if indexes:
        facts.append(
            "JMI indexes (the platform's own price indexes of TSX, TSX-V and CSE "
            "junior miners, in Canadian dollars; each was set to the base given; "
            + ("the session and the 7 days are the same ones as above, unless "
               "a line names its own day):" if daily
               else "changes are over the same week):")
        )
        for ix in indexes:
            chg = ix.get('week_change_pct')
            if daily and not _index_on_session(ix, session):
                # The level is another day's than the session: both figures
                # are given under the index's own date, never the session's.
                own = _day_label(date.fromisoformat(ix['date']))
                day = ix.get('day_change_pct')
                day_text = f"{day:+.1f}% on that day, " if day is not None else ''
                chg_text = (f"latest level is {own}'s, not the session's: {day_text}"
                            + (f"{chg:+.1f}% over the {BRIEFING_WINDOW_DAYS} days to it"
                               if chg is not None else "no 7-day change yet"))
            elif daily:
                day = ix.get('day_change_pct')
                day_text = f"{day:+.1f}% in the last session, " if day is not None else ''
                chg_text = (f"{day_text}{chg:+.1f}% over the {BRIEFING_WINDOW_DAYS} days"
                            if chg is not None else f"{day_text}no 7-day change yet")
            else:
                chg_text = f"{chg:+.1f}% on the week" if chg is not None else 'no week change yet'
            new_tag = ' [new this month]' if ix.get('is_new') else ''
            facts.append(f"- {ix['name']}: {ix['level']:,.1f}, {chg_text} "
                         f"(base {ix['base_label']}){new_tag}.")
        span = f" over the same {BRIEFING_WINDOW_DAYS} days" if daily else ''
        for key in ('top_gainer', 'top_loser'):
            mover = stats.get(key)
            block = next((b for b in blocks if mover and b['company_id'] == mover['company_id']), None)
            vs = (block or {}).get('index')
            if vs:
                facts.append(
                    f"- {block['ticker']} is a member of {vs['name']}: "
                    f"{vs['company_pct']:+.1f}% against the index's {vs['index_pct']:+.1f}%{span}."
                )

    if daily:
        lead = (
            "Open with what happened in the last completed trading session, "
            "naming its weekday, then set it against the seven-day figures. "
            "Every number keeps the period it is given with: a seven-day figure "
            "is \"over the past seven days\", never \"this week\", \"today\" or "
            "the session's, and a session figure is never the week's. "
        )
    else:
        # The Saturday email's wording, unchanged: its seven days are the week.
        lead = "Lead with the most interesting development. "
    prompt = (
        "You are writing the opening of a junior-mining investor's personal "
        "daily briefing. Using ONLY the facts below, write 2-3 short, engaging "
        "sentences in second person (\"your watchlist\"). "
        f"{lead}Be specific with tickers and numbers. "
        "If JMI index facts are given, one clause may set the watchlist "
        "against the JMI Junior Mining Index or a member's own sub-index; "
        "do not call an index anything but its name. "
        "Professional but warm. Output only the sentences — no preamble, "
        "bullet points, or headers.\n\n"
        f"FACTS:\n{chr(10).join(facts)}"
    )

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    response = client.messages.create(
        model='claude-haiku-4-5',
        max_tokens=240,
        messages=[{'role': 'user', 'content': prompt}],
    )
    if getattr(response, 'stop_reason', None) == 'max_tokens':
        # A headline cut mid-sentence is worse than the template. The prompt
        # asks for 2-3 short sentences; since 2026-11-24 it carries more
        # facts and trial answers ran to about 100 words.
        logger.info('[BRIEFING] headline stopped at max_tokens; using the template')
        return None
    text = ''.join(
        b.text for b in response.content if hasattr(b, 'text')
    ).strip()
    return text or None


# --------------------------------------------------------------------------
# Watchlist endpoints
# --------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def watchlist_detail(request):
    """
    GET /api/watchlist/
    Return the current user's default watchlist of companies.
    """
    watchlist = _get_default_watchlist(request.user)
    companies = watchlist.companies.filter(is_deleted=False).order_by('name')
    return Response({
        'watchlist_name': watchlist.name,
        'company_count': companies.count(),
        'companies': [_company_brief(c) for c in companies],
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def watchlist_toggle(request):
    """
    POST /api/watchlist/toggle/  {"company_id": 123, "watched": true}
    With "watched", set the company's membership to that value (idempotent).
    Without it, add the company if absent and remove it if present.

    The explicit form is what the site sends since 2026-11-03: a toggle
    sent before the client knew the current state (a click before the
    watchlist loaded, a sign-up replay) removed a company the reader
    already watched.
    """
    company_id = int_param(request.data, 'company_id')
    company = Company.objects.filter(
        id=company_id, is_deleted=False,
    ).first() if company_id else None
    if company is None:
        return Response(
            {'error': 'Company not found.'},
            status=http_status.HTTP_404_NOT_FOUND,
        )

    watchlist = _get_default_watchlist(request.user)
    present = watchlist.companies.filter(id=company.id).exists()
    wanted = request.data.get('watched')
    if isinstance(wanted, str):
        wanted = wanted.strip().lower() in ('1', 'true', 'yes', 'on')
    watched = (not present) if wanted is None else bool(wanted)
    if watched and not present:
        watchlist.companies.add(company)
    elif not watched and present:
        watchlist.companies.remove(company)

    # The briefing depends on watchlist membership — invalidate its cache,
    # and the header badge's count with it.
    cache.delete(_briefing_cache_key(request.user.id))
    cache.delete(_since_cache_key(request.user))

    return Response({'company_id': company.id, 'watched': watched})


# --------------------------------------------------------------------------
# Daily briefing
# --------------------------------------------------------------------------

def build_briefing(user, weekly=False, companies=None, watchlist_name=None, use_ai=True):
    """
    Build the watchlist-activity briefing for a user — price moves, news,
    financings and new documents over the window, with a generated headline.

    Pure computation: no request, no caching, no last-visit handling — so it
    is shared by the dashboard view and the weekly briefing email task.

    Prices are read at one day for the whole briefing, `session_date`, the
    last completed session (core/briefing_prices.py): each company's move in
    that session and its move over the window ending there. `weekly` is the
    Saturday email's: its headline leads with the week, where the
    dashboard's leads with the session.

    `companies` (with `watchlist_name`) replaces the user's watchlist: the
    public sample on /daily-briefing (sample_briefing, 2026-12-02) passes a
    fixed list with `user` None, so the insider money is redacted as for any
    visitor, and `use_ai=False` keeps that page off the Haiku bill.
    """
    if companies is None:
        watchlist = _get_default_watchlist(user)
        companies = list(watchlist.companies.filter(is_deleted=False))
        watchlist_name = watchlist.name
    # Toronto's date: the droplet is UTC and a day ahead from 8 PM ET.
    today = today_et()

    # The JMI indexes over the same window as the watchlist's price moves.
    # Public data, so an empty watchlist still gets the strip: it is the
    # market the reader is about to pick names from.
    try:
        index_defs = ensure_definitions()
        indexes = index_strip(BRIEFING_WINDOW_DAYS, defs=index_defs)
    except Exception as e:
        logger.warning("Briefing index strip failed (%s) — briefing goes out without it.", e)
        index_defs, indexes = [], []
    strip_by_code = {ix['code']: ix for ix in indexes}

    if not companies:
        return {
            'has_watchlist': False,
            'date': today.isoformat(),
            'watchlist_name': watchlist_name,
            'company_count': 0,
            'window_days': BRIEFING_WINDOW_DAYS,
            'session_date': None,
            'headline': None,
            'stats': {},
            'companies': [],
            'indexes': indexes,
        }

    cutoff = today - timedelta(days=BRIEFING_WINDOW_DAYS)
    blocks = []

    # Every watched company's closes in one query, and the session they are
    # all read at.
    closes = closes_by_company([c.id for c in companies], today, BRIEFING_WINDOW_DAYS)
    # The day the master's level was last published, not the strip's date:
    # the strip also shows a level carried on a day too few closes arrived.
    try:
        index_day = index_session()
    except Exception as e:
        logger.warning("Briefing: no index session (%s); the newest close is the session.", e)
        index_day = None
    session = session_date(closes, today, index_day)
    add_carried_bases(closes, session, BRIEFING_WINDOW_DAYS)

    # Insider filings for the whole watchlist in one query: open-market
    # trades and placement take-up inside the window (SEDI via TMX Money).
    from ..insider_signals import (
        cluster_for_companies, cluster_json, counts_in_window, filing_json, filings_in_window,
    )
    window_start = timezone.localdate() - timedelta(days=BRIEFING_WINDOW_DAYS)
    insider_by_company = filings_in_window(
        [c.id for c in companies], window_start, timezone.localdate(), per_company=6,
    )
    # The rows above are capped per company for display. Counting them would
    # report six trades for a company that filed twenty, so the counts come
    # from an uncapped aggregate over the same selection.
    insider_counts = counts_in_window(
        [c.id for c in companies], window_start, timezone.localdate(),
    )
    # Cluster buys (two or more insiders within ten days) whose last buy is
    # inside the briefing window; the scan itself looks back window+10 days
    # so a cluster straddling the window edge is still caught.
    clusters_by_company = cluster_for_companies([c.id for c in companies], since_days=BRIEFING_WINDOW_DAYS)
    # Names and dollars are Prospector data on the profile; the briefing
    # keeps the same line.
    from ..entitlements import meets_tier
    entitled = meets_tier(user)
    # The insider conviction score per company, one query. The score and its
    # label are the profile's free teaser (company_insider_activity strips
    # only the breakdown below Prospector), so no tier check here.
    from ..insider_conviction import WINDOW_DAYS as CONVICTION_WINDOW_DAYS, label_for
    conviction_by_company = dict(
        InsiderCoverageState.objects.filter(
            company_id__in=[c.id for c in companies], conviction_score__isnull=False,
        ).values_list('company_id', 'conviction_score')
    )

    for company in companies:
        # --- price: the session's move, and the move over the window ---
        window = read_window(closes.get(company.id, []), session, BRIEFING_WINDOW_DAYS)
        price = price_block(window)

        # --- news / financings / documents in the window ---
        # A row judged not a release stays off the briefing, as off the
        # public lists (NewsRelease.shown_q).
        news = NewsRelease.objects.filter(
            NewsRelease.shown_q(), company=company, release_date__gte=cutoff,
        ).order_by('-release_date')[:4]
        financings = Financing.objects.filter(
            company=company, is_deleted=False, announced_date__gte=cutoff,
        ).order_by('-announced_date')[:3]
        documents = Document.objects.filter(
            company=company, created_at__date__gte=cutoff,
        ).order_by('-created_at')[:3]

        news_items = [{
            'title': n.title,
            # The Haiku summary where one has been written; '' otherwise.
            'summary': (n.summary or '').strip(),
            'date': n.release_date.isoformat(),
            'type': n.get_release_type_display(),
            'release_type': n.release_type,
            'url': n.url,
            'is_material': n.is_material,
        } for n in news]
        financing_items = [{
            'type': f.get_financing_type_display(),
            'amount_usd': float(f.amount_raised_usd or 0),
            'status': f.get_status_display(),
            'date': f.announced_date.isoformat(),
        } for f in financings]
        document_items = [{
            'title': d.title,
            'type': d.get_document_type_display(),
            # The stored kind, which the opening line counts by
            # (core/briefing_opener.py: reports and financial filings only).
            'document_type': d.document_type,
            'date': d.document_date.isoformat() if d.document_date else None,
        } for d in documents]

        # --- insider trades in the window ---
        insider_rows = insider_by_company.get(company.id, [])
        insider_buys = [r for r in insider_rows if r['is_buy'] and r['category'] == 'open_market']
        insider_sells = [r for r in insider_rows if not r['is_buy'] and r['category'] == 'open_market']
        insider_placements = [r for r in insider_rows
                              if r['category'] == 'private' and not r.get('private_trade')]
        cad = lambda rows: float(sum((r['value'] or 0) for r in rows if r['currency'] == 'CAD'))  # noqa: E731
        cluster = cluster_json(clusters_by_company.get(company.id))
        if cluster:
            # A cluster of foreign-currency buys has no CAD figure to show.
            if not cluster['value']:
                cluster['value'] = None
            if not entitled:
                cluster['value'] = None
                cluster['names'] = None
        totals = insider_counts.get(company.id) or {}
        insider = {
            'items': [filing_json(r) for r in insider_rows[:4]],
            'cluster': cluster,
            # Uncapped: the displayed rows are the newest few, not all of them.
            'buy_count': totals.get('buys', len(insider_buys)),
            'sell_count': totals.get('sells', len(insider_sells)),
            'placement_count': totals.get('placements', len(insider_placements)),
            # Uncapped like the counts. Summing the fetched rows instead
            # could call a company a net buyer on a partial total that
            # contradicts the counts printed beside it.
            'buy_value': totals.get('buy_value', cad(insider_buys)),
            'sell_value': totals.get('sell_value', cad(insider_sells)),
            'net_value': (
                totals['buy_value'] - totals['sell_value'] if 'buy_value' in totals
                else cad(insider_buys) - cad(insider_sells)
            ),
        }

        # On the dashboard the larger of the two moves: a name that jumped
        # in the session after a flat week is activity on a daily briefing.
        # Not in the Saturday email, which prints the week's figure alone:
        # a company listed for Friday's move would show a flat week and
        # nothing under it (review of 2026-11-24).
        move = abs((price or {}).get('change_pct') or 0.0)
        if not weekly:
            move = max(move, abs((price or {}).get('day_change_pct') or 0.0))
        has_activity = bool(
            news_items or financing_items or document_items or insider_rows or cluster
            or move >= NOTABLE_MOVE_PCT
        )

        # Activity score drives card ordering — most interesting first. An
        # insider buying with their own cash outranks a routine release.
        score = (
            len(news_items) * 3
            + len(financing_items) * 5
            + len(document_items) * 2
            + sum(4 for n in news_items if n['is_material'])
            + len(insider_buys) * 4
            + len(insider_placements) * 3
            + len(insider_sells) * 2
            + (8 if cluster else 0)
            + min(move, 30)
        )

        # --- the company's window against its own JMI index, over the same
        # span the card's change is read from: the index on the window's
        # first day and on the session, as the strip reads it ---
        # Not for a company with no close inside the window (its base is its
        # latest close, carried): "0.0% against the index's -10.6%" ranks a
        # halted name against its peers on a price that did not form.
        vs_index = None
        if (indexes and price and price['change_pct'] is not None
                and window.base is not window.latest):
            try:
                vs_index = company_vs_index(
                    company, window.base, window.latest, defs=index_defs, strip=strip_by_code,
                    start_date=window.start, end_date=session,
                )
            except Exception as e:
                logger.warning("Index benchmark failed for company %s (%s).", company.id, e)
            # The index has no level for the session (its run missed the
            # day): its span would end on an earlier day than the
            # company's, so there is no comparison to print.
            if vs_index and vs_index['to'] != session.isoformat():
                vs_index = None

        score_90d = conviction_by_company.get(company.id)
        conviction = None if score_90d is None else {
            'score': score_90d,
            'label': label_for(score_90d),
            'window_days': CONVICTION_WINDOW_DAYS,
        }

        block = _company_brief(company)
        block.update({
            'company_id': company.id,
            'price': price,
            'news': news_items,
            'financings': financing_items,
            'documents': document_items,
            'insider': insider,
            'conviction': conviction,
            'index': vs_index,
            'activity_score': round(score, 1),
            'has_activity': has_activity,
        })
        blocks.append(block)

    blocks.sort(key=lambda b: b['activity_score'], reverse=True)

    # --- aggregate stats ---
    moves = [
        b['price']['change_pct'] for b in blocks
        if b['price'] and b['price']['change_pct'] is not None
    ]
    priced = [
        b for b in blocks
        if b['price'] and b['price']['change_pct'] is not None
    ]
    top_gainer = max(
        priced, key=lambda b: b['price']['change_pct'], default=None,
    )
    top_loser = min(
        priced, key=lambda b: b['price']['change_pct'], default=None,
    )

    def _mover(b):
        return {
            'company_id': b['company_id'],
            'ticker': b['ticker'],
            'name': b['name'],
            'slug': b.get('slug'),
            'change_pct': b['price']['change_pct'],
        }

    # The session's moves: only companies that traded in it.
    day_priced = [
        b for b in blocks
        if b['price'] and b['price']['day_change_pct'] is not None
    ]
    day_moves = [b['price']['day_change_pct'] for b in day_priced]
    top_day_gainer = max(
        day_priced, key=lambda b: b['price']['day_change_pct'], default=None,
    )
    top_day_loser = min(
        day_priced, key=lambda b: b['price']['day_change_pct'], default=None,
    )

    def _day_mover(b):
        # `change_pct` is the session's here, as the list it sits in says;
        # the window's goes along so a headline can set one against the other.
        return {
            'company_id': b['company_id'],
            'ticker': b['ticker'],
            'name': b['name'],
            'slug': b.get('slug'),
            'change_pct': b['price']['day_change_pct'],
            'week_change_pct': b['price']['change_pct'],
        }

    stats = {
        'day_up': sum(1 for m in day_moves if m > 0),
        'day_down': sum(1 for m in day_moves if m < 0),
        'no_trade_count': sum(
            1 for b in blocks if b['price'] and not b['price']['traded_in_session']
        ),
        'top_day_gainer': (
            _day_mover(top_day_gainer)
            if top_day_gainer and top_day_gainer['price']['day_change_pct'] > 0 else None
        ),
        'top_day_loser': (
            _day_mover(top_day_loser)
            if top_day_loser and top_day_loser['price']['day_change_pct'] < 0 else None
        ),
        'movers_up': sum(1 for m in moves if m > 0),
        'movers_down': sum(1 for m in moves if m < 0),
        'news_count': sum(len(b['news']) for b in blocks),
        'financing_count': sum(len(b['financings']) for b in blocks),
        'document_count': sum(len(b['documents']) for b in blocks),
        'insider_buy_count': sum(b['insider']['buy_count'] for b in blocks),
        'insider_sell_count': sum(b['insider']['sell_count'] for b in blocks),
        'insider_net_value': round(sum(b['insider']['net_value'] for b in blocks), 2),
        'insider_cluster_count': sum(1 for b in blocks if b['insider'].get('cluster')),
        'top_cluster': next(
            ({'ticker': b['ticker'], 'name': b['name'],
              **{k: v for k, v in b['insider']['cluster'].items() if k != 'names'}}
             for b in sorted(blocks, key=lambda x: (x['insider'].get('cluster') or {}).get('value') or 0,
                             reverse=True)
             if b['insider'].get('cluster')),
            None,
        ),
        # The biggest NET buyer: a company whose insiders also dumped stock
        # is not the one to lead the headline with.
        'top_insider_buyer': next(
            ({'ticker': b['ticker'], 'name': b['name'], 'value': b['insider']['net_value'],
              'buy_count': b['insider']['buy_count']}
             for b in sorted(blocks, key=lambda x: x['insider']['net_value'], reverse=True)
             if b['insider']['buy_count'] > 0 and b['insider']['net_value'] > 0),
            None,
        ),
        'active_company_count': sum(1 for b in blocks if b['has_activity']),
        'top_gainer': (
            _mover(top_gainer)
            if top_gainer and top_gainer['price']['change_pct'] > 0 else None
        ),
        'top_loser': (
            _mover(top_loser)
            if top_loser and top_loser['price']['change_pct'] < 0 else None
        ),
    }

    # Before the headline is written, so a withheld figure cannot reach the
    # reader through the narrative either.
    if not entitled:
        _redact_insider_money(blocks, stats)

    # Prefer an AI-written narrative; fall back to the deterministic template.
    headline = None
    if use_ai:
        try:
            headline = _generate_ai_briefing(
                blocks, stats, len(companies), indexes, session=session, weekly=weekly,
            )
        except Exception as e:
            logger.warning("AI briefing generation failed (%s) — using template.", e)
            headline = None
    if not headline:
        headline = _build_headline(
            blocks, stats, len(companies), indexes, session=session, weekly=weekly,
        )

    return {
        'has_watchlist': True,
        'date': today.isoformat(),
        'window_days': BRIEFING_WINDOW_DAYS,
        # The session every price on the briefing is read at.
        'session_date': session.isoformat() if session else None,
        'closes_pending': closes_pending(session, today),
        'watchlist_name': watchlist_name,
        'company_count': len(companies),
        'headline': headline,
        'stats': stats,
        'companies': blocks,
        'indexes': indexes,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
@tier_gated(stub=('companies',))
def daily_briefing(request):
    """
    GET /api/dashboard/daily-briefing/
    Recent-activity digest across the user's watchlist. Cached 30 min/user;
    'last_visit' and 'email_briefing_enabled' are layered on per-request.

    Prospector and above for the detail. Explorers keep the headline and the
    stats — the briefing's whole proposition is "here is what changed", so
    showing that something changed while withholding which company it was is a
    truthful teaser rather than an empty one. Building a watchlist stays free,
    which is what makes the teaser worth seeing.

    tier_gated is applied closest to the view so it wraps the cache-hit return
    path too; it rebuilds the gated list rather than mutating, so gating a
    cached briefing never writes back into the cached object.
    """
    user = request.user

    # "Since your last visit" — capture the prior marker, then advance it.
    last_visit = user.last_briefing_seen
    last_visit_iso = last_visit.isoformat() if last_visit else None
    User.objects.filter(pk=user.pk).update(last_briefing_seen=timezone.now())

    cache_key = _briefing_cache_key(user.id)
    data = cache.get(cache_key)
    if data is None:
        data = build_briefing(user)
        cache.set(cache_key, data,
                  CLOSES_PENDING_CACHE_SECONDS if data.get('closes_pending') else BRIEFING_CACHE_SECONDS)

    from ..briefing_opener import opener
    from ..trading_calendar import today_et

    return Response({
        **data,
        'last_visit': last_visit_iso,
        # One dry line over the headline, from the briefing's own counts
        # (core/briefing_opener.py); outside the cache so it turns with the
        # Toronto day, not with the cache.
        'opener': opener(data, user.id, today_et()),
        'email_briefing_enabled': user.email_briefing_enabled,
        'email_weekly_industry_report_enabled': (
            user.email_weekly_industry_report_enabled
        ),
        # Outside the cached part: the email switches and the first Watch
        # change it, and a "Start here" step that stays unticked for half
        # an hour after it was done reads as broken.
        'onboarding': _onboarding(user),
        # Outside it too: an announcement stops once the member has used the
        # feature, and should not keep showing for half an hour after.
        'announcements': _announcements(user),
    })


# --------------------------------------------------------------------------
# The public sample on /daily-briefing (2026-12-02)
# --------------------------------------------------------------------------

SAMPLE_INDEX = 'jmi-gold'
SAMPLE_SIZE = 5
SAMPLE_CACHE_SECONDS = 3600
SAMPLE_LIST_NAME = 'The five largest JMI Gold members'


def _sample_companies():
    """The largest open members of JMI Gold by market cap; with no index
    membership on file, the largest active companies."""
    from django.db.models import F

    from ..models import Company
    from ..models.indexes import IndexConstituent

    rows = (IndexConstituent.objects
            .filter(index__code=SAMPLE_INDEX, effective_to__isnull=True,
                    company__is_deleted=False, company__is_active=True)
            .select_related('company')
            .order_by(F('company__market_cap_usd').desc(nulls_last=True)))
    seen, companies = set(), []
    for r in rows:
        if r.company_id not in seen:
            seen.add(r.company_id)
            companies.append(r.company)
        if len(companies) == SAMPLE_SIZE:
            return companies
    if companies:
        return companies
    return list(Company.objects.filter(is_active=True, is_deleted=False,
                                       market_cap_usd__isnull=False)
                .order_by('-market_cap_usd')[:SAMPLE_SIZE])


def _sample_wording(headline):
    """The template headline speaks to the reader's own watchlist; the
    sample is a fixed list."""
    import re
    if not headline:
        return headline
    text = re.sub(r'\byour (\d+) watched\b', r'these \1', headline)
    text = text.replace('your watchlist', 'this list').replace('across your ', 'across these ')
    return text


def saturday_sample_briefing():
    """The Saturday email's week for a reader who watches no company
    (2026-12-08, the owner's decision; sent only while
    SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST is on): the sample list's week, built
    as the Saturday email builds a reader's (weekly), with no user (insider
    money redacted) and the template headline. None when no company is on
    the list."""
    data = build_briefing(None, weekly=True, companies=_sample_companies(),
                          watchlist_name=SAMPLE_LIST_NAME, use_ai=False)
    if not data.get('companies'):
        return None
    data['headline'] = _sample_wording(data.get('headline'))
    data['sample'] = True
    return data


@api_view(['GET'])
@permission_classes([AllowAny])
def sample_briefing(request):
    """
    GET /api/dashboard/sample-briefing/   public
    The daily briefing as a member would see it, built over a fixed list
    (the five largest JMI Gold members) for /daily-briefing, which until
    2026-12-02 described the briefing in prose and showed none. Built with
    no user (insider money redacted, as for any visitor) and the template
    headline (no Haiku call), cached an hour per Toronto day.
    """
    key = f'sample_briefing:v1:{today_et().isoformat()}'
    data = cache.get(key)
    if data is None:
        data = build_briefing(None, companies=_sample_companies(),
                              watchlist_name=SAMPLE_LIST_NAME, use_ai=False)
        data['headline'] = _sample_wording(data.get('headline'))
        data['sample'] = True
        cache.set(key, data, SAMPLE_CACHE_SECONDS)
    return Response(data)


def _onboarding(user):
    """
    What the dashboard's "Start here" block and its staged hints read, all
    from rows that already exist: the watchlist, the email opt-in, any Ask
    Socrates dialogue, the Saturday emails delivered (WeeklyMailLog) and the
    account's age. A handful of indexed counts per request.
    """
    from ..models.users import WeeklyMailLog

    watchlist = _get_default_watchlist(user)
    watched = watchlist.companies.filter(is_deleted=False)
    # The first company added: the through table's id is the order of adds.
    first = (
        Watchlist.companies.through.objects
        .filter(watchlist=watchlist, company__is_deleted=False)
        .select_related('company').order_by('id').first()
    )
    joined = user.date_joined or getattr(user, 'created_at', None)
    return {
        'watch_count': watched.count(),
        'email_briefing_enabled': user.email_briefing_enabled,
        # Start here's email step is done with either email on (2026-12-08).
        'email_alerts_enabled': user.email_alerts_enabled,
        'has_dialogue': SocratesDialogue.objects.filter(user=user).exists(),
        'briefing_emails_received': WeeklyMailLog.objects.filter(
            user=user, kind='briefing',
        ).count(),
        'account_age_days': (timezone.now() - joined).days if joined else 0,
        'user_type': user.user_type,
        'first_company': (
            {'id': first.company.id, 'name': first.company.name} if first else None
        ),
    }


# A new feature is announced in the briefing for ANNOUNCE_DAYS from its
# launch (the window the JMI indexes' "new" note used), and no longer to a
# member who has already used it. The homepage map's "New" badge on the
# same feature runs to the same day (frontend/lib/dataExportsGuide.ts), and
# the Friday Snapshot email reads this same list per recipient
# (EmailService._announcements_html).
ANNOUNCE_DAYS = 30
DATA_EXPORTS_LAUNCH = date(2026, 11, 4)


def _announcements(user):
    from ..models import ExportLog

    out = []
    if (today_et() <= DATA_EXPORTS_LAUNCH + timedelta(days=ANNOUNCE_DAYS)
            and not ExportLog.objects.filter(user=user, status='ok')
            .exclude(export_key__startswith='tool:').exists()):
        out.append({
            'key': 'data_exports',
            'title': 'Data Exports',
            'text': ('Download ten datasets as CSV for Excel or Google Sheets: financings, '
                     'insider trades, prices and more, for your whole watchlist in one file.'),
            'href': '/data-exports',
            'cta': 'Open Data Exports',
        })
    return out


# --------------------------------------------------------------------------
# "Start here" suggestions: the biggest names per metal
# --------------------------------------------------------------------------

SUGGESTION_CACHE_SECONDS = 6 * 3600
SUGGESTION_DEFAULT_LIMIT = 6
SUGGESTION_MAX_LIMIT = 12


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def dashboard_suggestions(request):
    """
    GET /api/dashboard/suggestions/?commodity=gold&limit=6
    The largest active companies (by market cap) whose main commodity is the
    one asked for, for the dashboard's "Start here" block.

    The companies list API filters on any project in the commodity and sorts
    by name, which would offer a copper producer with one gold claim as a
    gold name, alphabetically. Here a company counts for the commodity the
    JMI indexes assign it (index_calc.assign_commodity: the admin override,
    the flagship, the majority of projects); companies that merely hold a
    project in it fill any places left over.
    """
    commodity = (request.query_params.get('commodity') or '').strip().lower()
    valid = {key for key, _ in Project.COMMODITY_TYPES}
    if commodity not in valid:
        return Response(
            {'error': 'Unknown commodity.', 'valid': sorted(valid)},
            status=http_status.HTTP_400_BAD_REQUEST,
        )
    limit = int_param(
        request.query_params, 'limit', SUGGESTION_DEFAULT_LIMIT, 1, SUGGESTION_MAX_LIMIT,
    )

    cache_key = f'dashboard_suggestions_{commodity}_{limit}'
    cached = cache.get(cache_key)
    if cached is not None:
        return Response(cached)

    from django.db.models import F, Q

    candidates = with_commodity(
        live_companies()
        .filter(
            Q(index_commodity=commodity)
            | Q(projects__primary_commodity=commodity, projects__is_active=True)
        )
        .distinct()
        .order_by(F('market_cap_usd').desc(nulls_last=True), 'name')
    )
    primary = [c for c in candidates if c.commodity == commodity]
    picked = primary[:limit]
    if len(picked) < limit:
        chosen = {c.id for c in picked}
        picked += [c for c in candidates if c.id not in chosen][:limit - len(picked)]

    data = {
        'commodity': commodity,
        'companies': [
            {
                **_company_brief(c),
                'market_cap_usd': float(c.market_cap_usd) if c.market_cap_usd else None,
            }
            for c in picked
        ],
    }
    cache.set(cache_key, data, SUGGESTION_CACHE_SECONDS)
    return Response(data)


# --------------------------------------------------------------------------
# Header badge: what is new at watched companies since the last briefing
# --------------------------------------------------------------------------

SINCE_LAST_VISIT_CACHE_SECONDS = 300
# Bounds on the activity dates, so each count rides the (company, date)
# indexes instead of reading every row a company ever had. A backfill of
# last year's releases for a newly onboarded company is not "new since your
# last visit" either.
SINCE_NEWS_RELEASE_DAYS = 14
SINCE_INSIDER_TRANSACTION_DAYS = 60
# The same for financings: the backfill and the flag auto-fill record
# rounds announced months ago.
SINCE_FINANCING_DAYS = 14


def _since_cache_key(user):
    # Keyed on the marker itself: opening the dashboard moves it, and the
    # badge must drop to zero then rather than five minutes later.
    seen = user.last_briefing_seen
    return f'since_last_visit_{user.id}_{int(seen.timestamp()) if seen else 0}'


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def since_last_visit(request):
    """
    GET /api/dashboard/since-last-visit/
    {"count": int, "since": iso|null}: releases, financings and insider
    filings recorded for the user's watched companies after the user last
    opened the dashboard briefing. 0 when they never have. Read-only: it
    never moves last_briefing_seen (only daily_briefing does). Cached per
    user for five minutes.
    """
    user = request.user
    since = user.last_briefing_seen
    if since is None:
        return Response({'count': 0, 'since': None})

    key = _since_cache_key(user)
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    # The briefing's own watchlist, found without creating one: this is a
    # read on every page load and must not write.
    watchlist = find_default_watchlist(user)
    ids = list(
        watchlist.companies.filter(is_deleted=False).values_list('id', flat=True)
    ) if watchlist else []
    count = 0
    if ids:
        since_day = timezone.localtime(since).date()
        count += NewsRelease.objects.filter(
            NewsRelease.shown_q(),
            company_id__in=ids,
            release_date__gte=since_day - timedelta(days=SINCE_NEWS_RELEASE_DAYS),
            created_at__gt=since,
        ).count()
        count += Financing.objects.filter(
            company_id__in=ids, is_deleted=False, created_at__gt=since,
            announced_date__gte=since_day - timedelta(days=SINCE_FINANCING_DAYS),
        ).count()
        count += InsiderFiling.objects.filter(
            company_id__in=ids,
            transaction_date__gte=since_day - timedelta(days=SINCE_INSIDER_TRANSACTION_DAYS),
            first_seen_at__gt=since,
        ).count()

    data = {'count': count, 'since': since.isoformat()}
    cache.set(key, data, SINCE_LAST_VISIT_CACHE_SECONDS)
    return Response(data)


# --------------------------------------------------------------------------
# Weekly briefing email — opt-in toggle + unsubscribe
# --------------------------------------------------------------------------

_UNSUBSCRIBE_SALT = 'briefing-email-unsubscribe'


def briefing_email_token(user):
    """Signed, tamper-proof token identifying a user for one-click unsubscribe."""
    return signing.dumps({'uid': user.id}, salt=_UNSUBSCRIBE_SALT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def briefing_email_toggle(request):
    """
    POST /api/dashboard/briefing-email/  {"enabled": true|false}
    Set the user's opt-in for the weekly briefing email.
    """
    enabled = bool(request.data.get('enabled'))
    User.objects.filter(pk=request.user.pk).update(email_briefing_enabled=enabled)
    return Response({'email_briefing_enabled': enabled})


@require_GET
def briefing_email_unsubscribe(request):
    """
    GET /api/briefing-email/unsubscribe/?token=...
    One-click unsubscribe from a briefing email — no login required.
    """
    return _unsubscribe_response(
        request, _UNSUBSCRIBE_SALT, 'email_briefing_enabled',
        "You've been unsubscribed from the weekly GoldVenture briefing "
        "email. You can re-enable it any time from your dashboard.",
    )


def _unsubscribe_response(request, salt: str, field, done_message: str) -> HttpResponse:
    """Shared by the one-click unsubscribe routes: verify the signed token
    for `salt`, clear `field` on that user (one flag's name, or several for
    the unsubscribe-from-everything route), and render the confirmation
    page. Each route has its own salt so a token for one flag cannot be
    replayed against another."""
    token = request.GET.get('token', '')
    fields = (field,) if isinstance(field, str) else tuple(field)
    try:
        payload = signing.loads(token, salt=salt, max_age=60 * 60 * 24 * 365)
        User.objects.filter(pk=payload['uid']).update(**{f: False for f in fields})
        message = done_message
    except Exception:
        message = "This unsubscribe link is invalid or has expired."

    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Unsubscribe</title></head>
<body style="font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;
text-align:center;padding:80px 24px;">
  <h2 style="color:#d4af37;margin-bottom:16px;">GoldVenture</h2>
  <p style="font-size:16px;max-width:480px;margin:0 auto 24px;">{message}</p>
  <a href="https://juniorminingintelligence.com/dashboard"
     style="color:#d4af37;text-decoration:none;">→ Back to your dashboard</a>
</body></html>"""
    return HttpResponse(html)


# --------------------------------------------------------------------------
# Weekly industry report email — opt-out toggle + unsubscribe
#
# Default-on since migration 0081 (2026-09-22).
# --------------------------------------------------------------------------

_WEEKLY_REPORT_UNSUBSCRIBE_SALT = 'weekly-report-email-unsubscribe'


def weekly_report_email_token(user):
    """Signed token identifying a user for one-click weekly-report unsubscribe."""
    return signing.dumps({'uid': user.id}, salt=_WEEKLY_REPORT_UNSUBSCRIBE_SALT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def weekly_report_email_toggle(request):
    """
    POST /api/dashboard/weekly-report-email/  {"enabled": true|false}
    Set whether the user receives the Friday weekly industry report email.
    """
    enabled = bool(request.data.get('enabled'))
    User.objects.filter(pk=request.user.pk).update(
        email_weekly_industry_report_enabled=enabled,
    )
    return Response({'email_weekly_industry_report_enabled': enabled})


@require_GET
def weekly_report_email_unsubscribe(request):
    """
    GET /api/weekly-report-email/unsubscribe/?token=...
    One-click unsubscribe from the weekly industry report — no login required.
    """
    return _unsubscribe_response(
        request, _WEEKLY_REPORT_UNSUBSCRIBE_SALT, 'email_weekly_industry_report_enabled',
        "You've been unsubscribed from the Weekly Snapshot email. You can "
        "turn it back on any time from your dashboard.",
    )


# --------------------------------------------------------------------------
# Daily watchlist alerts digest — one-click unsubscribe
#
# Opt-in (User.email_alerts_enabled, default off); switched on and tuned
# at /account/notifications (views/account_notifications.py). Sent by
# core/tasks_alerts.py.
# --------------------------------------------------------------------------

_ALERTS_UNSUBSCRIBE_SALT = 'alerts-email-unsubscribe'


def alerts_email_token(user):
    """Signed token identifying a user for one-click alerts unsubscribe."""
    return signing.dumps({'uid': user.id}, salt=_ALERTS_UNSUBSCRIBE_SALT)


@require_GET
def alerts_email_unsubscribe(request):
    """
    GET /api/alerts-email/unsubscribe/?token=...
    One-click unsubscribe from the daily alerts digest — no login required.
    """
    return _unsubscribe_response(
        request, _ALERTS_UNSUBSCRIBE_SALT, 'email_alerts_enabled',
        "You've been unsubscribed from the daily watchlist alerts email. "
        "You can turn it back on any time in your notification settings.",
    )


# --------------------------------------------------------------------------
# Every email at once — one-click unsubscribe
#
# For a message that belongs to none of the three switches: the one-time
# first-question note (core/socrates_emails.py). Its unsubscribe link has to
# stop what follows, and what follows by default is the Friday Snapshot, so
# it clears all three. The note itself is only sent to an account whose
# Friday email is still on.
# --------------------------------------------------------------------------

_ALL_EMAIL_UNSUBSCRIBE_SALT = 'all-email-unsubscribe'
ALL_EMAIL_FLAGS = (
    'email_weekly_industry_report_enabled',
    'email_briefing_enabled',
    'email_alerts_enabled',
)


def all_email_token(user):
    """Signed token identifying a user for the unsubscribe-from-everything link."""
    return signing.dumps({'uid': user.id}, salt=_ALL_EMAIL_UNSUBSCRIBE_SALT)


@require_GET
def all_email_unsubscribe(request):
    """
    GET /api/email/unsubscribe/?token=...
    One-click unsubscribe from every email the platform sends on its own:
    the Friday Weekly Snapshot, the Saturday briefing and the daily alerts.
    No login required. Account mail a member asks for (a password reset)
    is not a subscription and still goes.

    Not so the one note a reader may have asked for at the Socrates cap and
    not yet been sent (core/socrates_cap.py): it waits on none of the three
    switches, so it is taken back here. "Stop all email" said after asking
    for it is the later word.
    """
    try:
        payload = signing.loads(request.GET.get('token', ''), salt=_ALL_EMAIL_UNSUBSCRIBE_SALT,
                                max_age=60 * 60 * 24 * 365)
        from core.models import SocratesReminder
        SocratesReminder.objects.filter(
            user_id=payload['uid'], sent_at__isnull=True, outcome='').delete()
    except Exception:  # noqa: BLE001 - a bad token is reported by the page below
        pass
    return _unsubscribe_response(
        request, _ALL_EMAIL_UNSUBSCRIBE_SALT, ALL_EMAIL_FLAGS,
        "You've been unsubscribed from Junior Mining Intelligence emails: "
        "the Weekly Snapshot, the Saturday briefing and the daily alerts. "
        "Mail you ask for, such as a password reset, is still sent. You can "
        "turn any of them back on from your dashboard.",
    )
