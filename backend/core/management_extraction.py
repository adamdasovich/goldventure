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

Saving matches people to existing rows by a folded name. A person counts as
gone only on evidence: the page they were listed on was read and they were
not on it (and not past the point a long page was cut), or no read has seen
them for STALE_DAYS. A page that failed to load is evidence of nothing.

A change to who is on the team, someone new or someone gone, is applied only
when two reads in a row show it: the first records it as pending (status
'held'), and the read after, a couple of days later and with a Claude call
even if the text is unchanged, applies whatever part of it it shows again. A
model that skips a director once, or a partial page load, then costs a
second look instead of a retirement. Gone people are retired (is_current=
False, never deleted: insider_conviction reads CompanyPerson for CEO / CFO
names). An admin's edits to a person are kept: such a row is admin_locked,
and a read neither rewrites it nor retires it.
"""

from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from datetime import timedelta
from typing import Dict, List, Tuple

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

EXTRACTION_MODEL = getattr(settings, 'MANAGEMENT_EXTRACTION_MODEL', 'claude-sonnet-5-5')
# The page-text memo's salt (core.tasks_management): an answer stored under
# another model or older rules is not reused for unchanged text. Change the
# date when SYSTEM_PROMPT or clean_people changes what a page yields.
EXTRACTION_VERSION = f'{EXTRACTION_MODEL}|2026-10-03.3'
# Server-side fallback: a classifier decline is retried on the model
# Anthropic recommends for that category instead of failing the company.
FALLBACK_BETA = 'server-side-fallback-2026-07-01'
# List prices per million tokens, for the cost line in the run summary.
PRICE_PER_MTOK = {'claude-sonnet-5-5': (2.0, 10.0)}
# Measured over 12 companies on 2026-09-30, for dry-run estimates only: input
# tokens per rendered character, prompt overhead, and output per input token.
TOKENS_PER_CHAR = 0.27
PROMPT_OVERHEAD_TOKENS = 900
OUTPUT_PER_INPUT = 0.35

MAX_PEOPLE = 60
MAX_BIO_CHARS = 1500
# Our own retries (the SDK's are off, see call_claude), on what the SDK's own
# policy retries: connection errors and timeouts, 408, 409, 429 and every 5xx
# (529 overloaded included), unless the API says x-should-retry: false.
API_ATTEMPTS = 3
API_RETRY_SLEEP_S = (4, 12)
RETRYABLE_STATUS = (408, 409, 429)
MAX_TOKENS = 16000
# One attempt's limit. A non-streaming answer arrives whole: MAX_TOKENS at the
# ~70 tokens a second measured on 2026-10-01 takes ~230 s. An attempt that
# runs this long is a long answer still being written, or a stall: either
# way the brief question is the way to a team.
API_TIMEOUT_S = 360
# The shortest attempt worth starting before a deadline; with less, a long
# team page's answer would be cut off and billed for nothing.
MIN_ATTEMPT_S = 60
# Every attempt of one read, full and brief, ends within this; with the
# crawl it keeps a read inside core.tasks_management.READ_LOCK_S.
CALL_BUDGET_S = 720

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
    """deterministic: the same pages would fail the same way (cut off, a
    decline, an unreadable answer), so the next visit need not ask again
    unless the page text changed. usage: tokens billed for the failed call.
    out_of_time: no attempt (or no further attempt) fits before the
    caller's deadline; nothing was answered, and nothing should be recorded
    (usage may still hold what an earlier call in the same read billed)."""

    def __init__(self, message: str, usage: Dict = None, deterministic: bool = False,
                 out_of_time: bool = False):
        super().__init__(message)
        self.usage = usage
        self.deterministic = deterministic
        self.out_of_time = out_of_time
        # The full answer did not come back whole (cut off at max_tokens, or
        # still being written when a full-length attempt timed out) before
        # this one failed: the team is too large to answer with bios (set by
        # call_claude).
        self.cut_off = False


# ---------------------------------------------------------------------------
# the call
# ---------------------------------------------------------------------------

# Asked when the full answer did not fit max_tokens: bios are most of the
# output (~590 tokens a person with them, a fraction of that without).
BRIEF_NOTE = ('These pages list too many people to answer with biographies: leave biography '
              'empty ("") for everyone.')


def build_prompt(company_name: str, website: str, pages, brief: bool = False) -> str:
    parts = [f'Company: {company_name}', f'Website: {website}', '', '<pages>']
    for i, page in enumerate(pages, 1):
        parts.append(f'=== Page {i}: {page.url} ===')
        parts.append(page.text)
    parts.append('</pages>')
    if brief:
        parts += ['', BRIEF_NOTE]
    return '\n'.join(parts)


def _add_usage(first: Dict, second: Dict) -> Dict:
    if not first:
        return second
    if not second:
        return first
    return dict(second, input_tokens=first['input_tokens'] + second['input_tokens'],
                output_tokens=first['output_tokens'] + second['output_tokens'])


def _soft_time_limit_in(exc: BaseException):
    """The Celery soft time limit, when it is what the SDK wrapped."""
    from celery.exceptions import SoftTimeLimitExceeded
    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, SoftTimeLimitExceeded):
            return exc
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return None


def _retryable(exc) -> bool:
    import anthropic
    if isinstance(exc, anthropic.APIConnectionError):
        return True
    if not isinstance(exc, anthropic.APIStatusError):
        return False
    try:
        should = (exc.response.headers.get('x-should-retry') or '').lower()
    except Exception:
        should = ''
    if should in ('true', 'false'):
        return should == 'true'
    return exc.status_code in RETRYABLE_STATUS or exc.status_code >= 500


class _TooLong(ManagementExtractionError):
    """The full answer did not come back whole: cut off at max_tokens, or
    still being written when a full-length attempt timed out (reason
    'max_tokens' or 'timeout')."""

    def __init__(self, message: str, usage: Dict = None, reason: str = 'max_tokens'):
        super().__init__(message, usage, deterministic=reason == 'max_tokens')
        self.reason = reason


def call_claude(company_name: str, website: str, pages, deadline: float = None,
                brief: bool = False) -> Tuple[List[Dict], Dict]:
    """Ask Claude for the people. Returns (raw people, usage).

    deadline: a time.monotonic() by which every attempt must have ended (the
    task's soft limit, less a margin). An attempt gets the time left, up to
    API_TIMEOUT_S, and none starts with less than MIN_ATTEMPT_S. Whatever the
    deadline, every attempt of the read ends within CALL_BUDGET_S of its
    start: a read that runs out of that budget fails (and backs off); one
    that runs out of the deadline is out_of_time (deferred).

    A full answer that does not come back whole (cut off at max_tokens, or a
    full-length attempt that timed out) is asked once more without
    biographies: usage then covers both calls and has 'brief' True and
    'brief_reason' ('max_tokens' or 'timeout'). If that second call fails,
    its error has cut_off True and the usage of both.
    brief=True asks without biographies from the start (a team whose last
    full answer was cut off). A brief answer's people all have an empty
    biography."""
    from .claude_validator import get_claude_client

    client = get_claude_client()
    if client is None:
        raise ManagementExtractionError('ANTHROPIC_API_KEY is not configured')
    # The SDK retries by catching Exception, which swallows Celery's
    # SoftTimeLimitExceeded and re-sends (and re-bills) past the task's soft
    # limit. Retries are done here instead, and the limit is re-raised.
    client = client.with_options(max_retries=0)
    budget = time.monotonic() + CALL_BUDGET_S
    if brief:
        return _ask(client, company_name, website, pages, budget, deadline, brief=True)
    try:
        return _ask(client, company_name, website, pages, budget, deadline, brief=False)
    except _TooLong as exc:
        # A large team: the same text would be cut off or time out every
        # time, so ask for the people without their bios rather than for
        # nothing.
        first, reason = exc.usage, exc.reason
    try:
        people, usage = _ask(client, company_name, website, pages, budget, deadline, brief=True)
    except ManagementExtractionError as exc:
        exc.usage = _add_usage(first, exc.usage)
        exc.cut_off = True
        raise
    return people, dict(_add_usage(first, usage), brief=True, brief_reason=reason)


def _ask(client, company_name: str, website: str, pages, budget: float, deadline, brief: bool):
    import anthropic

    response = None
    for attempt in range(API_ATTEMPTS):
        now = time.monotonic()
        timeout = min(API_TIMEOUT_S, budget - now, (deadline - now) if deadline is not None else API_TIMEOUT_S)
        if timeout < MIN_ATTEMPT_S:
            if deadline is not None and deadline - now < MIN_ATTEMPT_S:
                raise ManagementExtractionError('out of time for a Claude call', out_of_time=True)
            # The attempts spent the read's whole Claude budget: a failure
            # to back off from, not a deferral to the next run.
            raise ManagementExtractionError('Claude did not answer within the read budget')
        try:
            # The installed SDK predates output_config and fallbacks, so both
            # go through extra_body; the wire format is what the API documents.
            response = client.beta.messages.create(
                model=EXTRACTION_MODEL,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[{'role': 'user', 'content': build_prompt(company_name, website, pages, brief)}],
                betas=[FALLBACK_BETA],
                extra_body={
                    'fallbacks': 'default',
                    'output_config': {
                        'effort': 'low',
                        'format': {'type': 'json_schema', 'schema': OUTPUT_SCHEMA},
                    },
                },
                timeout=timeout,
            )
            break
        except anthropic.APIError as exc:
            limit = _soft_time_limit_in(exc)
            if limit is not None:
                raise limit
            if isinstance(exc, anthropic.APITimeoutError) and not brief and timeout >= API_TIMEOUT_S:
                # A full-length attempt went by with no answer: most likely a
                # long one still being written, which the same call would
                # time out on again. The brief one is a fraction of it.
                raise _TooLong('timed out waiting for the full answer', reason='timeout') from exc
            status = getattr(exc, 'status_code', None)
            from claude_integration import billing
            if billing.notice('management_extraction', exc):
                raise ManagementExtractionError('The Anthropic account is out of credit') from exc
            if not _retryable(exc):
                raise ManagementExtractionError(
                    f'Claude API error {status}: {getattr(exc, "message", exc)}') from exc
            if attempt + 1 >= API_ATTEMPTS:
                if isinstance(exc, anthropic.APIConnectionError):
                    raise ManagementExtractionError('Could not reach the Claude API') from exc
                if status == 429:
                    raise ManagementExtractionError('Claude rate limit') from exc
                if status == 529:
                    raise ManagementExtractionError('Claude API overloaded') from exc
                raise ManagementExtractionError(f'Claude API error {status}') from exc
            time.sleep(API_RETRY_SLEEP_S[min(attempt, len(API_RETRY_SLEEP_S) - 1)])

    usage = {
        'model': getattr(response, 'model', EXTRACTION_MODEL) or EXTRACTION_MODEL,
        'input_tokens': getattr(response.usage, 'input_tokens', 0) or 0,
        'output_tokens': getattr(response.usage, 'output_tokens', 0) or 0,
    }
    if response.stop_reason == 'refusal':
        raise ManagementExtractionError('Claude declined to read these pages', usage, deterministic=True)
    if response.stop_reason == 'max_tokens':
        if brief:
            raise ManagementExtractionError('The answer was cut off at max_tokens, also without biographies',
                                            usage, deterministic=True)
        raise _TooLong('The answer was cut off at max_tokens', usage)
    text = ''.join(getattr(b, 'text', '') for b in response.content if getattr(b, 'type', '') == 'text')
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManagementExtractionError(f'Unreadable answer (stop_reason={response.stop_reason})',
                                        usage, deterministic=True) from exc
    people = data.get('people') if isinstance(data, dict) else None
    if not isinstance(people, list):
        raise ManagementExtractionError('The answer has no people list', usage, deterministic=True)
    if brief:
        usage['brief'] = True
        for person in people:
            if isinstance(person, dict):
                person['biography'] = ''
    return people, usage


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICE_PER_MTOK.get(model, PRICE_PER_MTOK['claude-sonnet-5-5'])
    return round(input_tokens * price_in / 1e6 + output_tokens * price_out / 1e6, 4)


def estimate_usage(pages) -> Dict:
    """What a call on these pages would cost, without making it (dry runs)."""
    chars = sum(len(p.text) for p in pages)
    input_tokens = int(chars * TOKENS_PER_CHAR) + PROMPT_OVERHEAD_TOKENS
    output_tokens = int(input_tokens * OUTPUT_PER_INPUT)
    return {'model': EXTRACTION_MODEL, 'input_tokens': input_tokens, 'output_tokens': output_tokens,
            'estimated': True}


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def _fold(text: str, digits: bool = False) -> str:
    """Accents off, lowercase, every run of non-letters one space. Digits
    are out too unless `digits`: no name has one, and a footnote mark
    ('Smith¹', which NFKD makes 'Smith1') must not glue to the name; a bio
    keeps them ('over 35 years' is not 'over 30'). Letters of any script
    survive: a Chinese or Cyrillic name folds to itself, not to ''."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[\W_]+' if digits else r'[\W\d_]+', ' ', text.lower()).split())


def name_key(name: str) -> str:
    return _fold(name)


# Words that are in no one's name but are in every headline and nav label the
# old scraper stored as one. Real surnames (Read, More, Senior) are not here.
_NOT_NAME_WORDS = {
    'announces', 'appoints', 'appointed', 'appointment', 'team', 'management', 'board',
    'directors', 'corporate', 'bio', 'about', 'contact', 'news', 'update', 'project',
    'projects', 'advisors', 'advisory', 'company', 'officers', 'resources', 'mining', 'corp',
    'inc', 'ltd', 'limited', 'exploration', 'metals', 'minerals', 'profile', 'units',
    'assets', 'america', 'our',
}
# Title words: a "name" made of nothing else is a cut-off title ("Senior
# Vice", "Chief Executive").
_TITLE_WORDS = {
    'senior', 'vice', 'president', 'chief', 'officer', 'executive', 'ceo', 'cfo', 'coo',
    'director', 'chair', 'chairman', 'chairwoman', 'secretary', 'manager', 'general',
    'financial', 'operating', 'technical', 'independent', 'lead', 'and', 'of', 'the',
}
# Interface phrases, not names.
_UI_PHRASES = {'read more', 'learn more', 'view bio', 'read bio', 'full bio', 'show more',
               'view profile', 'see more', 'more info'}
# Honorifics only: 'Hon' with no period is a given name (Hon Kwok Lee).
_HONORIFIC = re.compile(r'^(?:(?:mr|mrs|ms|miss|dr|prof|sir)\.?|hon\.|the\s+hon(?:ourable|orable)?\.?)\s+',
                        re.IGNORECASE)
MAX_NAME_WORDS = 8
# Scripts written without spaces between words (Han, kana, Hangul, Thai):
# a name there is one token ('王建国'), and it runs into the text beside it.
_UNSPACED = re.compile(r'[\u0e00-\u0e7f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]')
# Tokens in such a script that are headings, not names ('董事会', the board;
# '管理团队', the management team). In Han and kana a label word anywhere in a
# token makes it a heading (no name holds 董事 or 经理). In Hangul only the
# whole token, or one ending in a word no name ends in, does: '이사랑',
# '이경영' and '임원식' are people.
_HAN_LABELS = ('董事', '管理', '团队', '團隊', '委员', '委員', '公司', '简介', '簡介', '成员', '成員', '领导', '領導',
               '高管', '经理', '經理', '总裁', '總裁', '主席', '监事', '監事', '部门', '部門', '顾问', '顧問',
               '技术', '技術', '理事', '取締役', '役員', '会社', '経営')
_HANGUL = re.compile(r'[\uac00-\ud7af]')
_HANGUL_LABELS = {'이사', '경영', '임원', '위원', '대표', '고문', '감사'}
_HANGUL_LABEL_ENDS = ('이사회', '경영진', '임원진', '위원회', '이사진', '대표이사', '사외이사', '이사장')


def _is_label(word: str) -> bool:
    if _HANGUL.search(word):
        return word in _HANGUL_LABELS or word.endswith(_HANGUL_LABEL_ENDS)
    return any(label in word for label in _HAN_LABELS)


_ROMAN = {'ii', 'iii', 'iv'}


def _recase(text: str, acronyms=frozenset(), small=frozenset()) -> str:
    """An all-caps string re-cased one run of letters at a time, so every
    separator starts a word: 'JOHN (JACK) O'NEIL' -> "John (Jack) O'Neil",
    'PRESIDENT/CEO' -> 'President/CEO'. Acronyms stay upper, small words
    after the first go lower, and a single letter (an initial: 'J.R.') stays."""
    first = [True]

    def word(m) -> str:
        w = m.group(0)
        low = w.lower()
        at_start, first[0] = first[0], False
        if low in acronyms or low in _ROMAN:
            return w.upper()
        if low in small and not at_start:
            return low
        if len(w) == 1:
            return w
        return w[0].upper() + w[1:].lower()
    return re.sub(r'[^\W\d_]+', word, text)


def clean_name(raw: str) -> str:
    name = re.sub(r'\s+', ' ', raw or '').strip().strip(',;:-–—')
    name = _HONORIFIC.sub('', name).strip()
    if name.isupper():
        # 'JOHN MCDONALD' -> 'John Mcdonald' is imperfect, 'JOHN MCDONALD' is worse.
        name = _recase(name)
    return name


# Kept upper case when an all-caps title is re-cased.
_TITLE_ACRONYMS = {'ceo', 'cfo', 'coo', 'cto', 'cio', 'vp', 'svp', 'evp', 'ir', 'esg', 'hse', 'hr',
                   'it', 'us', 'usa', 'uk', 'ehs', 'pr', 'qp', 'gm', 'avp'}
_TITLE_SMALL = {'of', 'and', 'the', 'for', 'to', 'in', 'on', 'at', 'a', 'an',
                'de', 'des', 'du', 'la', 'le', 'les', 'et', 'd', 'l', 'au', 'aux', 'en'}


def clean_title(raw: str) -> str:
    """Whitespace collapsed; an all-caps title ('PRESIDENT/CEO & DIRECTOR')
    re-cased ('President/CEO & Director') with its acronyms kept."""
    title = re.sub(r'\s+', ' ', raw or '').strip()[:200]
    if not title.isupper() or len(title) < 6:
        return title
    return _recase(title, _TITLE_ACRONYMS, _TITLE_SMALL)


def clean_credentials(raw: str) -> str:
    """Designations only: an honorific the model filed here ('Dr.') is dropped."""
    parts = [p.strip() for p in re.sub(r'\s+', ' ', raw or '').split(',')]
    kept = [p for p in parts if p and not re.fullmatch(r'(?i)(?:mr|mrs|ms|miss|dr|prof|sir|hon)\.?', p)]
    return ', '.join(kept)[:100]


def plausible_name(name: str) -> bool:
    words = name.split()
    if not words or len(words) > MAX_NAME_WORDS or len(name) > 100:
        return False
    if len(words) == 1:
        # One token is a name only in a script written without spaces
        # ('王建国'), and not a heading there. In a spaced script it is a
        # heading, a placeholder or a firm ('Vacancy', 'Treasurer', 'KPMG')
        # far more often than a mononym.
        word = words[0]
        if not _UNSPACED.search(word) or len(word) < 2 or _is_label(word):
            return False
    if re.search(r'\d|@|https?:|[|<>{}\[\]：；，、。]', name):
        return False
    key = _fold(name)
    if len(key.replace(' ', '')) < 2 or key in _UI_PHRASES:
        return False
    folded = set(key.split())
    if folded & _NOT_NAME_WORDS or folded <= _TITLE_WORDS:
        return False
    return all(re.search(r'[^\W\d_]', w) for w in words)


# A nickname, a title or a note in brackets or quotes beside a name: 'John
# (Jack) Smith', "James 'Jim' Smith", 'Jane Doe (Chair)'. A single quote only
# with a space outside it (O'Neil and D'Arcy are names).
_NICKNAME = re.compile(r"[(“«][^()“”«»\n]{1,25}[)”»]|\"[^\"\n]{1,25}\"|(?<=\s)['‘][^'‘’\n]{1,25}['’](?=\s|$)")


def _plain(text: str) -> str:
    """Folded without nicknames and one-letter words (initials): 'John
    (Jack) A. Smith' is 'john smith'. An apostrophe inside a word is no
    separator, so "Patrick O'Brien" is 'patrick obrien', not 'patrick brien'
    ('Gary Connor' is not "Gary O'Connor")."""
    text = re.sub(r"(?<=\w)['’](?=\w)", '', _NICKNAME.sub(' ', text or ''))
    return ' '.join(w for w in _fold(text).split() if len(w) > 1)


# Separators of a list of names, which no name spans ('John Smith | Mary
# Jones' holds neither 'John Jones' nor 'Smith Mary'). A slash only with a
# space beside it: 'A/L' and 'S/O' are in names. Not a line break: a card's
# first and last name in two spans render as two lines. The two marks are one
# character each, so no word of two letters or more can be one.
_LIST_BREAK = re.compile(r'\s*[|•;]\s*|\s+[/·]\s+|[/·]\s+|\s+[/·]')
_BREAK = ' \x01 '
_SIDES = ' \x00 '


def names_text(raw: str) -> str:
    """Page text to look names up in with _on_page: folded, and again
    without nicknames and initials, the two joined by a mark no name spans,
    and each list item kept apart the same way."""
    parts = _LIST_BREAK.split(raw or '')
    return (_BREAK.join(_fold(p) for p in parts) + _SIDES + _BREAK.join(_plain(p) for p in parts))


def _on_page(name: str, text: str) -> bool:
    """The name is in `text` (from names_text) as whole words: as written,
    surname-first ('SMITH, John' in a board table), with or without a
    nickname and initials on either side ('John (Jack) A. Smith' on the page
    for 'John Smith', and the reverse), and with one word of two letters or
    more between first and last name that the model left out ('Mark Smith'
    for 'Mark Timothy Smith'). A name in a script written without spaces is
    found inside a run of it ('王建国先生'), one written in both ('Ming Li
    (李明)') by either part. Both sides are folded the same way, then
    recomposed to compare such a name, so Hangul matches whole syllables.
    A known limit: the fold drops a kana dakuten and a Thai tone mark."""
    name = unicodedata.normalize('NFC', name)
    if _UNSPACED.search(name):
        runs = re.findall(f'(?:{_UNSPACED.pattern})+', name)
        parts = [name] + (runs if re.search(r'[A-Za-z]', name) else [])
        recomposed = unicodedata.normalize('NFC', text)
        for part in parts:
            form = unicodedata.normalize('NFC', _fold(part))
            if len(form.replace(' ', '')) >= 2 and (form in recomposed or form.replace(' ', '') in recomposed):
                return True
        name = _UNSPACED.sub(' ', name)
    padded = f' {text} '
    for words in {tuple(_fold(name).split()), tuple(_plain(name).split())}:
        if len(words) < 2:
            continue
        first, last = re.escape(words[0]), re.escape(words[-1])
        if f" {' '.join(words)} " in padded or f" {' '.join(words[-1:] + words[:-1])} " in padded:
            return True
        if len(words) == 2 and re.search(rf" {first}(?: \S{{2,}})? {last} ", padded):
            return True
    return False


def _listed(row, text: str) -> bool:
    """The row's person is named in `text` (from names_text): as shown, or
    as the site last spelled them before an admin corrected it."""
    return _on_page(row.full_name, text) or bool(row.read_name_key and _on_page(row.read_name_key, text))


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


# A period after these never ends a sentence: a title before a name ('Mr.
# Smith', 'Mt. Polley'), or a word always followed by more ('No. 5', 'Jan.
# 2010'). After 'Ltd.', 'Inc.', 'MBA.' or 'P.Geo.' a capital starts the next
# sentence ('...joined Acme Ltd. He later...'); a lower-case word does not.
_NEVER_ENDS = {
    'mr', 'mrs', 'ms', 'dr', 'prof', 'hon', 'st', 'mt', 'ft', 'gen', 'gov', 'rev', 'sen', 'rep', 'mme',
    'mlle', 'me', 'no', 'nos', 'vs', 'approx', 'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep',
    'sept', 'oct', 'nov', 'dec',
}


def _sentence_end(text: str) -> int:
    """Where the last whole sentence in `text` ends (after its closing
    quote or bracket, if any); -1 when there is none."""
    best = -1
    # A closing quote or bracket after the stop is the sentence's, a French
    # one after a space too ('... des mines. »').
    for m in re.finditer(r'[.!?](?: ?[”"’»)\]])*(?=\s)', text):
        after = text[m.end():].lstrip().lstrip('“"‘«([')
        if after[:1].isalpha() and not after[:1].isupper():
            continue  # 'Acme Inc. of Vancouver': mid-sentence
        if text[m.start()] == '.':
            word = re.search(r'(\S+)$', text[:m.start()])
            word = word.group(1).lstrip('(“"‘«[').lower() if word else ''
            # A listed word ('Mr.'), or initials: 'John A.', 'J.R.', 'U.S.'
            if word in _NEVER_ENDS or re.fullmatch(r'(?:[^\W\d_]\.)*[^\W\d_]', word):
                continue
        best = m.end()
    return best


# A footnote mark glued to a word ('Smith¹', which NFKD makes 'Smith1'; '(1)'
# after a word) is not part of the text the model copies.
_FOOTNOTE = re.compile(r'(?<=[^\W\d_])\d{1,2}\b|\(\d{1,2}\)')


def bio_fold(text: str) -> str:
    """The fold a bio is checked against the page in: digits kept ('over 35
    years' is not 'over 30'), footnote marks out."""
    return _fold(_FOOTNOTE.sub(' ', unicodedata.normalize('NFKD', text or '')), digits=True)


def _grounded_bio(bio: str, folded_pages: str) -> str:
    bio = re.sub(r'\s+', ' ', bio or '').strip()
    if len(bio) < 40:
        return ''
    folded = bio_fold(bio)
    # The start must be on the page word for word; the model may stop early
    # or at a sentence end, so the whole thing need not be.
    probe = folded[:80]
    if probe not in folded_pages:
        return ''
    if len(bio) > MAX_BIO_CHARS:
        cut = bio[:MAX_BIO_CHARS]
        end = _sentence_end(cut)
        bio = cut[:end] if end > 200 else cut.rstrip() + '…'
    return bio


# An officer's title: kept over a longer board or technical-page title when
# the same person is listed twice ('President & CEO' over 'Non-Independent
# Director'), since it is the one that says what they run.
_OFFICER_TITLE = re.compile(
    r'\b(?:ceo|cfo|coo|cto|c\.e\.o|c\.f\.o|chief|president|vice[\s-]+president|vp|'
    r'corporate\s+secretary|treasurer|general\s+manager|pr[ée]sidente?|chef\s+de\s+la\s+direction|'
    r'chef\s+des\s+finances|chef\s+de\s+l[\'’]exploitation|directeur\s+g[ée]n[ée]ral|'
    r'directrice\s+g[ée]n[ée]rale|secr[ée]taire\s+(?:corporati(?:f|ve)|g[ée]n[ée]rale?)|'
    r'tr[ée]sori(?:er|[èe]re))\b',
    re.IGNORECASE,
)


def _better_title(current: str, candidate: str) -> str:
    cur_officer = bool(_OFFICER_TITLE.search(current or ''))
    new_officer = bool(_OFFICER_TITLE.search(candidate or ''))
    if cur_officer != new_officer:
        return current if cur_officer else candidate
    return candidate if len(candidate or '') > len(current or '') else current


def clean_people(raw_people: List[Dict], pages) -> Tuple[List[Dict], List[str]]:
    """
    Keep what the pages support, merge duplicates. Returns (people, dropped),
    `dropped` naming what was refused and why, for the log.
    """
    folded_pages = bio_fold('\n'.join(p.text for p in pages))
    names = names_text('\n'.join(p.text for p in pages))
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
        if not _on_page(name, names):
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
            existing['source_url'] = person['source_url']
        existing['is_director'] = existing['is_director'] or person['is_director']
        existing['title'] = _better_title(existing['title'], person['title'])
        if len(person['biography']) > len(existing['biography']):
            existing['biography'] = person['biography']
        for f in ('credentials', 'photo_url', 'linkedin_url'):
            existing[f] = existing[f] or person[f]

    return [by_key[k] for k in order][:MAX_PEOPLE], dropped


# ---------------------------------------------------------------------------
# saving
# ---------------------------------------------------------------------------

# A verified person whose page has not been read (moved, renamed, or failing)
# counts as gone once no read has seen them for this long.
STALE_DAYS = 75

EMPTY_CHANGE = {'add': [], 'remove': []}


def row_key(row) -> str:
    """The name a row is matched by: as the site last spelled it, so an
    admin's correction of full_name does not make the person new."""
    return _fold(row.read_name_key) if row.read_name_key else name_key(row.full_name)


def apply_people(company, people: List[Dict], seen_at=None, pages_read=None, pending=None,
                 beyond_cut=None, keep_bios: bool = False, read_text: str = '') -> Dict:
    """
    Write `people` (from clean_people) as the company's current team.

    Updates to people already shown apply at once. Someone new, and someone
    gone, apply only when the previous read showed the same: `pending` is that
    read's unconfirmed change, and the return value's `pending` is this one's,
    for refresh_company to store and pass back. A first read (nobody shown
    yet) applies everyone at once.

    pages_read: page_keys of the pages this read covered. A shown person
    missing from `people` is gone only when their own page is among them, or
    when no read has seen them for STALE_DAYS; None makes everyone missing
    gone.
    pending: {'add': [name keys], 'remove': [name keys]}.
    beyond_cut: page_key -> folded text past MAX_PAGE_CHARS on a page cut
    short (names_text of it). Someone named there was never sent to Claude:
    still listed.
    read_text: names_text of what the pages read held that Claude was not
    sent (past a cut, or a page over the size budget). A shown person whose
    page was not read this time (their row points at a URL the site no
    longer serves the page at) is still listed when their name is there.
    Text Claude read is not passed: its answer decides who is on it.
    keep_bios: the read asked for no biographies (a team too large to answer
    with them); a verified person's bio on record is kept, not emptied. An
    onboarding row's bio was never checked against the page: it is emptied.

    A read that names nobody retires nobody, the onboarding heuristic's
    legacy rows included (they are a fallback for the insider conviction
    score); a read that names a team retires those at once.

    Returns counts: created, updated, retired, first_read; held (some change
    awaits the next read); pending (the name keys of that change) and
    confirmed (the pending names this read applied).
    """
    from mcp_servers.management_scraper import page_key

    from .models import CompanyPerson

    seen_at = seen_at or timezone.now()
    stale_before = seen_at - timedelta(days=STALE_DAYS)
    pending = pending or EMPTY_CHANGE
    pend_add, pend_remove = set(pending.get('add') or []), set(pending.get('remove') or [])
    stats = {'created': 0, 'updated': 0, 'retired': 0, 'first_read': False, 'held': False,
             'pending': dict(EMPTY_CHANGE), 'confirmed': dict(EMPTY_CHANGE)}
    with transaction.atomic():
        # of=self: the model's ordering joins companies, and a bare FOR UPDATE
        # would lock the company row for the whole write too.
        existing = list(CompanyPerson.objects.select_for_update(of=('self',)).filter(company=company))
        # On a name clash the row that matters wins: verified over legacy,
        # then shown over retired, then an admin's over a read's.
        by_key: Dict[str, CompanyPerson] = {}
        for row in sorted(existing, key=lambda r: (r.last_seen_at is not None, r.is_current, r.admin_locked)):
            by_key[row_key(row)] = row
        shown = [r for r in existing if r.is_current and r.last_seen_at]
        shown_keys = {row_key(r) for r in shown}
        # An admin-locked row also answers to the name as the admin spelled
        # it: when the site later fixes the same typo, the person is not new.
        for row in existing:
            if row.admin_locked:
                spelled = name_key(clean_name(row.full_name))
                if spelled and spelled not in by_key:
                    by_key[spelled] = row
                    if row in shown:
                        shown_keys.add(spelled)
        # A first read: no team a read has put on the tab yet (people an
        # admin added by hand do not count), so nothing is held.
        first_read = not [r for r in shown if not r.admin_locked]
        stats['first_read'] = first_read

        answer, matched, added = set(), set(), set()
        for position, person in enumerate(people):
            key = name_key(person['full_name'])
            answer.add(key)
            row = by_key.get(key)
            if row is not None and row.admin_locked and not row.is_current:
                continue  # an admin took this person off the tab
            if key not in shown_keys and not first_read:
                added.add(key)
                if key not in pend_add:
                    continue  # new on this read: shown once the next read agrees
            created = row is None
            if created:
                row = CompanyPerson(company=company, extracted_at=seen_at)
            if not row.admin_locked:
                row.full_name = person['full_name']
                row.role_type = GROUP_TO_ROLE[person['group']]
                row.title = person['title']
                row.credentials = person['credentials']
                row.is_director = person['is_director']
                if person['biography'] or not keep_bios or row.last_seen_at is None:
                    row.biography = person['biography']
                row.photo_url = person['photo_url']
                row.linkedin_url = person['linkedin_url']
                row.is_current = True
            row.read_name_key = key
            row.source_url = person['source_url']
            row.display_order = position
            row.last_seen_at = seen_at
            row.save()
            matched.add(row.pk)
            stats['created' if created or key in added else 'updated'] += 1

        # An admin's row keeps whatever visibility the admin gave it: no read
        # retires it (clearing admin_locked hands it back). Legacy rows go
        # only when a team was read to replace them.
        legacy = [r for r in existing if people and r.pk not in matched and r.is_current
                  and r.last_seen_at is None and not r.admin_locked]
        gone, past_cut = [], []
        for r in shown:
            if row_key(r) in answer or r.admin_locked:
                continue
            page = page_key(r.source_url)
            if pages_read is None or page in pages_read:
                cut = beyond_cut.get(page, '') if beyond_cut else ''
                # Past the cut as the site spells the name too, not only as
                # an admin may have corrected it.
                if cut and _listed(r, cut):
                    past_cut.append(r)
                else:
                    gone.append(r)
            elif read_text and _listed(r, read_text):
                past_cut.append(r)
            elif r.last_seen_at < stale_before:
                gone.append(r)
        gone_keys = {row_key(r) for r in gone}
        confirmed = [r for r in gone if row_key(r) in pend_remove]
        retire = legacy + confirmed
        if retire:
            # updated_at too: the admin form's edit check reads it.
            CompanyPerson.objects.filter(pk__in=[r.pk for r in retire]).update(
                is_current=False, updated_at=timezone.now())
        if past_cut:
            CompanyPerson.objects.filter(pk__in=[r.pk for r in past_cut]).update(last_seen_at=seen_at)
        stats['retired'] = len(confirmed)
        stats['confirmed'] = {'add': sorted(added & pend_add), 'remove': sorted(row_key(r) for r in confirmed)}
        stats['pending'] = {'add': sorted(added - pend_add), 'remove': sorted(gone_keys - pend_remove)}
        stats['held'] = bool(stats['pending']['add'] or stats['pending']['remove'])
    return stats


def mark_seen(company, pages_read, seen_at=None, listed=None, not_seen=None, read_text: str = '') -> Dict:
    """
    The pages read are unchanged since the last answer: everyone shown from
    them is still listed. Someone shown from a page no longer read was missing
    from that answer too, so once no read has seen them for STALE_DAYS they
    are retired. listed: page_key -> names_text of loaded team pages Claude
    was not sent (over the size budget): someone from one of those is seen
    when their name is on it. not_seen: name keys whose leaving is pending
    (the answer for this text lacked them): neither seen nor retired here.
    read_text: names_text of every page read; someone whose page was not
    read is seen when their name is on one that was.
    Returns counts: seen, retired.
    """
    from mcp_servers.management_scraper import page_key

    from .models import CompanyPerson

    seen_at = seen_at or timezone.now()
    stale_before = seen_at - timedelta(days=STALE_DAYS)
    listed = listed or {}
    not_seen = not_seen or set()
    seen, stale = [], []
    for row in CompanyPerson.displayed(company.id).only('id', 'full_name', 'read_name_key', 'source_url',
                                                         'last_seen_at', 'admin_locked'):
        if row_key(row) in not_seen:
            continue
        page = page_key(row.source_url)
        text = listed.get(page)
        if page in pages_read and text is None:
            seen.append(row.pk)
        elif text and _listed(row, text):
            seen.append(row.pk)
        elif read_text and _listed(row, read_text):
            seen.append(row.pk)
        elif row.last_seen_at < stale_before and not row.admin_locked:
            stale.append(row.pk)
    if seen:
        CompanyPerson.objects.filter(pk__in=seen).update(last_seen_at=seen_at)
    if stale:
        CompanyPerson.objects.filter(pk__in=stale).update(is_current=False, updated_at=timezone.now())
    return {'seen': len(seen), 'retired': len(stale)}


def group_of(person) -> str:
    return ROLE_TO_GROUP.get(person.role_type, 'management')
