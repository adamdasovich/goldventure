"""
Socrates and the Press Release: "The Release and the Record"
(core/release_record.py has the rules).

A member's (private):
    GET  news-releases/<id>/record/        the card for one release, built now; a published one as published

Public (published cards only):
    GET  release-record/                   published cards, newest first
    GET  release-record/<release_id>/      one published card, with its corrections

The editor's (superusers only), one at a time as with answers:
    GET  admin/release-record/[?release=ID]   cards members opened, and the published; or one built for a look
    POST admin/release-record/<release_id>/publish/       {seen_hash}: rebuilt; 409 if it changed; 400 if a quote
                                                         is no longer in the stored text
    POST admin/release-record/<release_id>/withdraw/
    POST admin/release-record/<release_id>/corrections/   {text}
"""
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .. import release_record as rr
from ..models import NewsRelease, ReleaseRecord, ReleaseRecordCorrection
from ..permissions import IsSuperUser

CACHE_VERSION_KEY = 'release_record:version'
PUBLIC_TTL = 600
NOTHING = 'Nothing in this release that the record can be set beside.'


def _version() -> int:
    try:
        return int(cache.get(CACHE_VERSION_KEY) or 1)
    except Exception:  # noqa: BLE001
        return 1


def _bump() -> None:
    try:
        cache.set(CACHE_VERSION_KEY, _version() + 1, None)
    except Exception:  # noqa: BLE001
        pass


def _release(release_id):
    return (NewsRelease.objects.filter(pk=release_id).exclude(body_status='rejected')
            .select_related('company').first())


def _toronto(at):
    """An instant on Toronto's clock: the editor's page prints its first ten
    characters as the day, and in UTC a card published after 7 PM read as
    the next day's (drawn 2026-12-10)."""
    return timezone.localtime(at).isoformat() if at else None


def _public(rec: ReleaseRecord) -> dict:
    return {
        'card': rec.card,
        'published_at': _toronto(rec.published_at),
        'corrections': [{'date': timezone.localtime(c.created_at).date().isoformat(), 'text': c.text}
                        for c in rec.corrections.all()],
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def release_record_member(request, release_id):
    release = _release(release_id)
    if release is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    rec = ReleaseRecord.objects.filter(release=release).prefetch_related('corrections').first()
    if rec is not None and rec.status == 'published':
        ReleaseRecord.objects.filter(pk=rec.pk).update(requests=rec.requests + 1,
                                                       last_requested_at=timezone.now())
        return Response({**_public(rec), 'status': 'published'})
    card = rr.build(release)
    if card is None:
        return Response({'error': NOTHING}, status=status.HTTP_404_NOT_FOUND)
    now = timezone.now()
    with transaction.atomic():
        rec, created = ReleaseRecord.objects.select_for_update().get_or_create(
            release=release, defaults={'first_requested_by': request.user})
        rec.card, rec.card_hash, rec.built_at = card, rr.card_hash(card), now
        rec.requests += 1
        rec.last_requested_at = now
        if rec.status == 'withdrawn':
            rec.status = 'private'
        rec.save()
    return Response({'card': card, 'status': 'private', 'corrections': []})


@api_view(['GET'])
@permission_classes([AllowAny])
def release_record_list(request):
    key = f'release_record:list:v{_version()}'
    data = cache.get(key)
    if data is None:
        rows = (ReleaseRecord.objects.filter(status='published').select_related('release__company')
                .order_by('-published_at')[:200])
        data = {'results': [{
            'release_id': r.release_id,
            'company': r.release.company.name,
            'title': (r.card.get('release') or {}).get('title') or r.release.title,
            'date': r.release.release_date.isoformat(),
            'published_at': _toronto(r.published_at),
        } for r in rows]}
        cache.set(key, data, PUBLIC_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def release_record_public(request, release_id):
    key = f'release_record:one:{release_id}:v{_version()}'
    data = cache.get(key)
    if data is None:
        rec = (ReleaseRecord.objects.filter(release_id=release_id, status='published')
               .prefetch_related('corrections').first())
        data = _public(rec) if rec is not None else {}
        cache.set(key, data, PUBLIC_TTL)
    if not data:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    return Response(data)


# ---------------------------------------------------------------------------
# The editor's
# ---------------------------------------------------------------------------

def _row(rec: ReleaseRecord) -> dict:
    r = rec.release
    return {
        'release_id': rec.release_id,
        'company': {'id': r.company_id, 'name': r.company.name},
        'title': r.title,
        'date': r.release_date.isoformat(),
        'status': rec.status,
        'card': rec.card,
        'card_hash': rec.card_hash,
        'built_at': _toronto(rec.built_at),
        'requests': rec.requests,
        'last_requested_at': _toronto(rec.last_requested_at),
        'published_at': _toronto(rec.published_at),
        'corrections': [{'date': timezone.localtime(c.created_at).date().isoformat(), 'text': c.text}
                        for c in rec.corrections.all()],
    }


@api_view(['GET'])
@permission_classes([IsSuperUser])
def release_record_admin(request):
    one = request.query_params.get('release')
    if one:
        release = _release(one)
        if release is None:
            return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
        card = rr.build(release)
        if card is None:
            return Response({'error': NOTHING}, status=status.HTTP_404_NOT_FOUND)
        rec, _ = ReleaseRecord.objects.get_or_create(release=release)
        if rec.status != 'published':
            rec.card, rec.card_hash, rec.built_at = card, rr.card_hash(card), timezone.now()
            rec.save(update_fields=['card', 'card_hash', 'built_at', 'updated_at'])
        return Response({'one': _row(rec)})
    qs = ReleaseRecord.objects.select_related('release__company').prefetch_related('corrections')
    return Response({
        'requested': [_row(r) for r in qs.filter(status__in=('private', 'withdrawn'))
                      .order_by('-last_requested_at')[:60]],
        'published': [_row(r) for r in qs.filter(status='published').order_by('-published_at')[:60]],
    })


def _rec(release_id):
    return (ReleaseRecord.objects.filter(release_id=release_id).select_related('release__company')
            .prefetch_related('corrections').first())


@api_view(['POST'])
@permission_classes([IsSuperUser])
def release_record_publish(request, release_id):
    """Rebuilt before it is published: a card that changed since the editor
    read it is stored and refused (409); a quote no longer in the stored
    text refuses it (400)."""
    rec = _rec(release_id)
    if rec is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    if rec.status == 'published':
        return Response(_row(rec))
    release = rec.release
    card = rr.build(release)
    if card is None:
        return Response({'error': NOTHING}, status=status.HTTP_400_BAD_REQUEST)
    new_hash = rr.card_hash(card)
    if new_hash != str(request.data.get('seen_hash') or ''):
        rec.card, rec.card_hash, rec.built_at = card, new_hash, timezone.now()
        rec.save(update_fields=['card', 'card_hash', 'built_at', 'updated_at'])
        return Response({'error': 'The card changed when it was built again. Read it, then publish.',
                         'row': _row(_rec(release_id))}, status=status.HTTP_409_CONFLICT)
    missing = rr.still_verbatim(card, release)
    if missing:
        return Response({'error': 'A quote is no longer in the stored text.', 'quotes': missing},
                        status=status.HTTP_400_BAD_REQUEST)
    rec.card, rec.card_hash, rec.built_at = card, new_hash, timezone.now()
    rec.status = 'published'
    rec.published_at = timezone.now()
    rec.published_by = request.user
    rec.save()
    _bump()
    return Response(_row(_rec(release_id)))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def release_record_withdraw(request, release_id):
    rec = _rec(release_id)
    if rec is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    rec.status = 'withdrawn'
    rec.save(update_fields=['status', 'updated_at'])
    _bump()
    return Response(_row(_rec(release_id)))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def release_record_correction(request, release_id):
    rec = _rec(release_id)
    text = str(request.data.get('text') or '').strip()
    if rec is None or rec.status != 'published':
        return Response({'error': 'Only a published card takes a correction.'}, status=status.HTTP_400_BAD_REQUEST)
    if not text:
        return Response({'error': 'The correction is empty.'}, status=status.HTTP_400_BAD_REQUEST)
    ReleaseRecordCorrection.objects.create(record=rec, text=text, created_by=request.user)
    _bump()
    return Response(_row(_rec(release_id)))
