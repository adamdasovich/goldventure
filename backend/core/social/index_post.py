"""Compose the Monday post on what moved the Junior Mining Index.

The growth plan of 2026-12-04 makes the index the thing others cite. This is
its weekly line on X: the level and its change over the seven days to the
last close, the metal beside it, and the two members that added and the two
that took away the most index points (index_calc.contributions, the "What
moved it" block of /indexes/<code>). Tickers and points only: a window's
figures, never a reason for them, and no member whose price is held for
review. Kept apart from the client, as weekly_post.py is, so the text can be
previewed (manage.py post_index_week_to_x) and tested without the network.
"""
import logging
from datetime import date, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# Through jmi.rocks, tagged, as the weekly report's post (weekly_post.py).
SITE = "https://jmi.rocks"
UTM = "utm_source=x&utm_medium=social&utm_campaign=jmi_week"
MAX_POST_CHARS = 280
X_LINK_CHARS = 23
# XPost.kind of these posts; the row's key is the last close covered.
KIND = "jmi_week"
# A Monday post reads Friday's close. A last close older than this is a feed
# that has stopped, and nothing is posted about it.
STALE_DAYS = 5
# A metal price this many days before the day asked for is no price for it.
METAL_SLACK_DAYS = 3
# Under this many index points a member's move prints as 0.0.
MIN_POINTS = 0.05
DISCLAIMER = "Data only, not investment advice."


def index_url(code: str = "jmi", close: Optional[str] = None, card: bool = False) -> str:
    """The post's link. X keeps a link's card about a week by its address,
    so the same address every Monday could show last week's chart: the close
    covered (`utm_content`, ISO date) makes each week's address its own.
    With `card` the link is the week's card page (/indexes/<code>/moved,
    2026-12-04), whose share picture is the "What moved the JMI" card: the
    three members, their points and the note travel with the post as a
    picture. Without it, the index's own page and its chart."""
    path = f"/indexes/{code}/moved" if card else f"/indexes/{code}"
    url = f"{SITE}{path}?{UTM}"
    return f"{url}&utm_content={close}" if close else url


def has_card(code: str, close: str) -> bool:
    """Whether the card page has a card for this close (core/index_card.py).
    Never raises: a post is not held up by its picture, it links the index's
    page instead."""
    try:
        from core.index_card import card_data
        card = card_data(code)
        return not card.get('reason') and card.get('to') == close
    except Exception:  # noqa: BLE001
        logger.exception("Index week post: the card check failed for %s", code)
        return False


def _label(day: date) -> str:
    # "Dec 4": no year, the post is dated by X itself (as weekly_post).
    return f"{day.strftime('%b')} {day.day}"


def _signed(value: float) -> str:
    return f"{value:+.1f}"


def _metal_change(symbol: str, since: date, until: date) -> Optional[float]:
    """The metal's change, in percent, between its last price on or before
    each day (the last scrape of a Toronto day). None when either day has no
    price within METAL_SLACK_DAYS."""
    from django.db.models.functions import TruncDate

    from core.models import MetalPrice

    rows = list(
        MetalPrice.objects
        .filter(metal=symbol, scraped_at__date__gte=since - timedelta(days=METAL_SLACK_DAYS),
                scraped_at__date__lte=until)
        .annotate(day=TruncDate('scraped_at'))
        .order_by('day', '-scraped_at')
        .distinct('day')
    )

    def on(day: date) -> Optional[float]:
        best = None
        for r in rows:
            if r.day > day:
                break
            best = r
        if best is None or (day - best.day).days > METAL_SLACK_DAYS:
            return None
        return float(best.mid_price)

    a, b = on(since), on(until)
    if not a or not b:
        return None
    return (b / a - 1) * 100


def week_data(code: str = "jmi", today: Optional[date] = None) -> dict:
    """What the post says, read from the database. Always a dict: `reason`
    when there is nothing to post (the index is not public, its last value
    was carried or held, the feed is stale, there are not two levels), else
    the figures `compose_index_post` prints. `key` is the last close covered:
    one post per close."""
    from core import index_calc as ic
    from core.models import IndexConstituent, IndexDefinition, IndexValue, MetalPrice
    from core.trading_calendar import today_et

    today = today or today_et()
    idx = IndexDefinition.objects.filter(code=code, is_published=True).first()
    if idx is None:
        return {'reason': 'no_index'}
    latest = IndexValue.objects.filter(index=idx).order_by('-date').first()
    if latest is None:
        return {'reason': 'no_value'}
    if latest.status != 'published':
        return {'reason': f'last_value_{latest.status}', 'date': latest.date.isoformat()}
    if (today - latest.date).days > STALE_DAYS:
        return {'reason': 'stale', 'date': latest.date.isoformat()}
    moved = ic.contributions(idx, latest.date - timedelta(days=7), latest.date, top=6)
    if not moved or not moved['level_from']:
        return {'reason': 'no_week', 'date': latest.date.isoformat()}

    held = set(IndexConstituent.objects.filter(index=idx, effective_to__isnull=True, held_price__isnull=False)
               .values_list('company_id', flat=True))

    def members(items: list) -> list:
        return [{'ticker': i['ticker'] or i['name'], 'points': i['points']}
                for i in items
                if i['company_id'] not in held and abs(i['points']) >= MIN_POINTS][:2]

    since, until = date.fromisoformat(moved['from']), date.fromisoformat(moved['to'])
    symbol = idx.metal_symbol or 'XAU'
    return {
        'code': idx.code,
        'name': 'Junior Mining Index' if idx.is_master else idx.name,
        'key': moved['to'], 'from': moved['from'], 'to': moved['to'],
        'level': moved['level_to'],
        'change_pct': (moved['level_to'] / moved['level_from'] - 1) * 100,
        'metal': dict(MetalPrice.METAL_CHOICES).get(symbol, ''),
        'metal_change_pct': _metal_change(symbol, since, until),
        'up': members(moved['up']),
        'down': members(moved['down']),
        # Link the week's card page when it has this close's card.
        'card': has_card(idx.code, moved['to']),
    }


def post_url(data: dict) -> str:
    """The link of the post `week_data` describes."""
    return index_url(data['code'], data['to'], card=bool(data.get('card')))


def compose_index_post(data: dict) -> str:
    """One post, under 280 characters as X counts them (a link is 23), ending
    with the disclaimer. When it runs long the metal goes first, then each
    list's second name, then the lists."""
    url = post_url(data)
    until = date.fromisoformat(data['to'])

    def build(metal: bool, names: int) -> str:
        head = (f"{data['name']}, week to {_label(until)}: "
                f"{data['level']:,.2f} ({_signed(data['change_pct'])}%).")
        if metal and data.get('metal') and data.get('metal_change_pct') is not None:
            head += f" {data['metal']} {_signed(data['metal_change_pct'])}%."
        lines = [head]
        for label, key in (("Most points added", 'up'), ("Most taken", 'down')):
            items = (data.get(key) or [])[:names]
            if items:
                lines.append(f"{label}: " + ", ".join(f"{i['ticker']} {_signed(i['points'])}" for i in items) + ".")
        lines.append(f"What moved it, members and rules: {url}")
        lines.append(DISCLAIMER)
        return "\n".join(lines)

    text = ''
    for metal, names in ((True, 2), (False, 2), (False, 1), (False, 0)):
        text = build(metal, names)
        if visible_length(text, url) <= MAX_POST_CHARS:
            break
    return text


def visible_length(text: str, url: str) -> int:
    """The length X counts: the link as 23 characters whatever its own."""
    return len(text) - len(url) + X_LINK_CHARS
