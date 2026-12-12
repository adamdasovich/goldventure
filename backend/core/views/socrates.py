"""
Ask Socrates endpoints: saved dialogues, the Agora feed, published answers,
the question of the day and the glossary term list the page underlines with.

The chat itself stays in ai_chat.py (claude_chat / claude_chat_stream and the
company variants); this module adds the persistence those views call after
an answer (``persist_turns``) and everything around the conversation.
"""

import hashlib
import logging
import re
from datetime import timedelta

from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .. import socrates_publishing as publishing
from .. import socrates_thesis
from ..models import Company, GlossaryTerm, NewsRelease, SocratesDialogue, SocratesTurn

logger = logging.getLogger(__name__)

TITLE_MAX = 120
AGORA_QUESTION_MAX = 200
AGORA_LIMIT = 24
PUBLIC_LIST_LIMIT = 200
# "Ask this every Saturday" (core/tasks_socrates.py). Each one is a question
# against the owner's daily cap, and the free tier is three a day.
MAX_RECURRING_PER_USER = 3
RECURRING_LIMIT_MESSAGE = "You can have three Saturday questions. Turn one off first."


# --------------------------------------------------------------------------
# Shared with the chat views
# --------------------------------------------------------------------------

def chat_options(request) -> dict:
    """
    The Socrates fields of a chat request body, validated:

    - ``mode``: '' or 'cross_examine'
    - ``dialogue_id``: int or None — append to this dialogue (must be the
      caller's)
    - ``save``: bool, default True — whether to keep the turns at all
    """
    data = request.data
    mode = data.get('mode') or ''
    if mode not in ('', 'cross_examine'):
        mode = ''
    dialogue_id = data.get('dialogue_id')
    try:
        dialogue_id = int(dialogue_id) if dialogue_id not in (None, '', 0) else None
    except (TypeError, ValueError):
        dialogue_id = None
    save = data.get('save', True)
    if isinstance(save, str):
        save = save.lower() not in ('0', 'false', 'no')
    return {'mode': mode, 'dialogue_id': dialogue_id, 'save': bool(save)}


def _as_bool(value) -> bool:
    """A JSON boolean, or the strings a form sends. ``bool("false")`` is
    True, which would have recorded consent the owner refused (review
    2026-10-31)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _title_from(question: str) -> str:
    text = re.sub(r'\s+', ' ', (question or '')).strip()
    if len(text) <= TITLE_MAX:
        return text
    cut = text[:TITLE_MAX].rsplit(' ', 1)[0]
    return cut + '…'


def publish_requested(d) -> bool:
    """The editor has asked to publish this dialogue and its owner has not
    answered: the page shows the request on the dialogue (2026-12-07)."""
    return bool(d.publish_requested_at and not d.publish_request_declined_at
                and not d.publish_consent and not d.is_public)


def dialogue_brief(d) -> dict:
    """The flags the page's dialogue menu needs; rides on every answer."""
    first = d.turns.filter(role='user').order_by('created_at', 'id').values_list('mode', flat=True).first()
    return {
        'id': d.id,
        'title': d.title,
        'listed_in_agora': d.listed_in_agora,
        'publish_consent': d.publish_consent,
        'publish_requested': publish_requested(d),
        'thesis': first == socrates_thesis.THESIS_MODE,
        'thesis_reasons_public': d.thesis_reasons_public,
        'is_public': d.is_public,
        'public_slug': d.public_slug or None,
        'recurring_weekly': d.recurring_weekly,
    }


def persist_turns(user, options: dict, company, question: str, answer: str,
                  sources=None, follow_up=None, tools_called=None, stats: dict = None):
    """
    Append a question/answer pair to the caller's dialogue, creating one on
    the first exchange. Returns ``dialogue_brief`` of it, or None when not
    saved.

    Never raises: a persistence failure must not turn a delivered answer
    into an error for the reader (the tokens are already spent).
    """
    if not options.get('save', True) or user is None or not getattr(user, 'is_authenticated', False):
        return None
    try:
        with transaction.atomic():
            dialogue = None
            if options.get('dialogue_id'):
                dialogue = (SocratesDialogue.objects
                            .select_for_update()
                            .filter(pk=options['dialogue_id'], user=user)
                            .first())
            if dialogue is None:
                dialogue = SocratesDialogue.objects.create(
                    user=user, company=company, title=_title_from(question),
                )
            elif company is not None and dialogue.company_id is None and not dialogue.is_public:
                # Not on a public dialogue: its company is the page's chip and
                # the answers list's filter, and a question asked about
                # another company afterwards set it (review of 2026-11-23).
                dialogue.company = company
            SocratesTurn.objects.create(
                dialogue=dialogue, role='user', content=question,
                mode=options.get('mode') or '',
            )
            from core.socrates_quality import is_negative
            stats = stats or {}
            usage = stats.get('usage') or {}
            answer_turn = SocratesTurn.objects.create(
                dialogue=dialogue, role='assistant', content=answer or '',
                sources=list(sources or []), follow_up=(follow_up or '')[:300],
                tools_called=[t for t in (tools_called or []) if t][:40],
                duration_ms=stats.get('duration_ms'),
                rounds=stats.get('rounds'),
                input_tokens=usage.get('input_tokens'),
                output_tokens=usage.get('output_tokens'),
                tool_log=list(stats.get('tool_log') or [])[:40],
                receipts=stats.get('receipts'),
                negative=is_negative(answer or ''),
                partial=bool(stats.get('partial')),
            )
            dialogue.save(update_fields=['company', 'updated_at'])
            _queue_jev_labels(answer_turn.id)
            return dialogue_brief(dialogue)
    except SoftTimeLimitExceeded:
        # A Celery task's signal to stop (the Saturday re-ask), not a save
        # failure to log and swallow.
        raise
    except Exception:  # noqa: BLE001
        logger.exception("Could not save Socrates turns for user %s", getattr(user, 'id', None))
        return None


# --------------------------------------------------------------------------
# Dialogues (owner)
# --------------------------------------------------------------------------

def _company_brief(c):
    if c is None:
        return None
    return {'id': c.id, 'name': c.name, 'slug': c.slug, 'ticker': c.ticker_symbol, 'exchange': c.exchange}


def _dialogue_row(d, turn_count=None, thesis=None):
    if thesis is None:
        thesis = getattr(d, 'has_thesis', None)
    if thesis is None:
        first = d.turns.filter(role='user').order_by('created_at', 'id').values_list('mode', flat=True).first()
        thesis = first == socrates_thesis.THESIS_MODE
    return {
        'id': d.id,
        'title': d.title,
        'company': _company_brief(d.company),
        'listed_in_agora': d.listed_in_agora,
        'publish_consent': d.publish_consent,
        'publish_requested': publish_requested(d),
        # Cross-Examine My Thesis: the dialogue opens with one, and whether
        # its public page may show the reader's reasons.
        'thesis': bool(thesis),
        'thesis_reasons_public': d.thesis_reasons_public,
        'is_public': d.is_public,
        'public_slug': d.public_slug or None,
        'recurring_weekly': d.recurring_weekly,
        'recurring_last_run_at': d.recurring_last_run_at.isoformat() if d.recurring_last_run_at else None,
        'turn_count': turn_count if turn_count is not None else d.turns.count(),
        'created_at': d.created_at.isoformat(),
        'updated_at': d.updated_at.isoformat(),
    }


def _recurring_refusal(user, d):
    """Why ``d`` cannot be switched to "Ask this every Saturday", or None.
    Call inside a transaction: the owner's row is locked so two PATCHes
    cannot both take the last place."""
    from django.contrib.auth import get_user_model
    get_user_model().objects.select_for_update().filter(pk=user.pk).first()
    if not d.turns.filter(role='user').exists():
        return "Ask a question in this dialogue first."
    # A published dialogue may be re-asked (since 2026-11-23): the public
    # page shows the turns up to `published_at` only, so a re-ask's answers
    # stay off it until the editor reads them and publishes again.
    others =(SocratesDialogue.objects.filter(user=user, recurring_weekly=True)
              .exclude(pk=d.pk).count())
    if others >= MAX_RECURRING_PER_USER:
        return RECURRING_LIMIT_MESSAGE
    return None


def _turn_row(t):
    return {
        'id': t.id,
        'role': t.role,
        'content': t.content,
        'mode': t.mode,
        'sources': t.sources or [],
        # Markers in `content`, by character offset (receipts.py).
        'receipts': (t.receipts or {}).get('items') or [],
        'follow_up': t.follow_up or None,
        'tools_called': t.tools_called or [],
        'partial': t.partial,
        'created_at': t.created_at.isoformat(),
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def socrates_dialogues(request):
    """
    GET  /api/socrates/dialogues/        the caller's dialogues, newest first
    POST /api/socrates/dialogues/        {title?, company_id?} -> a new, empty one
    """
    if request.method == 'POST':
        company = None
        cid = request.data.get('company_id')
        if cid not in (None, '', 0):
            try:
                cid = int(cid)
            except (TypeError, ValueError):
                return Response({'error': 'company_id must be an integer'},
                                status=status.HTTP_400_BAD_REQUEST)
            company = Company.objects.filter(pk=cid).first()
        d = SocratesDialogue.objects.create(
            user=request.user, company=company,
            title=_title_from(request.data.get('title') or ''),
        )
        return Response(_dialogue_row(d, 0), status=status.HTTP_201_CREATED)

    from django.db.models import Count, OuterRef, Subquery
    first_mode = (SocratesTurn.objects.filter(dialogue=OuterRef('pk'), role='user')
                  .order_by('created_at', 'id').values('mode')[:1])
    qs = (SocratesDialogue.objects.filter(user=request.user)
          .select_related('company').annotate(n=Count('turns'), first_mode=Subquery(first_mode))
          .order_by('-updated_at')[:100])
    return Response({'results': [_dialogue_row(d, d.n, thesis=d.first_mode == socrates_thesis.THESIS_MODE)
                                 for d in qs]})


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def socrates_dialogue_detail(request, dialogue_id):
    """
    GET    one dialogue with its turns
    PATCH  {title?, listed_in_agora?, publish_consent?, recurring_weekly?,
            thesis_reasons_public?}
    DELETE remove it (and its turns)

    ``recurring_weekly`` ("Ask this every Saturday"): at most
    MAX_RECURRING_PER_USER per owner; switching on one more is a 400 with
    RECURRING_LIMIT_MESSAGE, and a dialogue with no question yet is a 400.

    ``publish_consent`` ("Allow the editor to publish this dialogue"):
    switching it off also takes down a page the editor published on the
    strength of it (the returned row then has ``is_public`` false).

    ``is_public: false`` ("Take down the public page") takes the dialogue's
    public page down, whoever published it; ``true`` is a 400, publishing is
    the editor's. Until 2026-11-23 an owner had no way to take down a page
    they had published themselves from the old menu item (review of that
    day). Renaming a public dialogue leaves the page's heading as it was.
    """
    d = (SocratesDialogue.objects.select_related('company')
         .filter(pk=dialogue_id, user=request.user).first())
    if d is None:
        return Response({'error': 'Dialogue not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        # Read under the lock the editor's publish takes: tested on `d`, read
        # before a publish that was committing, the page's list entry stayed
        # cached for five minutes after the delete (review of d8b6447c).
        with transaction.atomic():
            was_public = (SocratesDialogue.objects.select_for_update()
                          .filter(pk=d.pk).values_list('is_public', flat=True).first())
            d.delete()
        cache.delete('socrates:agora')
        if was_public:
            publishing.clear_public_cache()
        return Response(status=status.HTTP_204_NO_CONTENT)

    if request.method == 'PATCH':
        if 'is_public' in request.data and _as_bool(request.data.get('is_public')):
            return Response({'error': 'Only the editor publishes a dialogue.'},
                            status=status.HTTP_400_BAD_REQUEST)
        take_down = 'is_public' in request.data
        fields = []
        if 'title' in request.data:
            if d.is_public and not d.public_title:
                # A page published before its heading was fixed at
                # publication takes the title it has now, so the rename
                # stays on the owner's side (publishing.publish).
                d.public_title = publishing.clean_public_title(d.title)
                fields.append('public_title')
            d.title = _title_from(str(request.data.get('title') or ''))
            fields.append('title')
        if 'listed_in_agora' in request.data:
            d.listed_in_agora = _as_bool(request.data.get('listed_in_agora'))
            fields.append('listed_in_agora')
        if 'publish_consent' in request.data:
            d.publish_consent = _as_bool(request.data.get('publish_consent'))
            fields.append('publish_consent')
        if request.data.get('publish_request') == 'declined' and d.publish_requested_at:
            # "No thanks" to the editor's "Ask to publish": the request is
            # not shown again and consent stays as it is (off).
            d.publish_request_declined_at = timezone.now()
            fields.append('publish_request_declined_at')
        if 'thesis_reasons_public' in request.data:
            # "Show my reasons if published" (core/socrates_thesis.py). The
            # public page reads it on every request, so a page already up
            # shows or hides them at once.
            d.thesis_reasons_public = _as_bool(request.data.get('thesis_reasons_public'))
            fields.append('thesis_reasons_public')
        consent_off = 'publish_consent' in fields and not d.publish_consent
        if (consent_off and d.publish_requested_at and not d.publish_request_declined_at
                and 'publish_request_declined_at' not in fields):
            # Consent switched off after the editor asked is the reader's
            # answer to the request: it is not shown to them again.
            d.publish_request_declined_at = timezone.now()
            fields.append('publish_request_declined_at')
        # One transaction, so the count of the owner's recurring dialogues
        # and the save cannot interleave with a second PATCH switching on
        # another one (_recurring_refusal locks the owner's row).
        with transaction.atomic():
            recurring = (_as_bool(request.data.get('recurring_weekly'))
                         if 'recurring_weekly' in request.data else None)
            if recurring or consent_off or take_down:
                # The row as it is now, locked: `d` was read before the
                # transaction. A publish landing in between switches the
                # re-ask off, which must not be overwritten, and is what
                # switching consent off has to take down: tested on the
                # stale `d`, a page published a moment ago stayed up with
                # consent off (review of 2026-11-23). The editor's publish
                # locks the same row (views.socrates_answers).
                fresh = (SocratesDialogue.objects.select_for_update()
                         .filter(pk=d.pk).values('is_public', 'published_by_id', 'recurring_weekly').first())
                if fresh:
                    d.is_public = fresh['is_public']
                    d.published_by_id = fresh['published_by_id']
                    d.recurring_weekly = fresh['recurring_weekly']
            if recurring is not None:
                if recurring and not d.recurring_weekly:
                    error = _recurring_refusal(request.user, d)
                    if error:
                        return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
                d.recurring_weekly = recurring
                fields.append('recurring_weekly')
                if recurring and _as_bool(request.data.get('saturday_email')):
                    # The cap screen's one tap (2026-11-27): its button says
                    # the answer comes by email each Saturday, and the answer
                    # is mailed only with the Saturday briefing on, which 6
                    # of 179 accounts had. Both in this transaction, so the
                    # re-ask is never switched on without the email it was
                    # promised with.
                    type(request.user).objects.filter(pk=request.user.pk).update(
                        email_briefing_enabled=True)
                    request.user.email_briefing_enabled = True
            if fields:
                d.save(update_fields=fields + ['updated_at'])
            if consent_off:
                publishing.withdraw_on_consent_off(d)
            if take_down and d.is_public:
                publishing.unpublish(d)
        if fields:
            cache.delete('socrates:agora')

    turns = list(d.turns.all())
    row = _dialogue_row(d, len(turns), thesis=socrates_thesis.is_thesis_dialogue(turns))
    row['turns'] = [_turn_row(t) for t in turns]
    # Whether a Saturday re-ask's answer reaches the owner's inbox.
    row['saturday_email'] = bool(request.user.email_briefing_enabled)
    return Response(row)


# --------------------------------------------------------------------------
# The daily count and the reader at the cap (core/socrates_cap.py)
# --------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def socrates_usage(request):
    """
    GET /api/socrates/usage/    today's count for the caller, asked for when
    a Socrates surface opens.

    Until 2026-11-27 the count reached the page only on an answer, so a
    reload, or the pop-up after the page, opened with the box enabled and
    "3 questions a day" for a reader who had none left; their next question
    was refused in a red error bubble (3 of the 7 cap days in two weeks of
    logs). Also the reminder the caller has asked for, if any, and whether
    their Saturday email is on (what "Ask this every Saturday" says about
    where its answer goes).
    """
    from core import socrates_cap

    from .ai_chat import _usage_remaining, get_or_create_ai_usage

    usage = get_or_create_ai_usage(request.user)
    usage.reset_if_new_day()
    return Response({
        'usage_remaining': _usage_remaining(usage),
        'reminder': socrates_cap.reminder_state(request.user),
        'saturday_email': bool(request.user.email_briefing_enabled),
        'unlimited_interest': request.user.socrates_unlimited_interest_at is not None,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def socrates_unlimited_interest(request):
    """
    POST /api/socrates/unlimited-interest/
         "Tell me when unlimited questions are available" on the cap panel
         (2026-12-02). Stamps User.socrates_unlimited_interest_at on the
         first press; later presses change nothing. The count of these
         accounts is the demand the paid tier waits on (owner, 2026-10-17);
         the Monday quality mail reports it.
    """
    from django.utils import timezone

    from core.models import User

    User.objects.filter(pk=request.user.pk, socrates_unlimited_interest_at__isnull=True).update(
        socrates_unlimited_interest_at=timezone.now())
    return Response({'unlimited_interest': True})


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def socrates_reminder(request):
    """
    POST   /api/socrates/reminder/   {question?, dialogue_id?, company_id?}
           "Email me when I can ask again": one email the morning the
           caller's questions are back, with the kept question. 400 unless
           they are at the cap; a second POST the same day replaces the
           question.
    DELETE /api/socrates/reminder/   takes it back.
    """
    from core import socrates_cap

    if request.method == 'DELETE':
        socrates_cap.cancel_reminder(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    state, error = socrates_cap.request_reminder(
        request.user,
        question=request.data.get('question') or '',
        dialogue_id=request.data.get('dialogue_id'),
        company_id=request.data.get('company_id'),
    )
    if error:
        return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'reminder': state}, status=status.HTTP_201_CREATED)


# Publishing is not here. Until 2026-11-22 this module had
# socrates/dialogues/<id>/publish/, the staff-only endpoint behind the
# "Publish as a public answer" item of the dialogue menu. The owner's rule
# since that day: which answers are public is the superuser's choice, made on
# /admin/socrates-answers and nowhere else (views/socrates_answers.py).


# --------------------------------------------------------------------------
# Public
# --------------------------------------------------------------------------

_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
# A run of digits with phone separators; counted as a phone number only
# when it holds ten or more digits, so a date or a dollar amount passes.
_PHONE_RE = re.compile(r'\+?\d[\d\s().-]{8,}\d')


def _queue_jev_labels(turn_id: int) -> None:
    """Jev's reading of the answer, after the commit and off the request
    (core.tasks_socrates.label_socrates_turn_task). Never raises."""
    from django.db import transaction
    try:
        from core.tasks_socrates import label_socrates_turn_task
        transaction.on_commit(lambda: label_socrates_turn_task.apply_async(args=[turn_id], countdown=5))
    except Exception:  # noqa: BLE001
        logger.warning('Socrates: could not queue Jev labels for turn %s', turn_id, exc_info=True)


def _looks_personal(text: str) -> bool:
    """An email address or a phone number in a question keeps it out of
    the Agora (phones added 2026-10-24; only the email regex scrubbed), and
    so, since 2026-12-08, does any of the three moderation flags that refuse
    a public answer (socrates_thesis.privacy_flags: an allegation about a
    person, the reader's own money, a named third party). The Agora lists
    the reader's own words, so what keeps a dialogue off its public page
    keeps the question off this list."""
    if _EMAIL_RE.search(text):
        return True
    if any(len(re.sub(r'\D', '', m)) >= 10 for m in _PHONE_RE.findall(text)):
        return True
    from core.socrates_thesis import privacy_flags
    return bool(privacy_flags([text]))


@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_agora(request):
    """
    Recent questions put to Socrates, anonymised: text and the company
    scope only, from dialogues whose owner switched ``listed_in_agora`` on.
    Short questions only; anything that looks like an address is skipped.
    """
    rows = cache.get('socrates:agora')
    if rows is None:
        since = timezone.now() - timedelta(days=14)
        qs = (SocratesTurn.objects
              .filter(role='user', mode='', created_at__gte=since,
                      dialogue__listed_in_agora=True)
              .select_related('dialogue__company')
              .order_by('-id')[:200])
        seen = set()
        rows = []
        for t in qs:
            text = re.sub(r'\s+', ' ', t.content).strip()
            if not text or len(text) > AGORA_QUESTION_MAX or _looks_personal(text):
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            c = t.dialogue.company
            rows.append({
                'question': text,
                'company': c.name if c else None,
                'asked_at': t.created_at.isoformat(),
            })
            if len(rows) >= AGORA_LIMIT:
                break
        cache.set('socrates:agora', rows, 120)
    return Response({'results': rows})


def _public_updated_at(d) -> str:
    """When the public page last changed: its publication. The dialogue's
    own ``updated_at`` moves with every turn its owner adds, none of which
    is on the page, and the sitemap gave it as each answer's lastmod (review
    of 2026-11-23)."""
    return (d.published_at or d.updated_at).isoformat()


def _public_qs():
    return (SocratesDialogue.objects.filter(is_public=True)
            .exclude(public_slug='')
            .select_related('company').order_by('-published_at'))


@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_public_list(request):
    """Published dialogues: slug, title, company, dates. Feeds the sitemap,
    the answers library and, with ?company=<id>, the company dock.

    ``asked_at`` is when the first question was put: an answer's figures are
    as of then, and a dialogue can be published weeks later. The list is in
    that order, newest question first: it is the date a reader is shown, and
    by publication date four October answers published last sat on top.

    ``question`` is the first question as asked (``first_question``; the
    homepage hero's A/B arm matches on it, 2026-12-11).

    ``excerpt`` is the opening of the first answer (``answer_excerpt``) and
    ``company_ids`` the companies the answer is about (``about_company_ids``:
    its own company, else the one its question names), which ``?company=``
    filters on since 2026-11-27 (item 14 of the engagement plan)."""
    rows = cache.get(publishing.PUBLIC_LIST_CACHE_KEY)
    if rows is None:
        rows = [{
            'slug': d.public_slug,
            'title': publishing.heading(d),
            'question': publishing.first_question(d),
            'company': _company_brief(d.company),
            'company_ids': publishing.about_company_ids(d),
            'excerpt': publishing.answer_excerpt(publishing.first_answer(d)),
            'asked_at': d.created_at.isoformat(),
            'published_at': d.published_at.isoformat() if d.published_at else None,
            'updated_at': _public_updated_at(d),
        } for d in _public_qs().order_by('-created_at')[:PUBLIC_LIST_LIMIT]]
        cache.set(publishing.PUBLIC_LIST_CACHE_KEY, rows, 300)
    company = request.query_params.get('company')
    if company and company.isdigit():
        cid = int(company)
        rows = [r for r in rows if cid in (r.get('company_ids') or [])]
    return Response({'results': rows})


@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_public_detail(request, slug):
    d = _public_qs().filter(public_slug=slug).first()
    if d is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    # Only what was there when it was published: the owner may have gone on
    # asking in the same dialogue since, and none of that was reviewed.
    turns = list(publishing.public_turns(d))
    first = next((t.content for t in sorted(turns, key=lambda t: (t.created_at, t.id))
                  if t.role == 'assistant'), '')
    from ..reader_questions import answers_related_to
    return Response({
        'slug': d.public_slug,
        'title': publishing.heading(d),
        'excerpt': publishing.answer_excerpt(first),
        'company': _company_brief(d.company),
        # The one live company the answer is about (its own, else the one
        # its question names), for the page's profile link: 16 of 18 answers
        # were asked unscoped, so `company` above is mostly null (2026-12-11).
        'about_company': _about_company(d),
        'related': answers_related_to(d.public_slug, limit=3),
        'asked_at': d.created_at.isoformat(),
        'published_at': d.published_at.isoformat() if d.published_at else None,
        'updated_at': _public_updated_at(d),
        'thesis': socrates_thesis.is_thesis_dialogue(turns),
        'turns': publishing.without_dead_company_rows([_public_turn_row(d, t) for t in turns]),
    })


def _about_company(d):
    from ..company_scope import live_companies
    try:
        ids = publishing.about_company_ids(d)
    except Exception:  # noqa: BLE001 -- a lookup failure leaves the link out
        ids = []
    if len(ids) != 1:
        return None
    return _company_brief(live_companies().filter(id=ids[0]).first())


_ANSWER_REF = re.compile(r'^[a-z0-9-]{1,240}$')
_TRAILING_ID = re.compile(r'(?:^|-)(\d+)$')


@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_public_slug(request, ref):
    """The current slug of a published answer, for frontend/proxy.ts:
    {slug} when ``ref`` is a published answer's slug, or ends in its id
    (every public slug is "<words>-<id>", socrates_publishing.publish); else
    404. The proxy redirects an outdated address to the current one, so a
    slug can change without breaking a link (2026-12-11). An answer taken
    down is a 404 here as on its page."""
    ref = (ref or '').strip().lower()
    if not _ANSWER_REF.match(ref):
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    qs = _public_qs()
    slug = qs.filter(public_slug=ref).values_list('public_slug', flat=True).first()
    if slug is None:
        m = _TRAILING_ID.search(ref)
        if m:
            slug = qs.filter(pk=int(m.group(1))).values_list('public_slug', flat=True).first()
    if slug is None:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response({'slug': slug})


def _public_turn_row(d, t):
    """A turn as the public page shows it: a thesis's reasons only when its
    owner allowed them (core/socrates_thesis.py), else no text and
    ``reasons_hidden``."""
    row = _turn_row(t)
    content = socrates_thesis.public_turn_content(d, t)
    if content is not None:
        row['content'] = content
        row['reasons_hidden'] = True
    elif t.role == 'user' and t.public_question:
        # The editor's corrected wording (a typo in the first bubble).
        row['content'] = t.public_question
    return row


# --------------------------------------------------------------------------
# Question of the day
# --------------------------------------------------------------------------

_QOTD_TEMPLATES = {
    'drill_results': "What did {company} just report from the drill bit, and how does it compare with its earlier holes?",
    'resource_update': "{company} updated its resource. What changed, and in which category?",
    'study_results': "What assumptions sit under the economics {company} just published?",
    'financing': "{company} is raising money. On what terms, and were insiders buying before it?",
    'acquisition': "What did {company} just buy or sell, and what did it pay?",
}


@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_question_of_the_day(request):
    """
    One question Socrates poses today, built from a release of the last few
    days. Deterministic for the day (the pick is hashed on the date), so
    every visitor sees the same one and the answer can be cached by the
    model's own prompt cache.
    """
    today = timezone.localdate()
    key = f'socrates:qotd:{today.isoformat()}'
    row = cache.get(key)
    if row is None:
        since = today - timedelta(days=4)
        qs = (NewsRelease.objects
              .filter(release_date__gte=since, release_type__in=list(_QOTD_TEMPLATES))
              .select_related('company')
              .order_by('-is_material', '-release_date', '-id')[:60])
        candidates = [nr for nr in qs if nr.company_id and nr.company.name]
        if not candidates:
            row = {}
        else:
            idx = int(hashlib.md5(today.isoformat().encode()).hexdigest(), 16) % len(candidates)
            nr = candidates[idx]
            c = nr.company
            row = {
                'question': _QOTD_TEMPLATES[nr.release_type].format(company=c.name),
                'company': _company_brief(c),
                'release': {
                    'title': nr.title,
                    'date': nr.release_date.isoformat(),
                    'url': nr.url or None,
                    'type': nr.get_release_type_display(),
                },
                'date': today.isoformat(),
            }
        # An empty window is cached briefly only: a visit before the 7 AM
        # scrape must not blank the card for everyone until midday.
        cache.set(key, row, 60 * 60 * 6 if row else 300)
    return Response(row)


# --------------------------------------------------------------------------
# Glossary terms (for the underline pass)
# --------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([AllowAny])
def socrates_glossary_terms(request):
    """Every glossary term with a one-line definition, in one call, cached an hour.

    `url` is the term on its category page (claude_integration.socrates
    glossary_term_href). The frontend built the link from the database key,
    which is not the page's slug, and 404'd for all but geology. The cache key
    is versioned so a row cached without `url` is not served after a deploy.
    """
    from core.glossary_links import glossary_term_href

    rows = cache.get('socrates:glossary_terms:v2')
    if rows is None:
        rows = [{
            'term': t.term,
            'definition': (t.definition or '')[:220],
            'category': t.category,
            # The term's own page when it has one (has_page, copied from the
            # frontend by import_guides), else its place on the category page.
            'url': glossary_term_href(t.term, t.category, t.has_page),
        } for t in GlossaryTerm.objects.only('term', 'definition', 'category', 'has_page').order_by('term')[:1500]
            if t.term and len(t.term) >= 3]
        cache.set('socrates:glossary_terms:v2', rows, 3600)
    return Response({'results': rows})
