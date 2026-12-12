"""
Publishing a Socrates dialogue as a public answer page
(/ask-socrates/q/<slug>, listed on /ask-socrates/answers): who may, what is
refused, what the public page shows. The editor's queue
(views/socrates_answers.py, /admin/socrates-answers) is the only caller:
which answers are public is the superuser's choice, one dialogue at a time
(owner, 2026-11-22). Nothing publishes automatically or in bulk; the
dialogue menu's own Publish item, open to staff, was removed that day.

Written 2026-11-22, the day the answers page was found empty: 154 dialogues
had been answered and none published, because publishing was a menu item on
one page and a reader had no way to offer a dialogue. That day's first batch
was chosen by title, and reading the texts then took seven of 45 back out
(two had an empty answer, two said the data was not on file). Hence the
checks below.

The rules:

- The superuser may publish a dialogue that is their own, or one whose
  owner has switched ``publish_consent`` on (the dialogue menu on
  /ask-socrates). The views carry the superuser gate; this module checks
  ownership and consent.
- A dialogue with no answer, or with one the model never wrote (blank, or
  the client's stand-in for a blank, ``answer_unwritten``), is refused.
- The editor publishes what they were shown: given the newest turn they
  saw, a dialogue with a later one is refused until they read it.
- The public page shows the turns that existed when it was published
  (``created_at <= published_at``). The owner can go on asking in the same
  dialogue; what they add is not public until the editor publishes again.
- An owner who withdraws consent takes down a page someone else published.
  An owner can also take down any public page of their own dialogue from
  the dialogue menu (``is_public: false`` on their PATCH); only the editor
  puts one up.
- The page's heading is ``public_title``, filled at every publish (from the
  dialogue's title when the editor typed none), so the owner renaming their
  dialogue afterwards does not rename the public page. Its company is left
  alone once it is public.
- Publishing touches neither ``updated_at`` (the owner's list is ordered by
  it) nor the Saturday re-ask: a re-ask's new turns stay off the page like
  any other turn added after publication.
- ``screen()`` is advice to the editor, read off the stored turns with no
  model call. Only the refusals above block, and since 2026-12-05 the three
  flags of Cross-Examine My Thesis (core/socrates_thesis.py) over the
  reader's questions: an allegation about a person, the reader's own money
  or account, a named third party. Any of them keeps the dialogue off the
  public page ("Moderation" in the personality doc, section 7).
- A dialogue that opens with a thesis is published under "A thesis on
  {company}, cross-examined" unless the editor types a heading, and its
  reasons stay off the page unless the owner switched
  ``thesis_reasons_public`` on.
"""

import re
from typing import Iterable, List, Optional, Tuple

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

PUBLIC_LIST_CACHE_KEY = 'socrates:public_list'
PUBLIC_TITLE_MAX = 120

# Rows of an answer's sources that are not citations: the "checked" trail
# every tool call writes (what was consulted, found or not), the investor-tool
# links and the Watch button. email_service leaves the first two out of its
# count for the same reason.
NOT_CITED = frozenset({'checked', 'tool', 'action'})

# An answer that says the library does not hold what was asked, whatever
# the stored `negative` flag says (it missed "I don't have the deal terms in
# the database" and "doesn't appear in the platform's database"). The second
# line of alternatives is from the ten dialogues read later the same day:
# "No match anywhere on the platform ... it isn't a feature of Junior Mining
# Intelligence" (of the Core Shack, which is one) and "Barrick Gold isn't a
# covered company on this platform" both came through unflagged.
_NOTHING_RE = re.compile(
    r"couldn'?t find|could not find|no (?:record|data|results|information)\b|"
    r"\bno match\b|(?:isn'?t|is not) a (?:covered company|feature of)|not a company tracked|"
    r"not (?:covered|on (?:the|this) platform|in (?:the|our) (?:library|database))|"
    r"(?:doesn'?t|does not|don'?t|do not) appear in|"
    r"\bi (?:don'?t|do not) have\b|hasn'?t been processed",
    re.I,
)
# A question or an answer that reads as a view on a stock. Socrates cites and
# does not recommend; a public page under the site's name should not either.
_OPINION_RE = re.compile(
    r"should (?:you|i|we) (?:buy|sell)|\bis .{0,40} (?:investable|a buy)\b|"
    r"price target|undervalued|overvalued|technically insolvent|"
    r"takeover (?:target|candidate|bid)",
    re.I,
)


def _ends_mid_table(text: str) -> bool:
    """The last line opens a Markdown table row and never closes it: the
    stored answer stops part-way, though `partial` was not set (dialogue 99
    ends '| NiCan Ltd (NICN) | Oct')."""
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    return bool(lines) and lines[-1].startswith('|') and not lines[-1].endswith('|')


def answer_unwritten(t) -> bool:
    """An answer the model never wrote: blank, or the stand-in the client
    stores in its place since 2026-11-22 (client_optimized.RAN_OUT_TEXT or
    NO_ANSWER_TEXT, always marked `partial`), alone or after a preamble
    streamed in an earlier tool round. An answer cut off part-way ends with
    CUT_OFF_NOTE instead: it was written, and is only flagged."""
    return text_unwritten(t.content, getattr(t, 'partial', False))


def text_unwritten(text, partial) -> bool:
    """answer_unwritten() on an answer's text and its `partial` mark, before
    any turn is stored. The chat views give the reader's question back on
    such an answer (core/views/ai_chat.py, 2026-12-02): nothing was written,
    so nothing is charged against the day's three."""
    text = (text or '').strip()
    if not text:
        return True
    if not partial:
        return False
    from claude_integration.client_optimized import NO_ANSWER_TEXT, RAN_OUT_TEXT
    return text.endswith(RAN_OUT_TEXT) or text.endswith(NO_ANSWER_TEXT)


def cited_sources(t) -> List[dict]:
    """The answer's sources that cite something, without the rows that
    only say what was consulted or offer a button (NOT_CITED)."""
    return [s for s in (t.sources or []) if isinstance(s, dict) and s.get('kind') not in NOT_CITED]


_COMPANY_LINK = re.compile(r'^/companies/(\d+)(?:[-/?#]|$)')


def shown_company_ids(ids: Iterable[int]) -> set:
    """Of these company ids, the ones the site has a page for: active, not
    deleted, approved (the company endpoints' own rule)."""
    from core.models import Company
    ids = {int(i) for i in ids}
    if not ids:
        return set()
    return set(Company.objects.filter(id__in=ids, is_active=True, is_deleted=False,
                                      approval_status='approved').values_list('id', flat=True))


def without_dead_company_rows(turn_rows: List[dict]) -> List[dict]:
    """A public page's turns less the source rows that link a company the
    site no longer shows. An answer is published with the sources it had;
    a company deactivated afterwards leaves its row pointing at a 404
    (BNT Gold on a published answer, found by the first link check on
    2026-12-09). The stored turn is untouched: a company shown again gets
    its row back. One query a page."""
    linked = set()
    for row in turn_rows:
        for src in row.get('sources') or []:
            m = _COMPANY_LINK.match(str((src or {}).get('url') or '')) if isinstance(src, dict) else None
            if m:
                linked.add(int(m.group(1)))
    if not linked:
        return turn_rows
    dead = linked - shown_company_ids(linked)
    if not dead:
        return turn_rows
    out = []
    for row in turn_rows:
        kept = []
        for src in row.get('sources') or []:
            m = _COMPANY_LINK.match(str(src.get('url') or '')) if isinstance(src, dict) else None
            if m and int(m.group(1)) in dead:
                continue
            kept.append(src)
        out.append({**row, 'sources': kept})
    return out


def heading(d) -> str:
    """What the public page and the answers list call the dialogue."""
    return d.public_title or d.title


# How much of a published answer the guides, the company profiles and the
# /ask-socrates introduction show under its question (2026-11-27, item 14 of
# the engagement plan): a proof of what an answer looks like, and text a
# search engine can index, with a link to the rest.
EXCERPT_WORDS = 60
_MD_LINK = re.compile(r'\[([^\]]+)\]\([^)]*\)')
_LIST_MARK = re.compile(r'^(?:[-*+]|\d+[.)])\s+')
_RULE = re.compile(r'^[-*_=\s]{3,}$')
_BOLD_LINE = re.compile(r'^\*\*[^*]+\*\*:?$')


def answer_excerpt(text: str, max_words: int = EXCERPT_WORDS) -> str:
    """The opening of an answer as plain prose, at most ``max_words`` words.
    Headings, lines that are only bold (the answers' sub-headings) and table
    rows are left out (an answer that opens with a table gives its first
    sentence of prose instead), list items keep their text, markdown marks
    and the ``[[follow-up]]`` line come off. Lines are joined with a
    semicolon where one does not end a sentence, so list items do not run
    together ("from 10.3 m; 74.7 m at ..."). Ends with an ellipsis when cut."""
    body = re.split(r'\[\[follow-up\]\]', text or '', maxsplit=1)[0]
    words: List[str] = []
    for line in body.splitlines():
        line = line.strip()
        if (not line or line.startswith(('#', '|', '>')) or _RULE.match(line)
                or _BOLD_LINE.match(line)):
            continue
        line = _MD_LINK.sub(r'\1', _LIST_MARK.sub('', line))
        line = re.sub(r'\*\*|__|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)', '', line)
        if words and not words[-1].endswith(('.', ':', ';', '!', '?', '…')):
            words[-1] += ';'
        words.extend(line.split())
        if len(words) > max_words:
            break
    if len(words) > max_words:
        return ' '.join(words[:max_words]).rstrip(',;:—-') + '…'
    return ' '.join(words)


def first_question(d) -> str:
    """The question the public page opens with, as that page shows it: the
    editor's corrected wording when there is one, and nothing for a thesis
    whose reasons its owner keeps private (the page hides them, so the list
    must too). The homepage hero's B arm (frontend lib/experiments.ts,
    home1) matches its dropdown's questions against it, not against the
    heading, which the editor may have retyped."""
    from .socrates_thesis import public_turn_content

    t = public_turns(d).filter(role='user').order_by('created_at', 'id').first()
    if t is None:
        return ''
    hidden = public_turn_content(d, t)
    if hidden is not None:
        return hidden
    return t.public_question or t.content or ''


def first_answer(d) -> str:
    """The first answer on the public page: the one under the question its
    heading names."""
    return (public_turns(d).filter(role='assistant').order_by('created_at', 'id')
            .values_list('content', flat=True).first() or '')


def about_company_ids(d) -> List[int]:
    """The companies a published answer is about: its own company when the
    question was asked from one (the dock, a scoped page), else the one
    company its question names, by the chat's own resolver. A question that
    names none, or more than one, is about no single company. Most published
    questions were asked unscoped (16 of 18 on 2026-11-27) though they name
    their company, so the profile's "Answers about" list would otherwise show
    two companies."""
    if d.company_id:
        return [d.company_id]
    from .socrates_context import find_companies
    found = find_companies(heading(d))
    return found if len(found) == 1 else []


def clean_public_title(value) -> str:
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    return text[:PUBLIC_TITLE_MAX]


PUBLIC_QUESTION_MAX = 2000


def clean_public_question(value) -> str:
    """The editor's wording of a question for the public page: spaces
    collapsed, at most PUBLIC_QUESTION_MAX characters; '' puts back the
    question as typed."""
    text = re.sub(r'[ \t]+', ' ', str(value or '').replace('\r\n', '\n')).strip()
    return text[:PUBLIC_QUESTION_MAX]


def question_key(text: str) -> str:
    """A question reduced to its words, to spot the same one asked twice."""
    return re.sub(r'[^a-z0-9]+', ' ', (text or '').lower()).strip()


def clear_public_cache() -> None:
    """Now, and again once the change is committed: a request served while
    the publish's transaction was still open would otherwise cache the list
    as it stood before it, for five minutes."""
    cache.delete(PUBLIC_LIST_CACHE_KEY)
    transaction.on_commit(lambda: cache.delete(PUBLIC_LIST_CACHE_KEY))


def may_publish(d, user) -> bool:
    return d.user_id == user.id or bool(d.publish_consent)


def refusal(d, user, turns: Optional[Iterable] = None,
            seen_turn_id: Optional[int] = None) -> Optional[Tuple[str, int]]:
    """Why ``user`` cannot publish ``d`` now, as (message, HTTP status), or
    None when they can. ``seen_turn_id`` is the newest turn the editor was
    shown: a turn added after it (the owner asked again while the editor
    was reading) has not been read, and the page would freeze it in."""
    if not may_publish(d, user):
        return ('The owner has not consented to publishing this dialogue.', 403)
    turns = list(d.turns.all()) if turns is None else list(turns)
    if seen_turn_id is not None and any(t.id > seen_turn_id for t in turns):
        return ('The dialogue has a turn added since you opened it. Read it again before publishing.', 409)
    answers = [t for t in turns if t.role == 'assistant']
    if not answers:
        return ('Nothing to publish yet', 400)
    if any(answer_unwritten(t) for t in answers):
        return ('One of the answers in this dialogue is empty, so it cannot be published.', 400)
    flags = privacy_flags(turns)
    if flags:
        return (f"{flags[0]['label']}, so it cannot be published.", 400)
    return None


def privacy_flags(turns) -> List[dict]:
    """The three moderation flags of core/socrates_thesis.py over the
    reader's questions in ``turns``."""
    from .socrates_thesis import privacy_flags as flags_of
    return flags_of(t.content or '' for t in turns if t.role == 'user')


SLUG_BASE_MAX = 100


def slug_base(text, limit: int = SLUG_BASE_MAX) -> str:
    """The words of a public answer's address, at most ``limit`` characters
    and ending at a whole word (2026-12-11; a plain cut at 100 had left
    "...previous-raises-the-round-private-placemen-181"). A first word
    longer than the limit is cut as before."""
    s = slugify(text or '')
    if len(s) <= limit:
        return s
    cut = s[:limit + 1].rsplit('-', 1)[0]
    return (cut if cut and len(cut) < len(s[:limit + 1]) else s[:limit]).strip('-')


def publish(d, user, public_title=None) -> None:
    """Publish (or publish again, which takes in the turns added since).
    The caller has checked ``refusal``.

    Not ``updated_at``: the owner's dialogue list is ordered by it, and the
    editor's publishing is not the owner's activity (review of 2026-11-23,
    as the queue's PATCH already did). Not ``recurring_weekly`` either: until
    2026-11-23 a publish switched the reader's Saturday re-ask off without a
    word; the re-ask's turns are added after ``published_at`` and so never
    reach the page, as any later turn does not."""
    fields = ['public_slug', 'is_public', 'published_at', 'published_by',
              'publish_passed_at', 'public_title']
    if public_title is not None:
        d.public_title = clean_public_title(public_title)
    if not d.public_title:
        # The heading is fixed at publication: with public_title blank the
        # page took the dialogue's title, which its owner can rename at any
        # time, so a reader could retitle a page the editor had published
        # (review of 2026-11-23). A thesis's title is the reader's reasons:
        # its page is "A thesis on {company}, cross-examined" instead.
        from .socrates_thesis import public_heading
        d.public_title = clean_public_title(public_heading(d) or d.title)
    if not d.public_slug:
        # From the heading as it stands at the first publish; a later change
        # of heading keeps the address.
        base = slug_base(heading(d)) or 'dialogue'
        d.public_slug = f"{base}-{d.pk}"
    d.is_public = True
    d.published_at = timezone.now()
    d.published_by = user
    d.publish_passed_at = None
    d.save(update_fields=fields)
    clear_public_cache()


def unpublish(d) -> None:
    d.is_public = False
    d.save(update_fields=['is_public'])
    clear_public_cache()


def withdraw_on_consent_off(d) -> bool:
    """The owner switched consent off. A page published by someone else on
    the strength of it comes down; True when it did. ``d`` must be the row
    as it stands, read under the lock the consent change holds."""
    if d.is_public and d.published_by_id != d.user_id:
        unpublish(d)
        return True
    return False


def public_turns(d):
    """The turns the public page shows: those that existed at publication."""
    qs = d.turns.all()
    if d.published_at:
        qs = qs.filter(created_at__lte=d.published_at)
    return qs


def split_turns(d, turns: List) -> Tuple[List, List]:
    """``turns`` as (on the public page, added since), for a loaded list."""
    if not d.is_public or not d.published_at:
        return (list(turns), [])
    shown = [t for t in turns if t.created_at <= d.published_at]
    later = [t for t in turns if t.created_at > d.published_at]
    return (shown, later)


def screen(d, turns: List, published_keys=frozenset()) -> List[dict]:
    """What the editor should look at before publishing ``d``:
    ``[{code, label, blocks}]``. ``blocks`` marks the refusals."""
    flags: List[dict] = []

    def add(code, label, blocks=False):
        flags.append({'code': code, 'label': label, 'blocks': blocks})

    questions = [t for t in turns if t.role == 'user']
    answers = [t for t in turns if t.role == 'assistant']
    if not answers:
        add('no_answer', 'No answer yet', True)
        return flags
    if any(answer_unwritten(t) for t in answers):
        add('empty_answer', 'An answer is empty', True)
    if any(t.partial or _ends_mid_table(t.content) for t in answers):
        add('partial', 'An answer was cut off before it finished')
    if any(t.negative for t in answers):
        add('negative', 'An answer found nothing')
    elif any(_NOTHING_RE.search(t.content or '') for t in answers):
        add('nothing_words', 'An answer says something is not on file')
    # An answer that found nothing cites nothing, whatever rows its searches
    # returned: a news search that came back with ten releases about other
    # things put ten "sources" under "I could not find that" (review of
    # 2026-11-23, fixed 2026-11-28).
    if not any(cited_sources(t) for t in answers if not t.negative):
        add('no_sources', 'No sources listed')
    if any(_OPINION_RE.search(t.content or '') for t in questions + answers):
        add('opinion', 'Reads like a view on a stock: read it first')
    if not d.is_public and question_key(heading(d)) in published_keys:
        add('repeat', 'The same question is already published')
    for f in privacy_flags(turns):
        add(f['code'], f['label'], True)
    return flags
