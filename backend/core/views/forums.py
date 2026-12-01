"""
The company forums' index (/forums): the most active forums over a window,
a search by company name or ticker, and Join / Leave (follow). The rules
are core/forum_activity.py's; these views only read the request.

GET    /api/forums/active/?window=24h|3d|7d&sort=active|members|recent&page=N[&mine=1]
GET    /api/forums/search/?q=<name or ticker>
POST   /api/forums/<company_id>/membership/    join (follow)
DELETE /api/forums/<company_id>/membership/    leave
"""

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.forum_activity import (
    active_forums,
    clean_query,
    search_forums,
    set_membership,
    visible_companies,
)


@api_view(["GET"])
@permission_classes([AllowAny])
def forums_active(request):
    """One page of the most active forums in the window, with suggestions
    (forums to start) on the first page; `mine=1` lists the reader's own
    forums instead and needs a session."""
    params = request.query_params
    mine = params.get("mine") in ("1", "true")
    if mine and not request.user.is_authenticated:
        return Response(
            {"error": "Sign in to see the forums you follow."},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    page = active_forums(
        window=params.get("window"),
        sort=params.get("sort"),
        page=params.get("page", 1),
        user=request.user,
        mine=mine,
    )
    return Response(page.as_dict())


@api_view(["GET"])
@permission_classes([AllowAny])
def forums_search(request):
    """Forums by company name or ticker, exact ticker first."""
    raw = request.query_params.get("q", "")
    return Response(
        {
            "query": clean_query(raw),
            "results": search_forums(raw, user=request.user),
        }
    )


@api_view(["POST", "DELETE"])
@permission_classes([IsAuthenticated])
def forum_membership(request, company_id):
    """Join (POST) or leave (DELETE) a company's forum. Idempotent."""
    company = visible_companies(request.user).filter(id=company_id).first()
    if company is None:
        return Response(
            {"error": "Company not found"}, status=status.HTTP_404_NOT_FOUND
        )
    return Response(
        set_membership(request.user, company, joined=request.method == "POST")
    )
