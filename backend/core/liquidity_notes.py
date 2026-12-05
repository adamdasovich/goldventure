"""The liquidity note: one sentence on a row of the Liquidity Screener
("Can I Actually Sell?"), chosen by the row's days to exit.

From the "Socrates Personality Layer" doc (section 6, 2026-12-04). Its rule
for a data line with personality: a fixed template filled with numbers the
tool already computed, never free text from a model, and shown only where
what it says is known to hold. So each template below is the doc's sentence
word for word, and each has its conditions:

- The currency symbol is the listing's own. The tool's dollar volume is in
  the currency the stock trades in (C$ on the TSX, TSX-V and CSE, A$ on the
  ASX, US$ on a US exchange), so the position a reader picks is read in that
  currency too. A row whose sampled bars carry more than one currency, or a
  currency its exchange does not trade in, gets no note.
- "A fifth of each day's trading" is the planning rate of 20%. The page
  never asks for another; a call that does gets no notes.
- A session here is a session with a trade: the median is taken over those.
  Most juniors miss some (of the 56 companies 20 to 63 days from an exit on
  2026-12-04, 24 had traded on 90% or more of the sessions in their sample).
  So the small print under every note counts both ("Median of 39 sessions
  with a trade, of the last 48."), "about N weeks" is worked out at the
  stock's own rate of sessions with a trade, and "Liquidity is not the
  constraint at this size" is said only of a stock that traded on at least
  nine sessions in ten.
- 63 sessions are a quarter. A figure between 63 and 64 is rounded up, so the
  line never calls 63 sessions "longer than a quarter".

Nothing here reads the database: the caller hands in the row
(`core.views.market_quality.liquidity_data`).
"""
import math
from typing import Optional

# The planning rate the templates were written at ("a fifth").
NOTE_PARTICIPATION = 0.20

# A stock that traded on this share of the sessions in its sample trades
# nearly every day.
REGULAR_SHARE = 0.90

# Trading sessions in a quarter.
QUARTER_SESSIONS = 63

CURRENCY_SYMBOLS = {'CAD': 'C$', 'USD': 'US$', 'AUD': 'A$'}

# The currency each exchange on file trades in.
EXCHANGE_CURRENCY = {
    'tsx': 'CAD', 'tsxv': 'CAD', 'cse': 'CAD',
    'asx': 'AUD',
    'nyse': 'USD', 'nyse_american': 'USD', 'nasdaq': 'USD', 'otc': 'USD',
}

# The doc's five templates, by days to exit.
UNDER_ONE = (
    "{cur}{position} is under one day's sellable volume at the median of the "
    "last {sessions} sessions."
)
UNDER_ONE_REGULAR = " Liquidity is not the constraint at this size."
ONE_TO_FIVE = (
    "About {days} {session_word} to sell {cur}{position}, taking a fifth of "
    "each day's trading."
)
FIVE_TO_TWENTY = (
    "{days} sessions to exit {cur}{position} at the recent median, if nobody "
    "else is selling those days."
)
TWENTY_TO_QUARTER = (
    "{days} sessions, about {weeks} weeks, to exit {cur}{position}. At this "
    "volume a seller's own order is much of the day's market."
)
# The brief's own line. The doc allows it on the 20-to-63 row only: it edges
# toward advice.
PLAN_ACCORDINGLY = " Plan accordingly."
OVER_QUARTER = (
    "{days} sessions: longer than a quarter. The median session trades "
    "{cur}{median}."
)

SMALL_PRINT = (
    "Median of {sessions} sessions with a trade. Assumes {pct}% of each "
    "session's volume."
)
SMALL_PRINT_GAPS = (
    "Median of {sessions} sessions with a trade, of the last {span}. Assumes "
    "{pct}% of each session's volume."
)


def symbol_for(currency: Optional[str], exchange: Optional[str]) -> Optional[str]:
    """The listing's currency symbol, or None when the bars' currency is not
    the one its exchange trades in (or is one with no symbol here)."""
    currency = (currency or '').upper()
    expected = EXCHANGE_CURRENCY.get((exchange or '').lower())
    if not currency or expected != currency:
        return None
    return CURRENCY_SYMBOLS.get(currency)


def _half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def _money(value: float) -> str:
    return f"{_half_up(value):,}"


def band_of(days: Optional[float]) -> Optional[str]:
    """The doc's five rows: under 1, 1 to 5, 5 to 20, 20 to 63, over 63."""
    if days is None:
        return None
    if days < 1:
        return 'under_1'
    if days < 5:
        return '1_to_5'
    if days < 20:
        return '5_to_20'
    if days <= QUARTER_SESSIONS:
        return '20_to_63'
    return 'over_63'


def liquidity_note(row: dict, position: float, participation: float) -> Optional[dict]:
    """`{'band', 'text', 'small'}` for one screener row, or None when a
    condition above fails. `row` is a row of `liquidity_data`."""
    if abs(participation - NOTE_PARTICIPATION) > 1e-9:
        return None
    days = row.get('days_to_exit')
    band = band_of(days)
    sessions = int(row.get('sessions_sampled') or 0)
    median = float(row.get('median_daily_dollar_volume') or 0)
    cur = symbol_for(row.get('currency'), row.get('exchange'))
    if band is None or cur is None or sessions < 1 or median <= 0 or position <= 0:
        return None
    # The sessions the exchange held since the oldest bar in the sample; never
    # fewer than the stock's own.
    span = max(int(row.get('sessions_in_span') or 0), sessions)
    share = sessions / span
    position_text = _money(position)

    if band == 'under_1':
        text = UNDER_ONE.format(cur=cur, position=position_text, sessions=sessions)
        if share >= REGULAR_SHARE:
            text += UNDER_ONE_REGULAR
    elif band == '1_to_5':
        whole = max(1, _half_up(days))
        text = ONE_TO_FIVE.format(
            days=whole, session_word='session' if whole == 1 else 'sessions',
            cur=cur, position=position_text,
        )
    elif band == '5_to_20':
        text = FIVE_TO_TWENTY.format(days=_half_up(days), cur=cur, position=position_text)
    elif band == '20_to_63':
        whole = _half_up(days)
        # Sessions with a trade, turned into weeks at the stock's own rate.
        weeks = max(1, _half_up(whole / share / 5))
        text = TWENTY_TO_QUARTER.format(
            days=whole, weeks=weeks, cur=cur, position=position_text,
        ) + PLAN_ACCORDINGLY
    else:
        if median < 0.5:
            return None  # "trades C$0" would be said of a stock that trades
        text = OVER_QUARTER.format(
            days=f"{math.ceil(days):,}", cur=cur, median=_money(median),
        )

    pct = _half_up(participation * 100)
    small = (
        SMALL_PRINT.format(sessions=sessions, pct=pct) if span == sessions
        else SMALL_PRINT_GAPS.format(sessions=sessions, span=span, pct=pct)
    )
    return {'band': band, 'text': text, 'small': small}


def annotate(data: dict) -> dict:
    """Put `note` and `note_small` on every row of a screener payload that
    earns one. Returns the same dict."""
    summary = data.get('summary') or {}
    position = float(summary.get('position_size') or 0)
    participation = float(summary.get('participation_rate') or 0)
    for row in data.get('results') or []:
        note = liquidity_note(row, position, participation)
        row['note'] = note['text'] if note else None
        row['note_small'] = note['small'] if note else None
    return data
