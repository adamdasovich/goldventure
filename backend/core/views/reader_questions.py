"""
What readers ask Socrates: the owner's page and three things for readers
(2026-12-07).

/admin/socrates-questions (superusers only; read-only except where said):

    GET  admin/reader-questions/                 every reader question, filtered
    GET  admin/reader-questions/interests/       what they ask about
    GET  admin/reader-questions/gaps/            dead ends and names not on file
    GET  admin/reader-questions/<turn_id>/       the dialogue a question is in
    POST admin/reader-questions/dialogue/<id>/ask-publish/   {ask: bool}
    GET  admin/company-requests/                 names a tool could not resolve
    POST admin/company-requests/<id>/            {action, company_id?, note?}
    GET  admin/reader-needs/                     proposals, needs, their scores
    POST admin/reader-needs/<id>/                {action: decline|reopen, note?}

Nothing here publishes: /admin/socrates-answers stays the only place an
answer is made public, with the owner's consent or his own dialogue. A reader
is named by number and role, never by name or address (the owner's choice).

For readers:

    POST / DELETE socrates/company-request/watch/   {name, question?}
        "Email me when {name} is added", under an answer that could not
        find it. One note, asked for by the reader.
    GET  socrates/related/?q=&company_id=
        A published answer on the subject being typed: "He has answered
        this". Costs no question; public, as the answers are. Sixty a
        minute per account or address (TypingLookupThrottle), each result
        kept five minutes (cached_related_answers; 2026-12-08).
    GET  socrates/company-match/?q=&company_id=
        The companies on file a short text in the box names, each a link to
        its profile, or "No company by that name is covered on this site"
        (core/company_match.py, 2026-12-08). Costs no question; public.
        Sixty a minute per account or address in a bucket of its own
        (CompanyMatchThrottle, 2026-12-09).
    PATCH socrates/dialogues/<id>/ {publish_request: "declined"} or
        {publish_consent: true} answers the editor's "Ask to publish"
        (views/socrates.py).
"""

import logging

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .. import company_requests, reader_needs, reader_questions
from ..models import Company, CompanyRequest, ReaderNeed, SocratesDialogue
from ..permissions import IsSuperUser
from ..throttling import CompanyMatchThrottle, InternalAwareAnonRateThrottle, TypingLookupThrottle
from .socrates import _as_bool

logger = logging.getLogger(__name__)

DAYS_MAX = 730
# The Gaps tab's hint pass (company_requests.refresh_open): once per window.
HINT_PASS_KEY = 'company_requests:hint_pass'
HINT_PASS_SECONDS = 600


def _days(request, default):
    raw = request.query_params.get('days')
    if raw in ('all', '0'):
        return None
    try:
        return max(1, min(int(raw), DAYS_MAX))
    except (TypeError, ValueError):
        return default


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


@api_view(['GET'])
@permission_classes([IsSuperUser])
def reader_questions_list(request):
    p = request.query_params
    return Response(reader_questions.list_questions(
        days=_days(request, 30), origin=p.get('origin') or '', role=p.get('role') or '',
        tag=p.get('tag') or '', company_id=_int(p.get('company')), reader_id=_int(p.get('reader')),
        words=p.get('q') or '', need_id=_int(p.get('need')), page=_int(p.get('page')) or 1))


@api_view(['GET'])
@permission_classes([IsSuperUser])
def reader_questions_interests(request):
    return Response(reader_questions.interests(days=_days(request, 90)))


@api_view(['GET'])
@permission_classes([IsSuperUser])
def reader_questions_gaps(request):
    # A name asked for and since onboarded is settled here, so the list the
    # owner reads is the list still to decide. The hints ask resolve_company
    # for every form of every open request: at most once in ten minutes.
    try:
        company_requests.refresh_open(hints=cache.add(HINT_PASS_KEY, 1, HINT_PASS_SECONDS))
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY REQUEST] refresh failed')
    return Response(reader_questions.gaps(days=_days(request, 90)))


@api_view(['GET'])
@permission_classes([IsSuperUser])
def reader_questions_transcript(request, turn_id):
    data = reader_questions.transcript(turn_id)
    if data is None:
        return Response({'error': 'Question not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(data)


@api_view(['POST'])
@permission_classes([IsSuperUser])
def reader_questions_ask_publish(request, dialogue_id):
    """Ask the owner of a reader's dialogue to offer it for publication, or
    take the request back. Shown to them in the app; no email."""
    d = (SocratesDialogue.objects.select_related('user')
         .filter(pk=dialogue_id, user__is_superuser=False, user__is_staff=False).first())
    if d is None:
        return Response({'error': 'Dialogue not found'}, status=status.HTTP_404_NOT_FOUND)
    ask = _as_bool(request.data.get('ask', True))
    if ask:
        if d.publish_consent or d.is_public:
            return Response({'error': 'The reader has already offered this dialogue.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if d.publish_request_declined_at:
            return Response({'error': 'The reader said no to this request; it is not asked again.'},
                            status=status.HTTP_400_BAD_REQUEST)
        d.publish_requested_at = timezone.now()
    else:
        d.publish_requested_at = None
    # Not `updated_at`: the editor's request is not the owner's activity.
    d.save(update_fields=['publish_requested_at'])
    return Response(reader_questions.transcript(
        d.turns.filter(role='user').values_list('id', flat=True).first()) or {})


# ---------------------------------------------------------------- requests

@api_view(['GET'])
@permission_classes([IsSuperUser])
def company_requests_list(request):
    state = request.query_params.get('status') or ''
    if state not in ('new', 'onboarded', 'alias', 'declined'):
        state = None
    rows = company_requests.list_requests(state)
    return Response({'results': rows, 'open': sum(1 for r in rows if r['status'] == 'new')})


@api_view(['POST'])
@permission_classes([IsSuperUser])
def company_requests_decide(request, request_id):
    """{action: 'alias' | 'onboarded' | 'decline' | 'reopen' | 'merge',
    company_id?, into_id?, note?}. 'alias' and 'onboarded' need the company
    on file it is; every spelling of the request then resolves to it, and the
    readers who asked to be told are mailed once. 'merge' moves this request
    into ``into_id`` (the same company under another spelling) and answers
    with that request's row and ``merged_from``: this one is gone."""
    req = CompanyRequest.objects.filter(pk=request_id).first()
    if req is None:
        return Response({'error': 'Request not found'}, status=status.HTTP_404_NOT_FOUND)
    action = request.data.get('action')
    note = str(request.data.get('note') or '')
    if action == 'merge':
        into = CompanyRequest.objects.filter(pk=_int(request.data.get('into_id'))).first()
        if into is None or into.pk == req.pk:
            return Response({'error': 'Pick the other request it is.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            company_requests.merge(req, into)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except CompanyRequest.DoesNotExist:
            return Response({'error': 'One of the two requests is gone: reload the page.'},
                            status=status.HTTP_404_NOT_FOUND)
        fresh = (CompanyRequest.objects.select_related('company', 'hint_company')
                 .prefetch_related('spellings', 'events', 'watchers').get(pk=into.pk))
        return Response({**company_requests.request_row(fresh), 'merged_from': int(request_id)})
    if action in ('alias', 'onboarded'):
        company = Company.objects.filter(pk=_int(request.data.get('company_id')), is_deleted=False).first()
        if company is None:
            return Response({'error': 'Pick the company on file it is.'}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            company_requests.settle_as_company(req, company, status=action, by=request.user, note=note)
    elif action == 'decline':
        company_requests.decline(req, by=request.user, note=note)
    elif action == 'reopen':
        company_requests.reopen(req, by=request.user)
    else:
        return Response({'error': 'action must be alias, onboarded, decline, reopen or merge'},
                        status=status.HTTP_400_BAD_REQUEST)
    fresh = (CompanyRequest.objects.select_related('company', 'hint_company')
             .prefetch_related('spellings', 'events', 'watchers').get(pk=req.pk))
    return Response(company_requests.request_row(fresh))


# ---------------------------------------------------------------- needs

@api_view(['GET'])
@permission_classes([IsSuperUser])
def reader_needs_board(request):
    return Response(reader_needs.board())


@api_view(['POST'])
@permission_classes([IsSuperUser])
def reader_needs_decide(request, need_id):
    """{action: 'decline' | 'reopen', note?}. A declined need is proposed
    again only when the readers behind it have doubled."""
    need = ReaderNeed.objects.filter(pk=need_id).first()
    if need is None:
        return Response({'error': 'Need not found'}, status=status.HTTP_404_NOT_FOUND)
    action = request.data.get('action')
    if action == 'decline':
        readers_now = next((n['stats']['unserved_readers'] for n in reader_needs.needs_with_cases()
                            if n['id'] == need.id), 0)
        reader_needs.decline(need, readers_now, note=str(request.data.get('note') or ''))
    elif action == 'reopen':
        reader_needs.reopen(need)
    else:
        return Response({'error': 'action must be decline or reopen'}, status=status.HTTP_400_BAD_REQUEST)
    return Response(reader_needs.board())


# ---------------------------------------------------------------- readers

@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def company_request_watch(request):
    name = str(request.data.get('name') or '').strip()
    if not name:
        return Response({'error': 'name is required'}, status=status.HTTP_400_BAD_REQUEST)
    if request.method == 'DELETE':
        company_requests.unwatch(request.user, name)
        return Response({'watching': False})
    state, error = company_requests.watch(request.user, name, str(request.data.get('question') or ''))
    if error:
        return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
    return Response(state)


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([InternalAwareAnonRateThrottle, UserRateThrottle, TypingLookupThrottle])
def socrates_related(request):
    q = (request.query_params.get('q') or '').strip()[:400]
    if len(q.split()) < 3:
        return Response({'results': []})
    try:
        rows = reader_questions.cached_related_answers(q, _int(request.query_params.get('company_id')))
    except Exception:  # noqa: BLE001
        logger.exception('[READER QUESTIONS] related answers failed')
        rows = []
    return Response({'results': [{'slug': r['slug'], 'title': r['title'], 'asked_at': r['asked_at']}
                                 for r in rows]})


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([InternalAwareAnonRateThrottle, UserRateThrottle, CompanyMatchThrottle])
def socrates_company_match(request):
    from core import company_match
    q = (request.query_params.get('q') or '').strip()[:company_match.MAX_CHARS + 1]
    try:
        out = company_match.match(q, _int(request.query_params.get('company_id')))
    except Exception:  # noqa: BLE001
        logger.exception('[COMPANY MATCH] failed')
        out = {'matches': [], 'not_covered': False, 'closest': None}
    return Response(out)
