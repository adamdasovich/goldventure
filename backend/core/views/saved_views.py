"""
Saved tool views (2026-12-02): a member's tool pages as they set them up.

    GET    /api/account/saved-views/        newest first
    POST   /api/account/saved-views/        {path, title, tool?}; the same path again updates its title
    DELETE /api/account/saved-views/<id>/

A path is one of this site's tool pages with its query (the tools read their
filters from the address), never a full address: the dashboard links it as
it is stored, so anything else would be an open redirect.
"""

import re

from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models.users import SavedView

# The pages whose filters live in the address.
ALLOWED_PREFIXES = ('/investor-tools/', '/insiders', '/open-financings', '/closed-financings',
                    '/companies', '/indexes/', '/news')
PATH_RE = re.compile(r'^/[A-Za-z0-9\-_/]*(\?[^\s#]*)?$')


def clean_path(raw) -> str:
    """The path as stored, or '' when it is not one of ours."""
    path = (raw or '').strip()
    if not path or len(path) > 500 or path.startswith('//') or not PATH_RE.match(path):
        return ''
    if not path.startswith(ALLOWED_PREFIXES):
        return ''
    return path


def _row(v: SavedView) -> dict:
    return {'id': v.id, 'path': v.path, 'title': v.title, 'tool': v.tool,
            'created_at': v.created_at.isoformat()}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def saved_views(request):
    user = request.user
    if request.method == 'GET':
        return Response({'results': [_row(v) for v in SavedView.objects.filter(user=user)]})

    path = clean_path(request.data.get('path'))
    if not path:
        return Response({'error': 'That page cannot be saved.'}, status=status.HTTP_400_BAD_REQUEST)
    title = re.sub(r'\s+', ' ', str(request.data.get('title') or '')).strip()[:200] or path
    tool = re.sub(r'[^a-z0-9\-]', '', str(request.data.get('tool') or '').lower())[:60]

    existing = SavedView.objects.filter(user=user, path=path).first()
    if existing:
        existing.title = title
        existing.save(update_fields=['title'])
        return Response(_row(existing))
    if SavedView.objects.filter(user=user).count() >= SavedView.MAX_PER_USER:
        return Response({'error': f'You can keep {SavedView.MAX_PER_USER} saved views. '
                                  'Remove one on your dashboard first.'},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        with transaction.atomic():
            view = SavedView.objects.create(user=user, path=path, title=title, tool=tool)
    except IntegrityError:
        # The same path saved twice at once: the other request made it.
        view = SavedView.objects.get(user=user, path=path)
    return Response(_row(view), status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def saved_view_detail(request, view_id):
    deleted, _ = SavedView.objects.filter(user=request.user, pk=view_id).delete()
    if not deleted:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(status=status.HTTP_204_NO_CONTENT)
