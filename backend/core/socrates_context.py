"""
Entities resolved from the question before the model runs (2026-10-14).

The assistant used to learn what a question was about only by calling
tools: a company question cost a details call, a price call and a news
call before any reasoning. This module reads the question server-side,
finds the companies, projects, people and metals it names, and renders a
compact, verified block that opens the user turn (in the system prompt
until 2026-10-24, which broke the prompt cache every turn), so many
questions need no tool call at all and the rest start with the company
already in hand.

Everything here is cheap: the company and project name tables are cached
for ten minutes, the per-company card is a handful of indexed queries, and
the whole block is capped (three companies, two projects, two people).
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

from django.core.cache import cache

logger = logging.getLogger(__name__)

MAX_COMPANIES = 3
MAX_PROJECTS = 2
MAX_PEOPLE = 2
# Capitalised phrases of a question that may go to the database as a person
# lookup. A long pasted message had hundreds, each an iregex scan of the
# management table and the SEDI filings (audit 2026-10-24).
MAX_PEOPLE_CANDIDATES = 20
NAME_TABLE_TTL = 600

# Words that are company names on their own but also ordinary words in a
# mining question. A one-word name must appear capitalised to count.
_GENERIC_WORDS = frozenset({
    'gold', 'silver', 'copper', 'lithium', 'nickel', 'uranium', 'metals', 'mining', 'resources',
    'minerals', 'exploration', 'corp', 'inc', 'ltd', 'company', 'north', 'south', 'west', 'east',
    'american', 'canadian', 'pacific', 'atlantic', 'royal', 'first', 'new', 'great', 'western',
})
_METALS = ['gold', 'silver', 'platinum', 'palladium', 'copper', 'nickel', 'lithium', 'cobalt',
           'uranium', 'zinc', 'rare earths']


def _name_table() -> List[Tuple[int, str, str, List[str]]]:
    """[(company_id, name, ticker, [aliases...])] for active companies."""
    rows = cache.get('socrates-ctx-names')
    if rows is not None:
        return rows
    from core.models import Company
    rows = []
    for c in Company.objects.filter(is_active=True, is_deleted=False).values('id', 'name', 'ticker_symbol', 'legal_name'):
        aliases = []
        if c['legal_name'] and c['legal_name'] != c['name']:
            aliases.append(c['legal_name'])
        rows.append((c['id'], c['name'], (c['ticker_symbol'] or '').upper(), aliases))
    cache.set('socrates-ctx-names', rows, NAME_TABLE_TTL)
    return rows


def _project_table() -> List[Tuple[int, int, str]]:
    rows = cache.get('socrates-ctx-projects')
    if rows is not None:
        return rows
    from core.models import Project
    rows = [(p['id'], p['company_id'], p['name']) for p in
            Project.objects.filter(is_active=True).values('id', 'company_id', 'name')
            if p['name'] and len(p['name']) >= 5]
    cache.set('socrates-ctx-projects', rows, NAME_TABLE_TTL)
    return rows


_LEGAL_TAIL = re.compile(r'\b(inc|inc\.|ltd|ltd\.|corp|corp\.|corporation|limited|plc|co\.|company)\s*$', re.I)


def _core_name(name: str) -> str:
    """'Gold Terra Resource Corp.' -> 'gold terra resource'; the legal tail
    is what readers leave out."""
    return _LEGAL_TAIL.sub('', name.strip().rstrip('.')).strip().lower()


def _present(phrase: str, text_lower: str) -> bool:
    return re.search(r'(?<![a-z0-9])' + re.escape(phrase) + r'(?![a-z0-9])', text_lower) is not None


def find_companies(message: str) -> List[int]:
    """Company ids the message names, by ticker (an upper-case token) or by
    name (the name without its legal tail, as a whole phrase; a one-word
    generic name only when written capitalised)."""
    text = message or ''
    lower = text.lower()
    upper_tokens = set(re.findall(r'\b[A-Z][A-Z0-9.\-]{1,7}\b', text))
    found: List[Tuple[int, int]] = []   # (position, id)
    for cid, name, ticker, aliases in _name_table():
        pos = None
        if ticker and ticker in upper_tokens and len(ticker) >= 2:
            pos = text.find(ticker)
        else:
            variants = []
            for candidate in [name, *aliases]:
                core = _core_name(candidate)
                variants.append(core)
                words = core.split()
                # "Gold Terra" for "Gold Terra Resource Corp.": readers drop
                # the descriptive tail; two leading words that are not both
                # generic are still the name.
                if len(words) >= 3 and not all(w in _GENERIC_WORDS for w in words[:2]):
                    variants.append(' '.join(words[:2]))
            for core in variants:
                if len(core) < 3:
                    continue
                if ' ' not in core and core in _GENERIC_WORDS:
                    continue
                if ' ' not in core and len(core) < 5:
                    continue
                if _present(core, lower):
                    # A one-word name must be written as a name: an occurrence
                    # that opens with a capital. Not the name with only its
                    # first letter raised: "GoldMining Inc" was not
                    # "Goldmining" and went unresolved until 2026-11-28.
                    if ' ' not in core and not any(
                            m.group(0)[0].isupper() for m in re.finditer(
                                r'(?<![A-Za-z0-9])' + re.escape(core) + r'(?![A-Za-z0-9])', text, re.I)):
                        continue
                    pos = lower.find(core)
                    break
        if pos is not None:
            found.append((pos, cid))
    found.sort()
    seen, out = set(), []
    for _, cid in found:
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out[:MAX_COMPANIES]


# Words a project name often starts with that are also ordinary words, or
# that start the names of many projects: never matched as a project's
# leading word on their own (2026-11-28).
_HEAD_STOPWORDS = frozenset({
    'golden', 'eagle', 'black', 'red', 'blue', 'big', 'little', 'long', 'white', 'green', 'grey', 'gray',
    'silver', 'gold', 'copper', 'iron', 'nickel', 'lithium', 'uranium', 'zinc', 'cobalt', 'tin', 'lead',
    'north', 'south', 'east', 'west', 'northern', 'southern', 'eastern', 'western', 'central', 'upper',
    'lower', 'lake', 'lakes', 'mountain', 'mount', 'hill', 'hills', 'ridge', 'creek', 'river', 'rock',
    'rocks', 'star', 'king', 'kings', 'queen', 'royal', 'grand', 'great', 'new', 'old', 'high', 'hidden',
    'lucky', 'last', 'lost', 'mother', 'twin', 'cross', 'victory', 'liberty', 'union', 'crown', 'diamond',
    'bear', 'wolf', 'fox', 'elk', 'moose', 'deer', 'lion', 'tiger', 'thunder', 'sun', 'moon', 'summit',
    'peak', 'pass', 'valley', 'canyon', 'mesa', 'ranch', 'island', 'bay', 'point', 'harbour', 'harbor',
    'falls', 'springs', 'fork', 'pine', 'cedar', 'spruce', 'maple', 'birch', 'willow', 'rainbow', 'sunset',
    'sunrise', 'project', 'property', 'properties', 'projects', 'mine', 'mines', 'deposit', 'zone',
    'district', 'camp', 'belt', 'trend', 'claims', 'block', 'main', 'south-east', 'the', 'what', 'which',
    'when', 'where', 'how', 'does', 'tell', 'show', 'give', 'list', 'compare', 'latest', 'recent', 'about',
    'american', 'canadian', 'pacific', 'atlantic', 'first', 'phoenix', 'bonanza', 'mammoth', 'discovery',
    'santa', 'san', 'los', 'las', 'del', 'cerro', 'rio', 'monte', 'mina', 'nueva', 'nuevo',
    # majors, camps and regions a question names for themselves (the replay
    # of 2026-11-28 took Newmont for Enduro's Newmont Lake, Timmins for Onyx's
    # Timmins South), and report words (Solstice's "Technical Summary ...")
    'newmont', 'barrick', 'agnico', 'kinross', 'teck', 'glencore', 'freeport', 'anglo', 'vale', 'fortuna',
    'timmins', 'kirkland', 'sudbury', 'abitibi', 'yukon', 'nevada', 'ontario', 'quebec', 'labrador',
    'nunavut', 'toronto', 'vancouver', 'cariboo', 'klondike', 'athabasca', 'chibougamau', 'matagami',
    'technical', 'critical', 'strategic', 'summary', 'update', 'report', 'results', 'exploration',
})


def _head_word(name: str) -> str:
    """The leading word of a project name of two or more words, folded."""
    words = re.findall(r"[A-Za-zÀ-ÿ'-]+", name or '')
    if len(words) < 2:
        return ''
    return words[0].lower().rstrip("'")


def _unique_heads() -> dict:
    """{leading word: (project id, company id)} for words that start the
    name of exactly one active project and are not stop words."""
    heads = cache.get('socrates-ctx-project-heads')
    if heads is not None:
        return heads
    seen: dict = {}
    for pid, cid, name in _project_table():
        head = _head_word(name)
        if len(head) < 4 or head in _HEAD_STOPWORDS or head in _GENERIC_WORDS:
            continue
        seen.setdefault(head, []).append((pid, cid))
    heads = {h: rows[0] for h, rows in seen.items() if len(rows) == 1}
    cache.set('socrates-ctx-project-heads', heads, NAME_TABLE_TTL)
    return heads


def find_projects(message: str, exclude_company_ids: List[int]) -> List[Tuple[int, int]]:
    """Projects the message names: by the whole name, or (2026-11-28) by its
    leading word written capitalised ("Storm's mineral reserve" for Aston
    Bay's Storm Copper) when that word starts exactly one active project's
    name and is not an ordinary word (_HEAD_STOPWORDS)."""
    lower = (message or '').lower()
    out = []
    for pid, cid, name in _project_table():
        core = name.lower().strip()
        if ' ' not in core and len(core) < 6:
            continue
        if core in _GENERIC_WORDS:
            continue
        if _present(core, lower):
            out.append((pid, cid))
    if len(out) < MAX_PROJECTS:
        heads = _unique_heads()
        text = message or ''
        for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z][a-zà-ÿ-]{3,})(?:['’]s)?(?![A-Za-z0-9])", text):
            row = heads.get(m.group(1).lower())
            if not row or row in out:
                continue
            # Part of another proper name: "Meta Critical Minerals", "Freegold
            # Ventures", "Silver Storm". A possessive before it is fine
            # ("Fortuna's Diamba Sud"); a capitalised word after it must be
            # the project's own second word ("Storm Copper") or an abbreviation.
            before = re.search(r"([A-Z][A-Za-z-]*)(['’]s)?\s+$", text[:m.start()])
            if before and not before.group(2):
                continue
            # An abbreviation after it is a report's ("Rogue PEA", "Storm PFS").
            after = re.match(r"\s+([A-Z][A-Za-z-]*)", text[m.end():])
            if after and not after.group(1).isupper() and after.group(1).lower() != _second_word(row[0]):
                continue
            out.append(row)
    return out[:MAX_PROJECTS]


def _second_word(project_id: int) -> str:
    for pid, _cid, name in _project_table():
        if pid == project_id:
            words = re.findall(r"[A-Za-zÀ-ÿ-]+", name)
            return words[1].lower() if len(words) > 1 else ''
    return ''


def _known_name_tokens() -> frozenset:
    """Every word of every displayed management name and every SEDI insider
    name, lower-cased, cached ten minutes. A phrase whose words are not all
    in here cannot match a row, so it never reaches the database."""
    toks = cache.get('socrates-ctx-name-tokens')
    if toks is not None:
        return toks
    from core.models import CompanyPerson, InsiderFiling
    from mcp_servers.people_tools import name_tokens
    found = set()
    for name in (CompanyPerson.objects.filter(is_current=True, last_seen_at__isnull=False)
                 .values_list('full_name', flat=True).iterator()):
        found.update(name_tokens(name))
    for name in InsiderFiling.objects.order_by().values_list('insider_name', flat=True).distinct().iterator():
        found.update(name_tokens(name))
    toks = frozenset(found)
    cache.set('socrates-ctx-name-tokens', toks, NAME_TABLE_TTL)
    return toks


def find_people(message: str) -> List[str]:
    """Capitalised two- or three-word runs that are on the management table
    or in the SEDI filings. The cached name-token set screens the phrases
    first; at most MAX_PEOPLE_CANDIDATES of them are looked up."""
    from core.models import CompanyPerson, InsiderFiling
    from mcp_servers.people_tools import name_q, name_tokens
    known = _known_name_tokens()
    out = []
    candidates = 0
    for m in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b", message or ''):
        phrase = m.group(1)
        tokens = name_tokens(phrase)
        if len(tokens) < 2 or tokens[0] in _GENERIC_WORDS or tokens[-1] in _GENERIC_WORDS:
            continue
        if not all(t in known for t in tokens):
            continue
        candidates += 1
        if candidates > MAX_PEOPLE_CANDIDATES:
            break
        if (CompanyPerson.objects.filter(name_q('full_name', tokens), is_current=True, last_seen_at__isnull=False).exists()
                or InsiderFiling.objects.filter(name_q('insider_name', tokens)).exists()):
            out.append(phrase)
        if len(out) >= MAX_PEOPLE:
            break
    return out


def company_card(company, user=None) -> str:
    """Eight lines on one company from the stored data. The insider net
    dollar figure is a Prospector figure (the profile's Insiders tab locks it
    below that tier), so it shows only when ``user`` meets the tier."""
    from core.models import CompanyPerson, Financing, MarketData, NewsRelease, Project
    from core.entitlements import meets_tier
    from core.insider_signals import net_by_company
    lines = [f"- {company.name} ({company.ticker_symbol or 'no ticker'}, "
             f"{company.get_exchange_display() if company.exchange else 'unlisted'}; id {company.id}; "
             f"/companies/{company.id}-{company.slug})"]
    latest = MarketData.objects.filter(company=company).order_by('-date').first()
    if latest:
        # Price x shares in the listing's currency, as the dossier and the
        # profile give it, with the stored US-dollar figure named as such.
        # Until 2026-11-27 the US-dollar figure was printed here under the
        # listing's currency ("market cap CAD 448.5M" for C$639.0M).
        cap_usd = latest.market_cap_usd if latest.market_cap_usd is not None else company.market_cap_usd
        cap = latest.close_price * company.shares_outstanding if company.shares_outstanding else None
        usd = f"USD {float(cap_usd) / 1e6:,.1f}M" if cap_usd else ''
        if cap:
            cap_text = (f", market cap {latest.currency} {float(cap) / 1e6:,.1f}M"
                        + (f" ({usd})" if usd and latest.currency != 'USD' else ''))
        else:
            cap_text = f", market cap {usd}" if usd else ''
        lines.append(f"  price {latest.currency} {float(latest.close_price):.2f} on {latest.date.isoformat()}"
                     + (f", day {float(latest.change_percent):+.1f}%" if latest.change_percent is not None else '')
                     + cap_text)
    flagship = Project.objects.filter(company=company, is_active=True).order_by('-is_flagship', 'name').first()
    if flagship:
        lines.append(f"  flagship: {flagship.name} ({flagship.get_project_stage_display()}, "
                     f"{flagship.get_primary_commodity_display()}, {flagship.country})"
                     + f"; {Project.objects.filter(company=company, is_active=True).count()} projects")
    releases = list(NewsRelease.objects.filter(company=company).order_by('-release_date', '-id')[:3])
    for nr in releases:
        has = 'text stored' if nr.full_text else ('summary only' if nr.summary else 'title only')
        lines.append(f"  release {nr.release_date.isoformat()} [id {nr.id}, {has}]: {nr.title[:110]}")
    open_rounds = Financing.objects.filter(company=company, is_deleted=False, is_closed=False).exclude(status='cancelled').count()
    total_rounds = Financing.objects.filter(company=company, is_deleted=False).count()
    lines.append(f"  financings on file: {total_rounds} ({open_rounds} open)")
    net = net_by_company([company.id], days=90).get(company.id)
    if net:
        line = f"  insiders, 90 days: {net.get('buy_count', 0)} buys / {net.get('sell_count', 0)} sells"
        if meets_tier(user, 'prospector'):
            line += f", net C${float(net.get('net_value') or 0):,.0f}"
        else:
            line += " (net dollar value is a Prospector figure; the reader's tier does not show it)"
        lines.append(line)
    else:
        lines.append("  insiders, 90 days: no open-market trades filed")
    people = CompanyPerson.displayed(company.id).count()
    lines.append(f"  management/board on file: {people} people")
    return '\n'.join(lines)


def build_context(message: str, scoped_company=None, user=None) -> str:
    """The block that opens the user turn, or '' when the question names
    nothing the platform knows. ``user`` gates the insider dollar figures.
    Never raises."""
    try:
        return _build(message, scoped_company, user)
    except Exception:  # noqa: BLE001
        logger.exception('socrates context failed')
        return ''


def _build(message: str, scoped_company=None, user=None) -> str:
    from core.models import Company, Project
    from mcp_servers.industry_data import IndustryDataServer

    company_ids = find_companies(message)
    if scoped_company is not None and scoped_company.id not in company_ids:
        company_ids = [scoped_company.id, *company_ids][:MAX_COMPANIES]
    parts: List[str] = []

    companies = list(Company.objects.filter(id__in=company_ids)) if company_ids else []
    companies.sort(key=lambda c: company_ids.index(c.id))
    for c in companies:
        parts.append(company_card(c, user))

    for pid, cid in find_projects(message, company_ids):
        if cid in company_ids:
            continue
        p = Project.objects.select_related('company').filter(id=pid).first()
        if p:
            parts.append(f"- project {p.name} belongs to {p.company.name} ({p.company.ticker_symbol or 'no ticker'}; "
                         f"id {p.company_id}): {p.get_project_stage_display()}, {p.get_primary_commodity_display()}, {p.country}")

    for phrase in find_people(message):
        parts.append(f"- person on file: {phrase} (people_search_person has their roles, filings and releases)")

    lower = (message or '').lower()
    metals = [m for m in _METALS if re.search(r'\b' + m + r'\b', lower)]
    if metals:
        try:
            industry = IndustryDataServer()
            quotes = []
            for metal in metals[:3]:
                res = industry._get_metal_prices({'metal': metal})
                for row in (res.get('prices') or [])[:1]:
                    price = row.get('ask') if row.get('ask') is not None else row.get('bid')
                    unit = row.get('unit') or 'USD/oz'
                    when = row.get('as_of') or ''
                    if price is not None:
                        quotes.append(f"{metal} {price:,.2f} {unit}" + (f" ({str(when)[:10]})" if when else ''))
            if quotes:
                parts.append('- metal prices on file: ' + '; '.join(quotes))
        except Exception:  # noqa: BLE001
            pass

    if not parts:
        return ''
    return ('Resolved from the question (verified platform data as of today; use it directly and call tools only '
            'for what it does not carry):\n' + '\n'.join(parts))
