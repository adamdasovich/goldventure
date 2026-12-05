"""
Phrase of the Week (core/phrase_of_the_week.py has the rules).

Public:
    GET  phrase-of-the-week/                          published entries, newest first, and the latest whole
    GET  phrase-of-the-week/<YYYY-MM-DD>/             one published entry
    GET  phrase-of-the-week/<YYYY-MM-DD>/rows/<key>/  the rows behind one of its figures

The editor's (superusers only):
    GET   admin/phrase-of-the-week/?week=YYYY-MM-DD   the week's draft or entry, the practices, the history
    POST  admin/phrase-of-the-week/draft/             {week, practice?}: make or re-run the week's draft
    PATCH admin/phrase-of-the-week/<id>/              {example}
    POST  admin/phrase-of-the-week/<id>/publish/      {seen_hash}: re-runs the figures; 409 if any moved
    POST  admin/phrase-of-the-week/<id>/withdraw/
    POST  admin/phrase-of-the-week/<id>/corrections/  {text}
    GET   admin/phrase-of-the-week/<id>/post-x/       the post's text
    POST  admin/phrase-of-the-week/<id>/post-x/       posts it once (under the Friday post when it exists)
"""
from datetime import date

from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .. import phrase_of_the_week as pw
from ..models import PhraseOfTheWeek
from ..permissions import IsSuperUser
from ..trading_calendar import today_et

PUBLIC_TTL = 600
CANDIDATES_TTL = 600


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Public
# ---------------------------------------------------------------------------

@api_view(['GET'])
@permission_classes([AllowAny])
def phrase_week_list(request):
    key = f'phrase_week:list:v{pw.cache_version()}'
    data = cache.get(key)
    if data is None:
        entries = list(PhraseOfTheWeek.objects.filter(status='published')
                       .prefetch_related('corrections').order_by('-week_ending')[:104])
        data = {
            'results': [{
                'week_ending': e.week_ending.isoformat(),
                'title': (e.rendered or {}).get('title', ''),
                'phrase': (e.rendered or {}).get('phrase', ''),
                'published_at': e.published_at.isoformat() if e.published_at else None,
            } for e in entries],
            'latest': pw.public_entry(entries[0]) if entries else None,
        }
        cache.set(key, data, PUBLIC_TTL)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def phrase_week_detail(request, week):
    day = _day(week)
    if day is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    key = f'phrase_week:detail:{day}:v{pw.cache_version()}'
    data = cache.get(key)
    if data is None:
        entry = pw.published(day)
        data = pw.public_entry(entry) if entry is not None else {}
        cache.set(key, data, PUBLIC_TTL)
    if not data:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    return Response(data)


@api_view(['GET'])
@permission_classes([AllowAny])
def phrase_week_rows(request, week, figure):
    day = _day(week)
    entry = pw.published(day) if day else None
    figures = ((entry.figures or {}).get('figures') or {}) if entry else {}
    if entry is None or figure not in figures:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    rows = pw.rows_of(entry.figures, figure)
    return Response({'figure': figure, 'display': figures[figure].get('display'), 'rows': rows})


# ---------------------------------------------------------------------------
# The editor's
# ---------------------------------------------------------------------------

def _candidates(week):
    key = f'phrase_week:cands:{week}:v{pw.cache_version()}'
    data = cache.get(key)
    if data is None:
        data = pw.candidates(week)
        cache.set(key, data, CANDIDATES_TTL)
    return data


def _payload(entry):
    if entry is None:
        return None
    result = entry.figures or {}
    rendered = entry.rendered if entry.status == 'published' and entry.rendered else \
        (pw.render(entry.practice, result, entry.example) if entry.practice in pw.PRACTICES else {})
    x_text = ''
    if entry.practice in pw.PRACTICES and result.get('figures'):
        try:
            x_text = pw.x_text(entry)
        except Exception:  # noqa: BLE001
            x_text = ''
    return {
        'id': entry.id,
        'week_ending': entry.week_ending.isoformat(),
        'practice': entry.practice,
        'status': entry.status,
        'example': entry.example,
        'default_example': pw.PRACTICES[entry.practice].example if entry.practice in pw.PRACTICES else '',
        'rendered': rendered,
        'figures': result.get('figures') or {},
        'sets': result.get('sets') or {},
        'figures_hash': entry.figures_hash,
        'figures_at': entry.figures_at.isoformat() if entry.figures_at else None,
        'guards': pw.guards(entry, figures=result),
        'published_at': entry.published_at.isoformat() if entry.published_at else None,
        'x_post_id': entry.x_post_id or None,
        'x_text': x_text,
        'corrections': [{'id': c.id, 'date': c.created_at.date().isoformat(), 'text': c.text}
                        for c in entry.corrections.all()],
        'page_url': pw.page_url(entry.week_ending),
    }


@api_view(['GET'])
@permission_classes([IsSuperUser])
def phrase_week_admin(request):
    today = today_et()
    default_week = pw.friday_on_or_after(today)
    week = _day(request.query_params.get('week')) or default_week
    if week.weekday() != 4:
        return Response({'error': 'The week is named by its Friday.'}, status=status.HTTP_400_BAD_REQUEST)
    entry = PhraseOfTheWeek.objects.filter(week_ending=week).prefetch_related('corrections').first()
    history = [{'id': e.id, 'week_ending': e.week_ending.isoformat(), 'practice': e.practice,
                'status': e.status, 'published_at': e.published_at.isoformat() if e.published_at else None}
               for e in PhraseOfTheWeek.objects.order_by('-week_ending')[:30]]
    return Response({
        'week': week.isoformat(),
        'default_week': default_week.isoformat(),
        'week_start': pw.week_window(week)[0].isoformat(),
        'entry': _payload(entry),
        'candidates': _candidates(week),
        'history': history,
        'example_label': pw.EXAMPLE_LABEL,
        'min_rows': pw.MIN_ROWS,
        'min_companies': pw.MIN_COMPANIES,
        'min_record_rows': pw.MIN_RECORD_ROWS,
    })


@api_view(['POST'])
@permission_classes([IsSuperUser])
def phrase_week_admin_draft(request):
    week = _day(request.data.get('week'))
    if week is None or week.weekday() != 4:
        return Response({'error': 'The week is named by its Friday.'}, status=status.HTTP_400_BAD_REQUEST)
    practice = request.data.get('practice') or None
    if practice is not None and practice not in pw.PRACTICES:
        return Response({'error': 'Unknown practice.'}, status=status.HTTP_400_BAD_REQUEST)
    existing = PhraseOfTheWeek.objects.filter(week_ending=week).first()
    if existing is not None and existing.status == 'published':
        return Response({'error': 'That week is published.'}, status=status.HTTP_409_CONFLICT)
    entry = pw.make_draft(week, practice)
    if entry is None:
        return Response({'error': 'No practice qualifies this week.'}, status=status.HTTP_400_BAD_REQUEST)
    return Response(_payload(entry))


def _entry(entry_id):
    return PhraseOfTheWeek.objects.filter(pk=entry_id).prefetch_related('corrections').first()


@api_view(['PATCH'])
@permission_classes([IsSuperUser])
def phrase_week_admin_entry(request, entry_id):
    entry = _entry(entry_id)
    if entry is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    if entry.status == 'published':
        return Response({'error': 'A published entry is changed by a correction.'},
                        status=status.HTTP_409_CONFLICT)
    if 'example' in request.data:
        entry.example = str(request.data.get('example') or '').strip()[:1200]
        entry.save(update_fields=['example', 'updated_at'])
    return Response(_payload(entry))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def phrase_week_admin_publish(request, entry_id):
    entry = _entry(entry_id)
    if entry is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    try:
        entry = pw.publish(entry, str(request.data.get('seen_hash') or ''), request.user)
    except pw.FiguresChanged:
        return Response({'error': 'A figure moved when the queries ran again. Read the new figures, then '
                                  'publish.', 'entry': _payload(_entry(entry_id))},
                        status=status.HTTP_409_CONFLICT)
    except pw.Blocked as b:
        return Response({'error': 'A check failed.', 'problems': b.problems, 'entry': _payload(_entry(entry_id))},
                        status=status.HTTP_400_BAD_REQUEST)
    return Response(_payload(_entry(entry.id)))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def phrase_week_admin_withdraw(request, entry_id):
    entry = _entry(entry_id)
    if entry is None:
        return Response({'error': 'Not found.'}, status=status.HTTP_404_NOT_FOUND)
    pw.withdraw(entry)
    return Response(_payload(_entry(entry_id)))


@api_view(['POST'])
@permission_classes([IsSuperUser])
def phrase_week_admin_correction(request, entry_id):
    entry = _entry(entry_id)
    if entry is None or entry.status != 'published':
        return Response({'error': 'Only a published entry takes a correction.'},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        pw.add_correction(entry, request.data.get('text'), request.user)
    except ValueError:
        return Response({'error': 'The correction is empty.'}, status=status.HTTP_400_BAD_REQUEST)
    return Response(_payload(_entry(entry_id)))


@api_view(['GET', 'POST'])
@permission_classes([IsSuperUser])
def phrase_week_admin_post_x(request, entry_id):
    """The editor's click, for an entry published after the Friday post went
    out (or with the autopost off). Under the Friday post when it exists."""
    from ..models import WeeklyIndustryReport
    from ..social import x_client
    entry = _entry(entry_id)
    if entry is None or entry.status != 'published':
        return Response({'error': 'Only a published entry is posted.'}, status=status.HTTP_400_BAD_REQUEST)
    report = WeeklyIndustryReport.objects.filter(week_ending=entry.week_ending).first()
    reply_to = (report.x_post_id if report is not None else '') or ''
    if request.method == 'GET':
        return Response({'text': pw.x_text(entry), 'x_post_id': entry.x_post_id or None,
                         'reply_to': reply_to or None, 'configured': x_client.is_configured()})
    if entry.x_post_id:
        return Response({'error': 'Already posted.', 'x_post_id': entry.x_post_id},
                        status=status.HTTP_409_CONFLICT)
    try:
        post_id = pw.post_to_x(entry, reply_to=reply_to)
    except x_client.XNotConfigured as e:
        return Response({'error': str(e)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    except (x_client.XPostError, ValueError) as e:
        return Response({'error': str(e)}, status=status.HTTP_502_BAD_GATEWAY)
    return Response({'text': pw.x_text(entry), 'x_post_id': post_id, 'reply_to': reply_to or None})
