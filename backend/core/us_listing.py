"""
A company's US trading symbol, read from its own releases (SEO plan of
2026-12-09: US searchers see the site at a better position than Canadians
and click a quarter as often; profiles carried the home-exchange ticker
only).

Releases state the listings beside the company's name, in the dateline or
the heading: "(TSXV: AUMB) (OTCQX: AUMBF)", "(TSX-V: PGZ | OTCQB: PGZFF |
FSE: 2EU)", "TSX | NYSE American: SVM". A listing is read as a *token*
(market label, colon, symbol) and tokens that follow one another with only
separators between them are one *cluster*: a company's own line of
listings. A US symbol counts for a company only from a cluster that also
holds the company's home ticker, so a partner's or an acquirer's listings
("... and Partner Corp. (TSXV: PPP; OTCQB: PPPPF)") are never taken: their
cluster holds their own ticker, not ours.

A symbol is taken when two of the company's releases of the last 24 months
state it and the newest of them is from the last 12 months of the
company's own listing lines; the market tier (OTCQX / OTCQB / OTCID / Pink)
is the newest release's, since companies move between tiers. One release is not
enough: a typo in one dateline would become the profile's symbol.

Nothing here fetches anything: the texts are the stored release bodies.
`refresh` writes `Company.us_symbol` / `us_market` / `us_symbol_seen_on`;
a symbol an editor typed (`us_symbol_source` 'admin') is never changed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, List, Optional

# Market key -> the label a page prints.
#
# 'otcid' since 2026-12-10. OTC Markets split its Pink market on 2025-07-01
# into OTCID (the "Basic Market") and Pink Limited, and companies write the
# new tier as they write the others: "(TSXV: APX, OTCID: SLMLF)". The reader
# knew no such label and took it for an exchange it does not name, so such a
# release stated no US listing at all: Apex Resources, which writes nothing
# else, had no symbol on file, and Canstar read "OTC Pink" from the releases
# before it changed its line. Eleven companies wrote it in 66 releases of
# the year to that day. No release on file writes "Pink Limited" as a
# listing's label (only OTC Markets' own boilerplate names it), so it has
# none here.
US_MARKETS = {
    'otcqx': 'OTCQX',
    'otcqb': 'OTCQB',
    'otcid': 'OTCID',
    'pink': 'OTC Pink',
    'otc': 'OTC',
    'nyse_american': 'NYSE American',
    'nyse': 'NYSE',
    'nasdaq': 'NASDAQ',
}
OTC_MARKETS = frozenset({'otcqx', 'otcqb', 'otcid', 'pink', 'otc'})

# A home exchange on which the company already trades in the US: nothing
# to add beside it.
US_HOME_EXCHANGES = frozenset({'nyse', 'nyse_american', 'nasdaq', 'otc'})

LOOKBACK_DAYS = 730
FRESH_DAYS = 365
MIN_RELEASES = 2
MAX_RELEASES = 60
# A plain "OTC" names no tier. When the newest statement of a symbol is the
# plain label, the tier is the newest named one (OTCQX, OTCQB, OTCID, OTC
# Pink) among the symbol's last TIER_STATEMENTS statements: Rua Gold writes
# "OTCQB: NZAUF" in most releases and "OTC: NZAUF" in some, and read as
# plain OTC whenever the newest was one of those (17 companies carried the
# plain label on 2026-12-09).
#
# Three statements, not six (the same evening). A company that drops a tier
# also goes on to write the plain label, and with six a tier named months
# ago stood: Prismo Metals wrote OTCQB to 2026-07-15 and the plain label in
# its next three releases, San Lorenzo OTCQB twice and the plain label in
# the three after. OTC Markets' own pages could not be read (the site
# answers a script with an empty page), so every stored tier was compared
# with the exchange Yahoo's chart endpoint names for the symbol (OQX, OQB,
# PNK; 15 of 15 companies that state one tier in every release agreed, and
# 310 of the 323 stored tiers): both read as Pink there, and the five
# companies that alternate between a tier and the plain label (McFarlane
# Lake, Triumph Gold, Max Resource, Mirasol, Red Metal) as the tier named.
# With three, those five keep it and the two read plain "OTC", which claims
# no tier. Inventus (OTCQX on 2026-11-25, the plain label on 12-08, Pink at
# Yahoo) keeps the tier its last named statement gives: a tier two weeks old
# may be newer than Yahoo's label.
TIER_STATEMENTS = 3

# Labels, longest first within a family so "NYSE American" is not read as
# "NYSE". Each maps to a market key; keys outside US_MARKETS are the other
# listings a cluster may hold (the home exchange, Frankfurt).
_LABELS = [
    (r'OTCQX(?:\s+Best(?:\s+Market)?)?', 'otcqx'),
    (r'OTCQB(?:\s+Venture(?:\s+Market)?)?', 'otcqb'),
    # Before the plain "OTC": the alternation is tried in this order.
    (r'OTCID(?:\s+Basic(?:\s+Market)?)?', 'otcid'),
    (r'OTC[\s\-]*Pinks?(?:\s+(?:Sheets|Open\s+Market|Market))?', 'pink'),
    (r'OTCPK', 'pink'),
    (r'Pink\s+Sheets', 'pink'),
    (r'OTC(?:\s*MKTS|\s+Markets?|\s*BB|[\s\-]+US|[\s\-]+U\.S\.)?', 'otc'),
    (r'US[\s\-]+OTC|U\.S\.\s+OTC', 'otc'),
    (r'NYSE[\s\-]*American|NYSE[\s\-]*MKT|NYSE[\s\-]*AMEX|NYSE[\s\-]A\b|NYSEAMERICAN|NYSEAM', 'nyse_american'),
    (r'NYSE', 'nyse'),
    (r'NASDAQ(?:[\s\-]?(?:CM|GS|GM))?', 'nasdaq'),
    (r'TSX[\s.\-–]*V(?:enture)?(?:\s+Exchange)?|TSX\s+Venture(?:\s+Exchange)?|TSXV', 'tsxv'),
    (r'TSX|Toronto\s+Stock\s+Exchange', 'tsx'),
    (r'CSE|CNSX|Canadian\s+Securities\s+Exchange', 'cse'),
    (r'NEO|Cboe\s+(?:CA|Canada)', 'neo'),
    (r'ASX', 'asx'),
    (r'AIM|LSE', 'lse'),
    (r'FSE|FRA|FWB|Frankfurt|XETRA|Xetra|BVL|BVLAC|JSE|SSE|BMV|WKN|ISIN', 'other'),
]
_LABEL_ALT = '|'.join(f'(?P<l{i}>{pattern})' for i, (pattern, _) in enumerate(_LABELS))
_LABEL_KEYS = {f'l{i}': key for i, (_, key) in enumerate(_LABELS)}
# The known labels in any case ("Nasdaq", "Tsx-V"); symbols and the generic
# label below are capitals only, so the patterns carry no global flag.
_KNOWN = '(?i:' + '|'.join(f'(?:{pattern})' for pattern, _ in _LABELS) + ')'
# An exchange this list does not name ("NSX: KYX", Koryx's Namibian
# listing) is still a listing: unread, it would cut the line in two.
_ANY_LABEL = rf'(?:{_KNOWN}|[A-Z]{{2,8}})'
_JOIN = r'(?:\s*[/|&,]\s*|\s+and\s+)'

# A Frankfurt symbol may open with a digit ("FRA: 2KY"): it has to be read
# as a listing, or it would break the line it stands in the middle of.
_SYMBOL = r'[A-Z0-9][A-Z0-9]{0,6}(?:\.[A-Z]{1,2})?'

# "OTCQB: AUMBF", "TSX | NYSE American: SVM", "NYSE American and TSX: VGZ"
# (one symbol on both). The colon is required: "NYSE American LLC" and
# "OTC Markets Group" have none.
_TOKEN = re.compile(
    rf'(?<![A-Za-z])(?P<labels>{_ANY_LABEL}(?:{_JOIN}{_ANY_LABEL}){{0,3}})'
    # Not before another colon: in "NEWS RELEASE: TSXV: OUR" the listing is
    # the second pair, and "RELEASE: TSXV" would swallow its label.
    rf'\s*[:：]\s*(?P<symbol>{_SYMBOL})(?![A-Za-z0-9])(?!\s*[:：])'
)
# The same the other way round: "(HVG:TSX.V; HVGDF:OTCMKTS)", "(ASM:
# TSX/NYSE American, GV6: FSE)". Known labels only.
_TOKEN_REVERSED = re.compile(
    rf'(?<![A-Za-z0-9])(?P<symbol>{_SYMBOL})\s*[:：]\s*'
    # Nor here: in "(AZT: TSX-V, OTCQB: AZZTF)" the OTCQB is AZZTF's.
    rf'(?P<labels>{_KNOWN}(?:{_JOIN}{_KNOWN}){{0,3}})(?![A-Za-z])(?!\s*[:：])'
)
_ONE_LABEL = re.compile(_LABEL_ALT, re.IGNORECASE)

# What may stand between two listings of one company's line.
_GAP = re.compile(r'^[\s;,|/&()\[\]–—\-•·]*(?:(?:and|or)\b)?[\s;,|/&()\[\]–—\-•·]*$', re.IGNORECASE)
_GAP_MAX = 14

_NOT_A_SYMBOL = frozenset({
    'THE', 'AND', 'INC', 'LLC', 'LTD', 'CORP', 'US', 'USA', 'TBD', 'TBA', 'NA',
    'EXCHANGE', 'MARKET', 'MARKETS', 'SYMBOL', 'TICKER',
})


@dataclass(frozen=True)
class Token:
    market: str
    symbol: str
    start: int
    end: int


@dataclass(frozen=True)
class Reading:
    """One US listing a text states in the company's own listing line."""
    market: str
    symbol: str


def _markets(labels: str) -> List[str]:
    found = []
    for part in re.split(_JOIN, labels):
        m = _ONE_LABEL.fullmatch(part.strip())
        key = _LABEL_KEYS[m.lastgroup] if m else 'other'
        if key not in found:
            found.append(key)
    return found


def tokens(text: str) -> List[Token]:
    """Every listing the text writes as label, colon, symbol (or the
    reverse), in the order they stand."""
    out: List[Token] = []
    for pattern in (_TOKEN, _TOKEN_REVERSED):
        for m in pattern.finditer(text or ''):
            symbol = m.group('symbol')
            if symbol in _NOT_A_SYMBOL:
                continue
            for market in _markets(m.group('labels')):
                out.append(Token(market, symbol, m.start(), m.end()))
    out.sort(key=lambda t: (t.start, t.end))
    return out


def clusters(text: str) -> List[List[Token]]:
    """Listings that follow one another with only separators between them."""
    found = tokens(text)
    groups: List[List[Token]] = []
    for token in found:
        if groups:
            last = groups[-1][-1]
            gap = text[last.end:token.start] if token.start >= last.end else ''
            if token.start == last.start or (len(gap) <= _GAP_MAX and _GAP.match(gap)):
                groups[-1].append(token)
                continue
        groups.append([token])
    return groups


def home_ticker(ticker: str) -> str:
    """'AUMB.V' as 'AUMB': the symbol as a release writes it after 'TSXV:'."""
    t = (ticker or '').strip().upper()
    return re.sub(r'\.(V|TO|CN|C|AX|L)$', '', t)


_TIER_ORDER = list(US_MARKETS)


def _temporary(symbol: str, markets: dict) -> bool:
    """A five-letter OTC symbol ending in D: the twenty-day symbol after a
    consolidation or a name change."""
    return (len(symbol) == 5 and symbol.endswith('D')
            and all(m in OTC_MARKETS for m in markets.values()))


def _us_symbol_ok(market: str, symbol: str) -> bool:
    if market in OTC_MARKETS:
        # A foreign issuer's OTC symbol is five letters; a few have four.
        return bool(re.fullmatch(r'[A-Z]{4,5}', symbol))
    return bool(re.fullmatch(r'[A-Z]{1,5}', symbol))


def readings(text: str, ticker: str) -> List[Reading]:
    """
    The US listings a text states in a cluster that holds the company's own
    home ticker. A cluster naming two different US symbols is skipped.
    """
    home = home_ticker(ticker)
    if not home:
        return []
    out: List[Reading] = []
    for group in clusters(text):
        # "TSX | NYSE American: SVM" is two tokens at one place, the home
        # one and the US one, so a shared symbol passes this test too.
        if not any(t.symbol == home and t.market not in US_MARKETS for t in group):
            continue
        us = [t for t in group if t.market in US_MARKETS and _us_symbol_ok(t.market, t.symbol)]
        if not us or len({t.symbol for t in us}) > 1:
            continue
        # One symbol under two OTC labels ("OTCQB / OTC: X"): the tier named
        # first that is a tier.
        best = sorted(us, key=lambda t: _TIER_ORDER.index(t.market))[0]
        reading = Reading(best.market, best.symbol)
        if reading not in out:
            out.append(reading)
    return out


@dataclass
class Verdict:
    symbol: str = ''
    market: str = ''
    seen_on: Optional[date] = None
    releases: int = 0          # releases stating the chosen symbol
    listing_releases: int = 0  # releases with any listing line of the company
    others: tuple = ()         # other symbols read, with their counts
    reason: str = ''           # why nothing was taken

    @property
    def found(self) -> bool:
        return bool(self.symbol)


def decide(rows: Iterable[tuple], ticker: str) -> Verdict:
    """
    `rows` are (release_date, text) of the company's releases, any order.
    The newest stated symbol is taken when `MIN_RELEASES` releases state it
    and the newest of them is within `FRESH_DAYS` of the newest release
    that carries any listing line of the company.
    """
    home = home_ticker(ticker)
    verdict = Verdict()
    if not home:
        verdict.reason = 'no home ticker'
        return verdict
    by_symbol: dict = {}
    newest_line: Optional[date] = None
    for day, text in rows:
        if not text or day is None:
            continue
        groups = clusters(text)
        if not any(t.symbol == home and t.market not in US_MARKETS for g in groups for t in g):
            continue
        verdict.listing_releases += 1
        if newest_line is None or day > newest_line:
            newest_line = day
        # One release counts once for a symbol, under the tier it names
        # first in US_MARKETS' order (a heading's "OTCQB" over a footer's
        # plain "OTC").
        stated: dict = {}
        for reading in readings(text, ticker):
            held = stated.get(reading.symbol)
            if held is None or _TIER_ORDER.index(reading.market) < _TIER_ORDER.index(held):
                stated[reading.symbol] = reading.market
        for symbol, market in stated.items():
            entry = by_symbol.setdefault(symbol, {'days': [], 'markets': {}, 'stated': []})
            entry['days'].append(day)
            entry['markets'].setdefault(day, market)
            entry['stated'].append((day, market))
    if not by_symbol:
        verdict.reason = 'no US listing stated' if verdict.listing_releases else 'no listing line'
        return verdict
    # The symbol whose newest statement is the most recent; ties by count.
    ranked = sorted(by_symbol.items(), key=lambda kv: (max(kv[1]['days']), len(kv[1]['days'])), reverse=True)
    # After a consolidation the OTC symbol ends in "D" for twenty trading
    # days ("APGOD" for APGOF) and then goes back: such a symbol is never a
    # company's symbol. Its "F" form, when the releases have stated it,
    # stands in its place; otherwise the next symbol is read.
    while ranked and _temporary(ranked[0][0], ranked[0][1]['markets']):
        temporary = ranked.pop(0)[0]
        twin = temporary[:-1] + 'F'
        ranked.sort(key=lambda kv: kv[0] != twin)
        if not ranked:
            verdict.reason = f'{temporary} is a temporary symbol'
            return verdict
    symbol, entry = ranked[0]
    verdict.others = tuple((s, len(e['days'])) for s, e in ranked[1:])
    newest = max(entry['days'])
    if len(entry['days']) < MIN_RELEASES:
        verdict.reason = f'{symbol} stated in one release only'
        return verdict
    if newest_line and (newest_line - newest).days > FRESH_DAYS:
        verdict.reason = f'{symbol} last stated {newest}, listing lines run to {newest_line}'
        return verdict
    verdict.symbol = symbol
    verdict.market = _tier(entry['stated'])
    verdict.seen_on = newest
    verdict.releases = len(entry['days'])
    return verdict


def _tier(stated: list) -> str:
    """The symbol's market from its statements, one (day, market) a release:
    the newest statement's, unless that is the plain "OTC" and one of the
    last TIER_STATEMENTS statements names a tier, when it is the newest tier
    named. A statement is a release, not a day: San Lorenzo's two releases
    of 2026-10-16 are two of its three plain statements in a row (counted by
    day, the OTCQB of September 8 was still the third). Among releases of
    one day a named tier is read first."""
    newest_first = sorted(stated, key=lambda s: (-s[0].toordinal(), _TIER_ORDER.index(s[1])))
    newest = newest_first[0][1]
    if newest != 'otc':
        return newest
    for _day, market in newest_first[1:TIER_STATEMENTS]:
        if market in OTC_MARKETS and market != 'otc':
            return market
    return newest


def label(market: str) -> str:
    return US_MARKETS.get(market, '')


def read_company(company, today: Optional[date] = None) -> Verdict:
    """The verdict for one company from its stored release texts."""
    from core.models import NewsRelease
    from core.trading_calendar import today_et

    today = today or today_et()
    if (company.exchange or '').lower() in US_HOME_EXCHANGES:
        return Verdict(reason='home exchange is a US market')
    since = today - timedelta(days=LOOKBACK_DAYS)
    rows = (
        NewsRelease.objects
        .filter(company=company, release_date__gte=since, release_date__lte=today)
        .exclude(full_text='')
        .order_by('-release_date')
        .values_list('release_date', 'title', 'full_text')[:MAX_RELEASES]
    )
    # The listing line is in the heading or the dateline: the opening is
    # enough, and the closing "About" paragraph, where some companies keep
    # it.
    texts = []
    for day, title, body in rows:
        texts.append((day, f'{title}\n{body[:6000]}\n{body[-3000:] if len(body) > 6000 else ""}'))
    return decide(texts, company.ticker_symbol)


def refresh(companies=None, apply: bool = False, today: Optional[date] = None) -> dict:
    """
    Read every active listed company (or `companies`) and, with `apply`,
    write what changed. A symbol typed by an editor stays. A symbol no
    longer stated is cleared only when the company's listing lines have
    gone on without it (the verdict's own freshness rule), never because
    the releases have no text.
    """
    from django.utils import timezone
    from core.models import Company

    if companies is None:
        companies = (
            Company.objects
            .filter(is_active=True, is_deleted=False)
            .exclude(ticker_symbol='')
        )
    report = {'read': 0, 'found': 0, 'set': [], 'changed': [], 'cleared': [], 'kept_admin': 0,
              'one_release': [], 'conflicts': []}
    now = timezone.now()
    for company in companies:
        if company.us_symbol_source == 'admin':
            report['kept_admin'] += 1
            continue
        verdict = read_company(company, today)
        report['read'] += 1
        if verdict.others and verdict.found:
            report['conflicts'].append((company.id, company.name, verdict.symbol, verdict.others))
        if 'one release only' in verdict.reason:
            report['one_release'].append((company.id, company.name, verdict.reason))
        fields = {}
        if verdict.found:
            report['found'] += 1
            if company.us_symbol != verdict.symbol or company.us_market != verdict.market:
                kind = 'changed' if company.us_symbol else 'set'
                report[kind].append((company.id, company.name, company.us_symbol, company.us_market,
                                     verdict.symbol, verdict.market, verdict.releases))
                fields.update(us_symbol=verdict.symbol, us_market=verdict.market,
                              us_symbol_source='release')
            if company.us_symbol_seen_on != verdict.seen_on:
                fields['us_symbol_seen_on'] = verdict.seen_on
        elif company.us_symbol and 'listing lines run to' in verdict.reason:
            report['cleared'].append((company.id, company.name, company.us_symbol, verdict.reason))
            fields.update(us_symbol='', us_market='', us_symbol_source='', us_symbol_seen_on=None)
        if apply:
            fields['us_symbol_checked_at'] = now
            # A queryset update: `updated_at` stays the company's own, and
            # the slug / former-name work in save() has nothing to do here.
            Company.objects.filter(pk=company.pk).update(**fields)
    return report
