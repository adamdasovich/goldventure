"""
The editor's publishing queue for Ask Socrates (/admin/socrates-answers).

Until 2026-11-22 an answer could be published only from the "..." menu of
the dialogue on /ask-socrates, one at a time, and only the editor's own
dialogues ever got there: nothing listed what was waiting, and a reader had
no way to offer theirs. The answers page stayed empty for six weeks.

    GET   admin/socrates-answers/?tab=review|published|passed
    GET   admin/socrates-answers/<id>/           the transcript, to read first
    PATCH admin/socrates-answers/<id>/           {public_title?, passed?}
    POST  admin/socrates-answers/<id>/publish/   {publish, seen_turn_id, public_title?}

What the editor sees here is what the editor may publish: their own
dialogues, and readers' dialogues whose owner switched consent on. A reader's
dialogue without consent is counted and never listed or opened. A row says
"yours" or "a reader's", never whose. The rules are
core/socrates_publishing.py's.

Superusers only, and the only place an answer is published (owner,
2026-11-22): the staff-level endpoint behind the dialogue menu's "Publish as
a public answer" was removed that day, and nothing publishes automatically
or in bulk. The Django admin's form leaves the publishing fields read-only
to anyone but a superuser.
"""

import re

from django.db import transaction
from django.db.models import Case, Exists, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .. import socrates_publishing as publishing
from .. import socrates_thesis
from ..models import SocratesDialogue, SocratesTurn
from ..permissions import IsSuperUser
from .socrates import _as_bool, _company_brief, _turn_row

TABS = ('review', 'published', 'passed')
QUEUE_LIMIT = 300
PREVIEW_MAX = 280


def _answered():
    return Exists(SocratesTurn.objects.filter(dialogue=OuterRef('pk'), role='assistant'))


def _visible(user):
    """The dialogues this editor may read here: publishable by them, or
    already public."""
    return (SocratesDialogue.objects
            .filter(Q(user=user) | Q(publish_consent=True) | Q(is_public=True))
            .filter(_answered()))


def _tab_qs(user, tab):
    qs = _visible(user)
    if tab == 'published':
        return qs.filter(is_public=True).exclude(public_slug='')
    if tab == 'passed':
        return qs.filter(is_public=False, publish_passed_at__isnull=False)
    return qs.filter(is_public=False, publish_passed_at__isnull=True)


def _published_keys():
    """The questions already on the answers page, to flag a repeat."""
    return frozenset(
        publishing.question_key(d.public_title or d.title)
        for d in SocratesDialogue.objects.filter(is_public=True).exclude(public_slug='')
        .only('title', 'public_title')
    )


def _one_line(text, limit=PREVIEW_MAX):
    text = re.sub(r'\s+', ' ', text or '').strip()
    return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + '…'


def _row(d, user, turns, published_keys):
    shown, later = publishing.split_turns(d, turns)
    questions = [t for t in turns if t.role == 'user']
    answers = [t for t in turns if t.role == 'assistant']
    flags = publishing.screen(d, turns, published_keys)
    return {
        'id': d.id,
        'title': d.title,
        'public_title': d.public_title,
        # A thesis's title is the reader's reasons; its page will be "A
        # thesis on {company}, cross-examined" (core/socrates_thesis.py).
        'heading': d.public_title or socrates_thesis.public_heading(d, turns) or d.title,
        'thesis': socrates_thesis.is_thesis_dialogue(turns),
        # Off: the public page leaves the reader's reasons out.
        'thesis_reasons_public': d.thesis_reasons_public,
        'company': _company_brief(d.company),
        'own': d.user_id == user.id,
        'publish_consent': d.publish_consent,
        'is_public': d.is_public,
        'public_slug': d.public_slug or None,
        'published_at': d.published_at.isoformat() if d.published_at else None,
        'asked_at': d.created_at.isoformat(),
        'passed': d.publish_passed_at is not None,
        'questions': len(questions),
        'answers': len(answers),
        # Cited sources only: every tool call also stores a "checked" row,
        # which counted a search that found nothing as a source.
        'sources': sum(len(publishing.cited_sources(t)) for t in answers),
        # The newest turn this row was built from: the Publish button sends
        # it back, and a turn added since is refused until read.
        'last_turn_id': max((t.id for t in turns), default=None),
        'cross_examined': any(t.mode == 'cross_examine' for t in questions),
        'first_question': _one_line(questions[0].content if questions else d.title),
        'first_answer': _one_line(answers[0].content if answers else ''),
        # Turns added after publication: not on the public page until the
        # editor publishes again.
        'turns_since_published': len(later) if d.is_public else 0,
        'x_post_id': d.x_post_id or None,
        'flags': flags,
        'blocked': any(f['blocks'] for f in flags),
    }


@api_view(['GET'])
@permission_classes([IsSuperUser])
def socrates_answers_queue(request):
    """One tab of the queue, with the counts of all three and of what
    readers have and have not offered."""
    user = request.user
    tab = request.query_params.get('tab') or 'review'
    if tab not in TABS:
        tab = 'review'
    qs = _tab_qs(user, tab).select_related('company').prefetch_related('turns')
    if tab == 'published':
        qs = qs.order_by('-published_at')
    else:
        # What readers offered first: it is why the queue exists. Ordered in
        # the query, before the limit: sorted after it, a reader's offer
        # older than the editor's 300 newest dialogues was never listed
        # (review of 2026-11-23).
        qs = qs.annotate(own=Case(When(user=user, then=Value(1)), default=Value(0),
                                  output_field=IntegerField())).order_by('own', '-created_at')
    dialogues = list(qs[:QUEUE_LIMIT])
    published_keys = _published_keys()
    rows = [_row(d, user, list(d.turns.all()), published_keys) for d in dialogues]

    readers = SocratesDialogue.objects.exclude(user=user).filter(_answered())
    return Response({
        'tab': tab,
        'counts': {
            'review': _tab_qs(user, 'review').count(),
            'published': _tab_qs(user, 'published').count(),
            'passed': _tab_qs(user, 'passed').count(),
            # Readers' dialogues with consent on, published or not, and the
            # ones never offered (a number only: they are not listed here).
            'offered_by_readers': readers.filter(publish_consent=True).count(),
            'not_offered': readers.filter(publish_consent=False, is_public=False).count(),
        },
        'limit': QUEUE_LIMIT,
        'results': rows,
    })


def _get(user, dialogue_id):
    return _visible(user).select_related('company').filter(pk=dialogue_id).first()


def _detail(d, user):
    turns = list(d.turns.all())
    row = _row(d, user, turns, _published_keys())
    shown, _ = publishing.split_turns(d, turns)
    on_page = {t.id for t in shown}
    row['turns'] = [dict(_turn_row(t), negative=t.negative,
                         public_question=t.public_question if t.role == 'user' else '',
                         on_public_page=bool(d.is_public and t.id in on_page),
                         cited_sources=len(publishing.cited_sources(t)))
                    for t in turns]
    return row


@api_view(['GET', 'PATCH'])
@permission_classes([IsSuperUser])
def socrates_answers_detail(request, dialogue_id):
    """GET the transcript; PATCH the public heading or the "passed" mark.

    A dialogue this editor may not publish and that is not public answers
    404, the same as one that does not exist."""
    d = _get(request.user, dialogue_id)
    if d is None:
        return Response({'error': 'Dialogue not found'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'PATCH':
        fields = []
        if 'public_title' in request.data:
            d.public_title = publishing.clean_public_title(request.data.get('public_title'))
            if not d.public_title and d.is_public:
                # A public page keeps a heading of its own: blank, it would
                # follow the title its owner can rename (publishing.publish).
                d.public_title = publishing.clean_public_title(d.title)
            fields.append('public_title')
        corrected = False
        if 'public_questions' in request.data:
            raw = request.data.get('public_questions')
            if not isinstance(raw, dict):
                return Response({'error': 'public_questions must map a turn id to its wording'},
                                status=status.HTTP_400_BAD_REQUEST)
            mine = {str(t.id): t for t in d.turns.filter(role='user')}
            for key, value in raw.items():
                t = mine.get(str(key))
                if t is None:
                    return Response({'error': f'Turn {key} is not a question of this dialogue'},
                                    status=status.HTTP_400_BAD_REQUEST)
                new = publishing.clean_public_question(value)
                # Wording the editor typed that is the question as typed is no correction.
                if new == ' '.join(t.content.split()) or new == t.content.strip():
                    new = ''
                if new != t.public_question:
                    t.public_question = new
                    t.save(update_fields=['public_question'])
                    corrected = True
        if 'passed' in request.data:
            d.publish_passed_at = timezone.now() if _as_bool(request.data.get('passed')) else None
            fields.append('publish_passed_at')
        if fields:
            # Not `updated_at`: the editor's marks are not the owner's
            # activity, and their dialogue list is ordered by it.
            d.save(update_fields=fields)
            if 'public_title' in fields and d.is_public:
                publishing.clear_public_cache()
        if corrected and d.is_public:
            publishing.clear_public_cache()
    return Response(_detail(d, request.user))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def socrates_answers_publish(request, dialogue_id):
    """{publish: true|false, seen_turn_id, public_title?}. Publishing an
    already public dialogue again takes in the turns its owner has added
    since. ``seen_turn_id`` is the newest turn the editor was shown (the
    row's or the transcript's ``last_turn_id``): a turn added after it is a
    409, so the page never freezes in an exchange the editor did not read.
    It is required to publish (since 2026-11-23; optional, a script or a
    queue page loaded before the field existed published without the
    check). Taking a page down needs none.

    The row is read under a lock, inside the transaction that publishes
    it: the owner switching consent off at the same moment either commits
    first, and this refuses, or waits for the publish and takes the page
    down (views.socrates.socrates_dialogue_detail locks the same row)."""
    publish = _as_bool(request.data.get('publish', True))
    seen_turn_id = request.data.get('seen_turn_id')
    if publish or seen_turn_id is not None:
        try:
            seen_turn_id = int(seen_turn_id)
        except (TypeError, ValueError):
            return Response({'error': 'seen_turn_id must be the id of the newest turn you read'},
                            status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        # No select_related: FOR UPDATE cannot lock the nullable side of the
        # company join.
        d = _visible(request.user).select_for_update().filter(pk=dialogue_id).first()
        if d is None:
            return Response({'error': 'Dialogue not found'}, status=status.HTTP_404_NOT_FOUND)
        if publish:
            refused =publishing.refusal(d, request.user, seen_turn_id=seen_turn_id)
            if refused:
                return Response({'error': refused[0]}, status=refused[1])
            title = request.data.get('public_title') if 'public_title' in request.data else None
            publishing.publish(d, request.user, public_title=title)
        else:
            publishing.unpublish(d)
    return Response(_detail(d, request.user))


# What a post says: the page's heading, and the link (X counts any link as
# 23 characters, so 280 - 23 - the newline leaves the heading 256).
X_HEADING_MAX = 250
# Through jmi.rocks, the short address (2026-12-04): the post shows
# "jmi.rocks/ask-socrates/q/..." and one 301 keeps the path to the page.
# Tagged since that afternoon so a visit from the post is credited to X: its
# app opens a link with no referrer (GA4 "direct"). The 301 keeps the query.
PUBLIC_ANSWER_URL = ('https://jmi.rocks/ask-socrates/q/{slug}'
                     '?utm_source=x&utm_medium=social&utm_campaign=socrates_answer')


def x_post_text(d) -> str:
    """The post for a published answer: its heading, then its address."""
    heading = re.sub(r'\s+', ' ', publishing.heading(d) or d.title or '').strip()
    if len(heading) > X_HEADING_MAX:
        heading = heading[:X_HEADING_MAX - 1].rsplit(' ', 1)[0] + '…'
    return f"{heading}\n{PUBLIC_ANSWER_URL.format(slug=d.public_slug)}"


@api_view(['GET', 'POST'])
@permission_classes([IsSuperUser])
def socrates_answers_post_x(request, dialogue_id):
    """
    GET  admin/socrates-answers/<id>/post-x/   the post's text, nothing sent
    POST admin/socrates-answers/<id>/post-x/   posts it as @JuniorMini82636

    The editor's own click for one published answer, each time (2026-12-02;
    nothing posts automatically). Refused for an answer that is not public
    and for one already posted (its `x_post_id`): X bills a post with a link
    at about $0.20 (core/social/x_client.py). The id is written in the same
    transaction that holds the row, so two clicks cannot post twice.
    """
    from ..social import x_client

    d = _get(request.user, dialogue_id)
    if d is None or not d.is_public or not d.public_slug:
        return Response({'error': 'Only a published answer can be posted.'},
                        status=status.HTTP_404_NOT_FOUND if d is None else status.HTTP_400_BAD_REQUEST)
    text = x_post_text(d)
    if request.method == 'GET':
        return Response({'text': text, 'x_post_id': d.x_post_id or None,
                         'configured': x_client.is_configured()})

    with transaction.atomic():
        d = SocratesDialogue.objects.select_for_update().get(pk=d.pk)
        if d.x_post_id:
            return Response({'error': 'Already posted.', 'x_post_id': d.x_post_id},
                            status=status.HTTP_409_CONFLICT)
        try:
            data = x_client.post_to_x(text)
        except x_client.XNotConfigured as e:
            return Response({'error': str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except (x_client.XPostError, ValueError) as e:
            return Response({'error': str(e)}, status=status.HTTP_502_BAD_GATEWAY)
        d.x_post_id = str(data.get('id') or '')
        d.x_posted_at = timezone.now()
        d.save(update_fields=['x_post_id', 'x_posted_at'])
    return Response({'text': text, 'x_post_id': d.x_post_id})
