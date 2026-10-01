"""
Management and board members from a company's team pages, read by Claude.

mcp_servers/management_scraper.py finds and renders the pages; this module
asks Claude for the people on them, checks every answer against the page text,
and writes CompanyPerson rows.

The checks exist because the heuristic this replaces stored headlines and nav
labels as people. Nothing the model returns is kept unless the page supports
it:
  - the name must appear in the rendered text and look like a name;
  - a biography must start with text that is on the page (copied, not
    written), or it is dropped and the person kept;
  - a photo must be one of the page's own images and a LinkedIn link one of
    its own profile links, or they are dropped.

Saving matches people to existing rows by a folded name. People no longer on
the site are marked is_current=False, never deleted: insider_conviction reads
CompanyPerson for CEO / CFO names. A read that finds far fewer people than
the last one retires nobody, since a redesign that hides half the team from
discovery looks exactly like that.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

EXTRACTION_MODEL = getattr(settings, 'MANAGEMENT_EXTRACTION_MODEL', 'claude-sonnet-5-5')
# Server-side fallback: a classifier decline is retried on the model
# Anthropic recommends for that category instead of failing the company.
FALLBACK_BETA = 'server-side-fallback-2026-07-01'
# List prices per million tokens, for the cost line in the run summary.
PRICE_PER_MTOK = {'claude-sonnet-5-5': (2.0, 10.0)}

MAX_PEOPLE = 60
MAX_BIO_CHARS = 1500

GROUP_TO_ROLE = {
    'management': 'executive',
    'board': 'board_director',
    'advisor': 'advisor',
    'technical': 'technical_team',
}
ROLE_TO_GROUP = {v: k for k, v in GROUP_TO_ROLE.items()}

SYSTEM_PROMPT = """You read pages from a mining company's website and list the people it presents as its own management team, board of directors, advisors and technical team.

- Include only people the pages present as this company's current team. Leave out people quoted in news items, staff of other companies, consultants credited for reports, and anyone described as former or in memoriam.
- full_name: the name as written, without honorifics (Mr., Dr.) or designations. Designations such as P.Geo., CPA, MBA or PhD go in credentials.
- title: the title as the site writes it, for example "President, CEO & Director". Empty when the site gives none.
- group: "management" for officers and staff, "board" for directors who are not officers, "advisor" for advisory board members, "technical" for technical team members who are not officers.
- is_director: true for anyone who sits on the board, including an officer who is also a director. A person listed on both a management page and a board page appears once, as management with is_director true.
- biography: the site's own biography for this person, copied word for word, up to about 120 words and ending at the end of a sentence. Empty when there is none. Never write or summarize one.
- photo_url: the URL of the [image ...] marker that is this person's photo, only when it clearly belongs to them (next to their name, or its alt text names them). Otherwise empty.
- linkedin_url: the URL of the [linkedin ...] marker beside this person. Otherwise empty.
- page: the number of the page the person first appears on.

List people in the order the site shows them. When the pages list nobody, return an empty list."""

_PERSON_SCHEMA = {
    'type': 'object',
    'properties': {
        'full_name': {'type': 'string'},
        'credentials': {'type': 'string'},
        'title': {'type': 'string'},
        'group': {'type': 'string', 'enum': list(GROUP_TO_ROLE)},
        'is_director': {'type': 'boolean'},
        'biography': {'type': 'string'},
        'photo_url': {'type': 'string'},
        'linkedin_url': {'type': 'string'},
        'page': {'type': 'integer'},
    },
    'required': ['full_name', 'credentials', 'title', 'group', 'is_director',
                 'biography', 'photo_url', 'linkedin_url', 'page'],
    'additionalProperties': False,
}
OUTPUT_SCHEMA = {
    'type': 'object',
    'properties': {'people': {'type': 'array', 'items': _PERSON_SCHEMA}},
    'required': ['people'],
    'additionalProperties': False,
}


class ManagementExtractionError(Exception):
    pass


# ---------------------------------------------------------------------------
# the call
# ---------------------------------------------------------------------------

def build_prompt(company_name: str, website: str, pages) -> str:
    parts = [f'Company: {company_name}', f'Website: {website}', '', '<pages>']
    for i, page in enumerate(pages, 1):
        parts.append(f'=== Page {i}: {page.url} ===')
        parts.append(page.text)
    parts.append('</pages>')
    return '\n'.join(parts)


def call_claude(company_name: str, website: str, pages) -> Tuple[List[Dict], Dict]:
    """Ask Claude for the people. Returns (raw people, usage)."""
    import anthropic
    from .claude_validator import get_claude_client

    client = get_claude_client()
    if client is None:
        raise ManagementExtractionError('ANTHROPIC_API_KEY is not configured')

    try:
        # The installed SDK predates output_config and fallbacks, so both go
        # through extra_body; the wire format is what the API documents.
        response = client.beta.messages.create(
            model=EXTRACTION_MODEL,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=[{'role': 'user', 'content': build_prompt(company_name, website, pages)}],
            betas=[FALLBACK_BETA],
            extra_body={
                'fallbacks': 'default',
                'output_config': {
                    'effort': 'low',
                    'format': {'type': 'json_schema', 'schema': OUTPUT_SCHEMA},
                },
            },
            timeout=240,
        )
    except anthropic.RateLimitError as exc:
        raise ManagementExtractionError('Claude rate limit') from exc
    except anthropic.APIStatusError as exc:
        raise ManagementExtractionError(f'Claude API error {exc.status_code}: {exc.message}') from exc
    except anthropic.APIConnectionError as exc:
        raise ManagementExtractionError('Could not reach the Claude API') from exc

    usage = {
        'model': getattr(response, 'model', EXTRACTION_MODEL) or EXTRACTION_MODEL,
        'input_tokens': getattr(response.usage, 'input_tokens', 0) or 0,
        'output_tokens': getattr(response.usage, 'output_tokens', 0) or 0,
    }
    if response.stop_reason == 'refusal':
        raise ManagementExtractionError('Claude declined to read these pages')
    if response.stop_reason == 'max_tokens':
        raise ManagementExtractionError('The answer was cut off at max_tokens')
    text = ''.join(getattr(b, 'text', '') for b in response.content if getattr(b, 'type', '') == 'text')
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManagementExtractionError(f'Unreadable answer (stop_reason={response.stop_reason})') from exc
    people = data.get('people') if isinstance(data, dict) else None
    if not isinstance(people, list):
        raise ManagementExtractionError('The answer has no people list')
    return people, usage


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICE_PER_MTOK.get(model, PRICE_PER_MTOK['claude-sonnet-5-5'])
    return round(input_tokens * price_in / 1e6 + output_tokens * price_out / 1e6, 4)


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def _fold(text: str) -> str:
    """Accents off, lowercase, every run of non-alphanumerics one space."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', ' ', text.lower()).strip()


def name_key(name: str) -> str:
    return _fold(name)


# Words that are in no one's name but are in every headline and nav label the
# old scraper stored as one.
_NOT_NAME_WORDS = {
    'announces', 'appoints', 'appointed', 'appointment', 'team', 'management', 'board',
    'directors', 'director', 'corporate', 'read', 'bio', 'more', 'about', 'contact',
    'news', 'update', 'project', 'projects', 'advisors', 'advisory', 'company',
    'officers', 'senior', 'vice', 'president', 'chief', 'officer', 'executive', 'ceo',
    'cfo', 'resources', 'mining', 'corp', 'inc', 'ltd', 'limited', 'exploration',
    'metals', 'minerals', 'view', 'profile', 'units', 'assets', 'america', 'our',
}
_HONORIFIC = re.compile(r'^(?:mr|mrs|ms|miss|dr|prof|sir|hon)\.?\s+', re.IGNORECASE)


def clean_name(raw: str) -> str:
    name = re.sub(r'\s+', ' ', raw or '').strip().strip(',;:-–—')
    name = _HONORIFIC.sub('', name).strip()
    if name.isupper():
        # 'JOHN MCDONALD' -> 'John Mcdonald' is imperfect, 'JOHN MCDONALD' is worse.
        name = ' '.join('-'.join(part.capitalize() for part in word.split('-')) for word in name.split(' '))
    return name


# Kept upper case when an all-caps title is re-cased.
_TITLE_ACRONYMS = {'ceo', 'cfo', 'coo', 'cto', 'cio', 'vp', 'svp', 'evp', 'ir', 'esg', 'hse', 'hr',
                   'it', 'us', 'usa', 'uk', 'ehs', 'pr', 'qp', 'gm', 'avp'}
_TITLE_SMALL = {'of', 'and', 'the', 'for', 'to', 'in', 'on', 'at', 'a', 'an'}


def clean_title(raw: str) -> str:
    """Whitespace collapsed; an all-caps title ('CEO & DIRECTOR') re-cased
    ('CEO & Director') with its acronyms kept."""
    title = re.sub(r'\s+', ' ', raw or '').strip()[:200]
    if not title.isupper() or len(title) < 6:
        return title

    def word(w: str, first: bool) -> str:
        core = re.sub(r'[^A-Za-z]', '', w).lower()
        if core in _TITLE_ACRONYMS:
            return w
        if core in _TITLE_SMALL and not first:
            return w.lower()
        return '-'.join(part[:1].upper() + part[1:].lower() for part in w.split('-'))
    return ' '.join(word(w, i == 0) for i, w in enumerate(title.split(' ')))


def clean_credentials(raw: str) -> str:
    """Designations only: an honorific the model filed here ('Dr.') is dropped."""
    parts = [p.strip() for p in re.sub(r'\s+', ' ', raw or '').split(',')]
    kept = [p for p in parts if p and not re.fullmatch(r'(?i)(?:mr|mrs|ms|miss|dr|prof|sir|hon)\.?', p)]
    return ', '.join(kept)[:100]


def plausible_name(name: str) -> bool:
    words = name.split()
    if not 2 <= len(words) <= 6 or len(name) > 80:
        return False
    if re.search(r'\d|@|https?:|[|<>{}\[\]]', name):
        return False
    folded = set(_fold(name).split())
    if folded & _NOT_NAME_WORDS:
        return False
    return all(re.search(r'[^\W\d_]', w) for w in words)


def _match_url(url: str, allowed: set) -> str:
    """The page's own URL for `url`: exact, else the one image or profile
    with the same final path segment. '' when neither."""
    url = (url or '').strip()
    if not url:
        return ''
    if url in allowed:
        return url
    tail = url.split('?')[0].rstrip('/').rsplit('/', 1)[-1]
    if not tail:
        return ''
    hits = [a for a in allowed if a.split('?')[0].rstrip('/').rsplit('/', 1)[-1] == tail]
    return hits[0] if len(hits) == 1 else ''


def _grounded_bio(bio: str, folded_pages: str) -> str:
    bio = re.sub(r'\s+', ' ', bio or '').strip()
    if len(bio) < 40:
        return ''
    folded = _fold(bio)
    # The start must be on the page word for word; the model may stop early
    # or at a sentence end, so the whole thing need not be.
    probe = folded[:80]
    if probe not in folded_pages:
        return ''
    if len(bio) > MAX_BIO_CHARS:
        cut = bio[:MAX_BIO_CHARS]
        end = max(cut.rfind('. '), cut.rfind('.”'))
        bio = cut[:end + 1] if end > 200 else cut.rstrip() + '…'
    return bio


def clean_people(raw_people: List[Dict], pages) -> Tuple[List[Dict], List[str]]:
    """
    Keep what the pages support, merge duplicates. Returns (people, dropped),
    `dropped` naming what was refused and why, for the log.
    """
    folded_pages = _fold('\n'.join(p.text for p in pages))
    images = set().union(*(p.images for p in pages)) if pages else set()
    linkedin = set().union(*(p.linkedin for p in pages)) if pages else set()
    by_key: Dict[str, Dict] = {}
    order: List[str] = []
    dropped: List[str] = []

    for raw in raw_people[:MAX_PEOPLE * 2]:
        if not isinstance(raw, dict):
            continue
        name = clean_name(str(raw.get('full_name') or ''))
        key = name_key(name)
        if not name or not plausible_name(name):
            dropped.append(f'{name!r}: not a name')
            continue
        if key not in folded_pages:
            dropped.append(f'{name!r}: not on the page')
            continue
        group = raw.get('group') if raw.get('group') in GROUP_TO_ROLE else 'management'
        page_no = raw.get('page') if isinstance(raw.get('page'), int) else 1
        page_url = pages[page_no - 1].url if pages and 1 <= page_no <= len(pages) else (pages[0].url if pages else '')
        title = clean_title(str(raw.get('title') or ''))
        if name_key(title) == key:
            title = ''
        person = {
            'full_name': name[:200],
            'credentials': clean_credentials(str(raw.get('credentials') or '')),
            'title': title,
            'group': group,
            'is_director': bool(raw.get('is_director')) or group == 'board',
            'biography': _grounded_bio(str(raw.get('biography') or ''), folded_pages),
            'photo_url': _match_url(str(raw.get('photo_url') or ''), images),
            'linkedin_url': _match_url(str(raw.get('linkedin_url') or ''), linkedin),
            'source_url': page_url[:1000],
        }
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = person
            order.append(key)
            continue
        # Listed twice (a management page and a board page): one person.
        if existing['group'] != 'management' and person['group'] == 'management':
            existing['group'] = 'management'
        existing['is_director'] = existing['is_director'] or person['is_director']
        if len(person['title']) > len(existing['title']):
            existing['title'] = person['title']
        if len(person['biography']) > len(existing['biography']):
            existing['biography'] = person['biography']
        for f in ('credentials', 'photo_url', 'linkedin_url'):
            existing[f] = existing[f] or person[f]

    return [by_key[k] for k in order][:MAX_PEOPLE], dropped


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------

# A read finding fewer than this share of the people currently shown retires
# nobody, when at least SUSPICIOUS_MIN_PREVIOUS were shown. Held once only:
# the next read of the same page text confirms the smaller team
# (refresh_company passes allow_drop), since a team that really halved
# would otherwise be held, and re-read with Claude, forever.
SUSPICIOUS_SHARE = 0.5
SUSPICIOUS_MIN_PREVIOUS = 4


def is_suspicious_drop(previous: int, found: int) -> bool:
    return previous >= SUSPICIOUS_MIN_PREVIOUS and found < previous * SUSPICIOUS_SHARE


def apply_people(company, people: List[Dict], seen_at=None, allow_drop: bool = False) -> Dict:
    """
    Write `people` (from clean_people) as the company's current team.
    Returns counts: created, updated, retired, held (True when a suspicious
    drop kept the previous team current) and first_read. allow_drop: the
    drop was held before and the page has not changed since; accept it.
    """
    from .models import CompanyPerson

    seen_at = seen_at or timezone.now()
    # first_read: no verified team to compare with, so every person counts as
    # created and the counts say nothing about a change.
    stats = {'created': 0, 'updated': 0, 'retired': 0, 'held': False, 'first_read': False}
    with transaction.atomic():
        existing = list(CompanyPerson.objects.select_for_update().filter(company=company))
        # Verified rows win a name clash with a legacy row of the same name.
        by_key: Dict[str, CompanyPerson] = {}
        for row in sorted(existing, key=lambda r: r.last_seen_at is not None):
            by_key[name_key(row.full_name)] = row
        previous_shown = sum(1 for r in existing if r.is_current and r.last_seen_at)
        stats['first_read'] = previous_shown == 0

        matched = set()
        for position, person in enumerate(people):
            row = by_key.get(name_key(person['full_name']))
            created = row is None
            if created:
                row = CompanyPerson(company=company, extracted_at=seen_at)
            row.full_name = person['full_name']
            row.role_type = GROUP_TO_ROLE[person['group']]
            row.title = person['title']
            row.credentials = person['credentials']
            row.is_director = person['is_director']
            row.biography = person['biography']
            row.photo_url = person['photo_url']
            row.linkedin_url = person['linkedin_url']
            row.source_url = person['source_url']
            row.display_order = position
            row.is_current = True
            row.last_seen_at = seen_at
            row.last_verified_at = seen_at
            row.extraction_confidence = 1.0
            row.save()
            matched.add(row.pk)
            stats['created' if created else 'updated'] += 1

        stale = [r for r in existing if r.pk not in matched and r.is_current]
        if not allow_drop and is_suspicious_drop(previous_shown, len(people)):
            # Retire only the legacy rows; the verified team stays as it was.
            stale = [r for r in stale if r.last_seen_at is None]
            stats['held'] = True
        if stale:
            CompanyPerson.objects.filter(pk__in=[r.pk for r in stale]).update(is_current=False)
            stats['retired'] = sum(1 for r in stale if r.last_seen_at is not None)
    return stats


def mark_seen(company, seen_at=None) -> int:
    """The site is unchanged: everyone shown is still there."""
    from .models import CompanyPerson
    return CompanyPerson.displayed(company.id).update(last_seen_at=seen_at or timezone.now())


def group_of(person) -> str:
    return ROLE_TO_GROUP.get(person.role_type, 'management')
