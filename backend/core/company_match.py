"""The company a reader is typing into Socrates' question box (2026-12-08).

Reader Needs proposal 1, approved by the owner that day: readers typed a bare
company name or ticker into the box and spent one of a free reader's three
daily questions on a dossier the profile already shows (20 questions from 14
readers on 2026-12-07; 12 not served, 8 of them about a company not on file,
which the reader learnt only after sending). While the box holds a short text
and nothing has been sent, the page shows up to five companies on file that
the text names, each a link to the profile, and, when the text reads as a
bare name and nothing on file answers to it, "No company by that name is
covered on this site", with the closest name on file beside it when there is
one. Typing on into a full question leaves the box as it was.

What counts as a match, in order:
- what Socrates' own tools would resolve the text to
  (``rag_utils.resolve_company``: an exact name, former name, ticker or legal
  name; a ticker with its exchange suffix; a spelling the owner settled on
  /admin/socrates-questions; a unique substring; a bracketed listing), or the
  names it offers when the text is ambiguous;
- a company whose ticker is the text;
- a company whose name (or legal or former name), legal form aside, starts
  with the text, also with the spaces taken out ("Starcopper" is Star Copper
  Corp.).

So the box and the answer agree: "not covered" is said only when the
resolver finds nothing at all, including companies the directory does not
show. Only companies the directory shows are offered as links.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Dict, List, Optional

from django.core.cache import cache

logger = logging.getLogger(__name__)

MAX_MATCHES = 5
# A text longer than this is a question, not a name being typed.
MAX_WORDS = 6
MAX_CHARS = 80
# Prefix matching starts at three characters of name ("ast" for Aston Bay);
# a ticker is matched whole from two.
MIN_PREFIX_CHARS = 3
DIRECTORY_KEY = 'socrates:company_match:directory:v1'
DIRECTORY_TTL = 600
# Bump with any change to the rules: a text's answer is kept five minutes.
RESULT_KEY = 'socrates:company_match:v1'
RESULT_TTL = 300

_LEGAL_FORMS = frozenset({
    'inc', 'incorporated', 'corp', 'corporation', 'ltd', 'limited', 'llc', 'plc', 'co', 'company',
    'sa', 'ag', 'nl', 'se', 'ab', 'asa', 'bhd',
})
# A text that opens like a question or a request is not a name. Words no
# company name starts with: "New" (New Found Gold) and "I" (I-80 Gold) do.
_ASKING = re.compile(
    r"^(?:what|what's|whats|how|which|who|whose|why|when|where|is|are|was|were|do|does|did|can|could|"
    r"should|would|will|show|list|give|tell|compare|find|explain|summari[sz]e|pull|run|get|search|"
    r"please|hi|hello|hey|thanks|thank|help)\b",
    re.I,
)
# Before saying nothing on file answers to a text: an opening that makes it a
# request about something rather than a name ("info on zng", "latest gold").
_REQUEST_LEAD = re.compile(
    r"^(?:any|top|best|latest|recent|news|i'm|im|i'd|my|me|info|information|dossier|price|chart|"
    r"analy[sz]e|research|look|check|due|about|on|for|the|a|an|cheapest|cheap|biggest|largest|"
    r"smallest|highest|lowest|undervalued|value|most|small|big|junior|juniors)\b",
    re.I,
)
# One word that reads as a name: a capital, then letters ("Westgold",
# "Starcopper"); a drill-hole id ("SBCL-14-A") is not one.
_ONE_WORD_NAME = re.compile(r'^[A-Z][A-Za-z]{4,}$')
# The last word of a name a reader types: "Thesis Gold", "Heritage Mining",
# "White Hawk Ventures". Two words at least, so "uranium" alone is a topic.
_COMPANY_WORDS = frozenset({
    'mining', 'mines', 'mine', 'miners', 'gold', 'golds', 'silver', 'copper', 'metals', 'metal', 'minerals',
    'mineral', 'resources', 'resource', 'exploration', 'explorations', 'energy', 'uranium', 'lithium',
    'nickel', 'zinc', 'cobalt', 'graphite', 'vanadium', 'platinum', 'palladium', 'tungsten', 'antimony',
    'ventures', 'holdings', 'discovery', 'discoveries', 'royalties', 'royalty', 'capital', 'materials',
    'battery', 'industries', 'group', 'goldfields', 'fields',
})
# One word on its own that is a topic, not a company.
_TOPIC_WORDS = _COMPANY_WORDS | frozenset({
    'iron', 'tin', 'lead', 'coal', 'potash', 'helium', 'diamonds', 'diamond', 'rare', 'earths', 'oil', 'gas',
    'juniors', 'junior', 'stocks', 'stock', 'financing', 'financings', 'placements', 'insiders', 'warrants',
    'drilling', 'drill', 'results', 'tsx', 'tsxv', 'cse', 'asx', 'nyse', 'otc', 'canada', 'ontario', 'quebec',
    'nevada', 'yukon', 'saskatchewan', 'british', 'columbia', 'peru', 'mexico', 'chile', 'australia',
})
_TICKER_CAPS = re.compile(r'^[A-Z]{2,5}$')


def name_key(text: str) -> str:
    """Lower-case words of letters and digits, legal forms dropped: the key
    a typed name and a company's name are compared on (rag_utils'
    ``_name_key``, which is private)."""
    words = re.findall(r'[a-z0-9]+', (text or '').casefold())
    return ' '.join(w for w in words if w not in _LEGAL_FORMS)


def _directory() -> List[Dict[str, Any]]:
    """The companies the directory shows (active, not deleted, approved),
    with their match keys. Cached ten minutes: one read for every reader's
    keystrokes."""
    rows = cache.get(DIRECTORY_KEY)
    if rows is not None:
        return rows
    from .models import Company
    rows = []
    for c in (Company.objects.filter(is_active=True, is_deleted=False, approval_status='approved')
              .only('id', 'name', 'slug', 'ticker_symbol', 'exchange', 'legal_name', 'former_names')
              .order_by('name')):
        keys = {k for k in (name_key(c.name), name_key(c.legal_name),
                            *(name_key(n) for n in c.former_names_list)) if k}
        rows.append({
            'id': c.id, 'name': c.name, 'slug': c.slug or '',
            'ticker': (c.ticker_symbol or '').strip(), 'exchange': c.exchange or '',
            'keys': sorted(keys), 'compact': sorted({k.replace(' ', '') for k in keys}),
        })
    try:
        cache.set(DIRECTORY_KEY, rows, DIRECTORY_TTL)
    except Exception:  # noqa: BLE001
        logger.warning('[COMPANY MATCH] could not cache the directory', exc_info=True)
    return rows


def _brief(row: Dict[str, Any]) -> Dict[str, Any]:
    return {'id': row['id'], 'name': row['name'], 'slug': row['slug'],
            'ticker': row['ticker'], 'exchange': row['exchange']}


def reads_as_name(term: str) -> bool:
    """Whether a short text is plainly a company's name or listing, as typed:
    a ticker with its exchange suffix ("MSV.TO"), a bracketed listing, a name
    ending in a legal form or a mining word ("Thesis Gold", "White Hawk
    Ventures LLC"), or one capitalised word of letters that is not a topic
    ("Westgold"). Only then may the box say nothing on file answers to it:
    "gold juniors in BC" is a topic, and "uranium" is not a company. A bare
    ticker is not enough: "NFG" is New Found Gold's New York ticker, and the
    file knows it as NFGC."""
    from .company_requests import bracket_parts, ticker_listing
    text = (term or '').strip()
    if not text or '?' in text or _ASKING.match(text) or _REQUEST_LEAD.match(text):
        return False
    words = text.split()
    if len(words) > 5:
        return False
    if ticker_listing(text):
        return True
    parts = bracket_parts(text)
    if parts and parts.ticker:
        return True
    raw = [w.casefold().strip('.,') for w in words]
    if len(words) >= 2 and (raw[-1] in _LEGAL_FORMS or raw[-1] in _COMPANY_WORDS):
        return True
    if len(words) == 1:
        word = words[0]
        return bool(_ONE_WORD_NAME.match(word)) and word.casefold() not in _TOPIC_WORDS
    return False


def match(text: str, scope_company_id: Optional[int] = None) -> Dict[str, Any]:
    """{'matches': [up to five companies], 'not_covered': bool, 'closest':
    a company or None} for the text in the box. Empty for a text that is a
    question (a "?", more than six words) or too short to say anything."""
    empty = {'matches': [], 'not_covered': False, 'closest': None}
    term = ' '.join((text or '').split())
    if not term or len(term) > MAX_CHARS or '?' in term or len(term.split()) > MAX_WORDS:
        return empty
    if _ASKING.match(term) and len(term.split()) > 1:
        return empty
    key = name_key(term)
    compact = key.replace(' ', '')
    ticker_shaped = bool(_TICKER_CAPS.match(term))
    if not compact or (len(compact) < MIN_PREFIX_CHARS and not ticker_shaped):
        return empty
    # One topic word ("uranium", "Silver") starts a question more often than
    # a name: five companies that happen to begin with it are noise. In
    # capitals it is a ticker ("GOLD" is GoldMining).
    if key in _TOPIC_WORDS and not ticker_shaped:
        return empty

    digest = hashlib.sha1(term.casefold().encode('utf-8')).hexdigest()
    cache_key = f'{RESULT_KEY}:{scope_company_id or 0}:{digest}'
    try:
        hit = cache.get(cache_key)
    except Exception:  # noqa: BLE001
        hit = None
    if hit is not None:
        return hit

    rows = _directory()
    by_id = {r['id']: r for r in rows}
    by_name = {r['name'].casefold(): r for r in rows}
    picked: List[Dict[str, Any]] = []

    def take(row):
        if row and row['id'] != scope_company_id and all(p['id'] != row['id'] for p in picked):
            picked.append(row)

    from mcp_servers.rag_utils import resolve_company
    resolved, candidates = resolve_company(term)
    if resolved is not None:
        take(by_id.get(resolved.id))
    for name in candidates or []:
        take(by_name.get((name or '').casefold()))
    if ticker_shaped:
        # Every listing with this ticker (the resolver takes one only when it
        # is the only one).
        for row in rows:
            if row['ticker'] and row['ticker'].upper() == term:
                take(row)
    if len(compact) >= MIN_PREFIX_CHARS:
        starts = [r for r in rows
                  if any(k.startswith(key) for k in r['keys'])
                  or (len(compact) >= 4 and any(c.startswith(compact) for c in r['compact']))]
        # A name the text is all of first ("Aston Bay" before "Aston Bay
        # Holdings II"), then shorter names: the one being typed is nearer.
        starts.sort(key=lambda r: (key not in r['keys'], len(r['name']), r['name']))
        for row in starts:
            take(row)

    out = {'matches': [_brief(r) for r in picked[:MAX_MATCHES]], 'not_covered': False, 'closest': None}
    if not picked and resolved is None and not candidates and reads_as_name(term):
        out['not_covered'] = True
        from .company_requests import closest_on_file
        near, _how = closest_on_file(term)
        if near is not None and near.id in by_id and near.id != scope_company_id:
            out['closest'] = _brief(by_id[near.id])
    try:
        cache.set(cache_key, out, RESULT_TTL)
    except Exception:  # noqa: BLE001
        pass
    return out
