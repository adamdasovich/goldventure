"""
The company forums' index (/forums, 2026-12-01): which forums are most
active over a recent window, a search by company name or ticker, and
membership ("Join" = follow).

Every company has one forum, the real-time discussion on its profile's
Community Forum tab (ForumDiscussion / ForumMessage, core/consumers.py).
There was no index of them and no way to follow one. When this was built
the forums were all but unused: 372 discussions, 12 messages ever, all from
one staff account, none in the last 7 days. So the most-active list is
usually short or empty, and `suggestions` stands beside it: the companies
with the most press releases in the same window, the forums people are most
likely to have something to say in (the owner's choice, 2026-12-01). The
page labels them as such; they are never mixed into the ranked list.

Activity, per company over the window, deleted messages left out:
  posts         messages that start a thread (reply_to is null)
  comments      replies (reply_to set)
  participants  distinct authors
  score = posts * W['posts'] + comments * W['comments']
          + participants * W['participants']
with W = ACTIVITY_WEIGHTS. Participants weigh most: ten people saying one
thing each is a livelier forum than one person posting ten times.
Adjust the weights here; nothing else reads them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Case, Count, IntegerField, Max, Q, Value, When
from django.utils import timezone

from core.models import Company, ForumMembership, ForumMessage, NewsRelease

WINDOWS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "3d": timedelta(days=3),
    "7d": timedelta(days=7),
}
DEFAULT_WINDOW = "7d"

ACTIVITY_WEIGHTS: dict[str, float] = {
    "posts": 1.0,
    "comments": 0.5,
    "participants": 2.0,
}

SORTS = ("active", "members", "recent")
DEFAULT_SORT = "active"

PAGE_SIZE = 20
SEARCH_LIMIT = 10
# Companies a search reads before its final order (search_forums).
SEARCH_CANDIDATES = 200
SUGGESTION_LIMIT = 10
QUERY_MAX_CHARS = 50
# Seconds the user-independent rows are kept; a join or leave bumps the
# version, so member counts are never older than a membership change.
CACHE_SECONDS = 60
_VERSION_KEY = "forum_activity_version"

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def score(posts: int, comments: int, participants: int, weights: dict[str, float] | None = None) -> float:
    """The activity score of one forum over a window (module docstring)."""
    w = weights or ACTIVITY_WEIGHTS
    return round(
        posts * w["posts"] + comments * w["comments"] + participants * w["participants"],
        2,
    )


def parse_window(value: str | None) -> str:
    return value if value in WINDOWS else DEFAULT_WINDOW


def parse_sort(value: str | None) -> str:
    return value if value in SORTS else DEFAULT_SORT


def clean_query(raw: str | None) -> str:
    """A search box's text as the search reads it: control characters out,
    whitespace collapsed, a leading "$" (a ticker written as a cashtag)
    dropped, at most QUERY_MAX_CHARS. Empty means no search."""
    if not raw:
        return ""
    q = _CONTROL_CHARS.sub(" ", str(raw))
    q = " ".join(q.split())
    q = q.lstrip("$").strip()
    return q[:QUERY_MAX_CHARS]


def visible_companies(user=None):
    """The companies the directory shows this reader: active, not
    soft-deleted, approved unless a superuser asks (CompanyViewSet's
    _visible_companies; the same rule, so a forum is listed exactly where
    its company is)."""
    qs = Company.objects.filter(is_active=True, is_deleted=False)
    if not (user is not None and getattr(user, "is_superuser", False)):
        qs = qs.filter(approval_status="approved")
    return qs


def _logo(company) -> str:
    if company.logo_file:
        try:
            return f"{settings.SITE_URL.rstrip('/')}/{settings.MEDIA_URL.strip('/')}/{company.logo_file.name}"
        except Exception:  # noqa: BLE001 - a broken file reference falls back
            pass
    return company.logo_url or ""


@dataclass
class Activity:
    posts: int = 0
    comments: int = 0
    participants: int = 0
    last_in_window: datetime | None = None

    @property
    def score(self) -> float:
        return score(self.posts, self.comments, self.participants)


def window_start(window: str, now: datetime | None = None) -> datetime:
    return (now or timezone.now()) - WINDOWS[parse_window(window)]


# The messages the profile's Community Forum tab can show: not deleted, in
# an open discussion (get_company_discussion takes the newest one not
# archived; core/consumers.py refuses an inactive one). Messages left in an
# archived or inactive thread neither rank a forum nor date its "last
# message" (code review, 2026-12-01).
LIVE_MESSAGES = Q(is_deleted=False, discussion__is_active=True, discussion__is_archived=False)


def activity_by_company(since: datetime, company_ids=None) -> dict[int, Activity]:
    """Each company's forum activity since `since`."""
    qs = ForumMessage.objects.filter(LIVE_MESSAGES, created_at__gte=since)
    if company_ids is not None:
        qs = qs.filter(discussion__company_id__in=list(company_ids))
    rows = qs.values("discussion__company_id").annotate(
        posts=Count("id", filter=Q(reply_to__isnull=True)),
        comments=Count("id", filter=Q(reply_to__isnull=False)),
        participants=Count("user", distinct=True),
        last=Max("created_at"),
    )
    return {
        r["discussion__company_id"]: Activity(r["posts"], r["comments"], r["participants"], r["last"])
        for r in rows
    }


def last_active(company_ids) -> dict[int, datetime]:
    """Each company's newest message ever (not only in the window)."""
    rows = (
        ForumMessage.objects.filter(LIVE_MESSAGES, discussion__company_id__in=list(company_ids))
        .values("discussion__company_id")
        .annotate(last=Max("created_at"))
    )
    return {r["discussion__company_id"]: r["last"] for r in rows}


def member_counts(company_ids) -> dict[int, int]:
    rows = (
        ForumMembership.objects.filter(company_id__in=list(company_ids))
        .values("company_id")
        .annotate(n=Count("id"))
    )
    return {r["company_id"]: r["n"] for r in rows}


def joined_ids(user, company_ids=None) -> set[int]:
    if user is None or not getattr(user, "is_authenticated", False):
        return set()
    qs = ForumMembership.objects.filter(user=user)
    if company_ids is not None:
        qs = qs.filter(company_id__in=list(company_ids))
    return set(qs.values_list("company_id", flat=True))


def _row(company, act: Activity | None, last: datetime | None, members: int) -> dict:
    act = act or Activity()
    return {
        "company_id": company.id,
        "name": company.name,
        "ticker": company.ticker_symbol or "",
        "exchange": company.exchange or "",
        "logo_url": _logo(company),
        "profile_path": company.profile_path,
        "forum_path": f"{company.profile_path}?tab=forum",
        "posts": act.posts,
        "comments": act.comments,
        "participants": act.participants,
        "members": members,
        "score": act.score,
        "last_active": last.isoformat() if last else None,
    }


def sort_rows(rows: list[dict], sort: str) -> list[dict]:
    """In place and returned. Every order ends on the name, so a page is
    stable from one request to the next."""
    sort = parse_sort(sort)
    by_name = lambda r: r["name"].lower()  # noqa: E731
    rows.sort(key=by_name)
    if sort == "recent":
        rows.sort(key=lambda r: r["last_active"] or "", reverse=True)
    elif sort == "members":
        rows.sort(key=lambda r: (r["members"], r["score"]), reverse=True)
    else:
        rows.sort(key=lambda r: (r["score"], r["last_active"] or ""), reverse=True)
    return rows


def _version() -> int:
    return cache.get(_VERSION_KEY) or 0


def bump_version() -> None:
    try:
        cache.incr(_VERSION_KEY)
    except ValueError:
        cache.set(_VERSION_KEY, 1, None)


def _active_rows(window: str, user=None) -> list[dict]:
    """Every visible company with activity in the window, unsorted. Shared
    by every reader of the same visibility, so cached."""
    superuser = bool(user is not None and getattr(user, "is_superuser", False))
    key = f"forums_active_{window}_{int(superuser)}_{_version()}"
    rows = cache.get(key)
    if rows is not None:
        return rows
    acts = activity_by_company(window_start(window))
    companies = {c.id: c for c in visible_companies(user).filter(id__in=list(acts))}
    lasts = last_active(companies)
    members = member_counts(companies)
    rows = [
        _row(c, acts.get(cid), lasts.get(cid), members.get(cid, 0))
        for cid, c in companies.items()
        if acts[cid].score > 0
    ]
    cache.set(key, rows, CACHE_SECONDS)
    return rows


def suggestions(window: str, exclude: set[int], user=None, limit: int = SUGGESTION_LIMIT) -> list[dict]:
    """The companies with the most press releases in the window, as forums
    to start (module docstring). A window shorter than a day reads as the
    releases dated today and yesterday (release_date is a Toronto day)."""
    since_day = timezone.localtime(window_start(window)).date()
    counts = (
        NewsRelease.objects.filter(release_date__gte=since_day, company__in=visible_companies(user))
        .exclude(company_id__in=list(exclude))
        .values("company_id")
        .annotate(n=Count("id"), newest=Max("release_date"))
        .order_by("-n", "-newest", "company_id")[:limit]
    )
    counts = list(counts)
    ids = [r["company_id"] for r in counts]
    companies = {c.id: c for c in Company.objects.filter(id__in=ids)}
    lasts = last_active(ids)
    members = member_counts(ids)
    out = []
    for r in counts:
        c = companies.get(r["company_id"])
        if c is None:
            continue
        row = _row(c, None, lasts.get(c.id), members.get(c.id, 0))
        row["releases"] = r["n"]
        out.append(row)
    return out


@dataclass
class Page:
    window: str
    sort: str
    page: int
    total: int
    results: list[dict] = field(default_factory=list)
    suggestions: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "window": self.window,
            "sort": self.sort,
            "page": self.page,
            "page_size": PAGE_SIZE,
            "total": self.total,
            "has_more": self.page * PAGE_SIZE < self.total,
            "results": self.results,
            "suggestions": self.suggestions,
            "weights": ACTIVITY_WEIGHTS,
        }


def _mark_joined(rows: list[dict], joined: set[int]) -> list[dict]:
    return [{**r, "joined": r["company_id"] in joined} for r in rows]


def active_forums(window=None, sort=None, page=1, user=None, mine=False) -> Page:
    """One page of the list. `mine`: the reader's own forums, whatever their
    activity, with the window's counts; otherwise the forums active in the
    window. Suggestions come with the first page of the active list only."""
    window = parse_window(window)
    sort = parse_sort(sort)
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1

    if mine:
        ids = joined_ids(user)
        companies = {c.id: c for c in visible_companies(user).filter(id__in=list(ids))}
        acts = activity_by_company(window_start(window), companies)
        lasts = last_active(companies)
        members = member_counts(companies)
        rows = [_row(c, acts.get(cid), lasts.get(cid), members.get(cid, 0)) for cid, c in companies.items()]
    else:
        rows = [dict(r) for r in _active_rows(window, user)]

    sort_rows(rows, sort)
    total = len(rows)
    start = (page - 1) * PAGE_SIZE
    shown = rows[start:start + PAGE_SIZE]
    joined = joined_ids(user)

    extra: list[dict] = []
    if not mine and page == 1:
        extra = _mark_joined(suggestions(window, {r["company_id"] for r in rows}, user), joined)

    return Page(window, sort, page, total, _mark_joined(shown, joined), extra)


def _rank(company, q: str) -> int:
    """Search order: exact ticker, ticker prefix, name prefix, a word of the
    name starting with it, the name containing it, then the rest (a former
    name)."""
    ql = q.lower()
    ticker = (company.ticker_symbol or "").lower()
    name = company.name.lower()
    if ticker and ticker == ql:
        return 0
    if ticker and ticker.startswith(ql):
        return 1
    if name.startswith(ql):
        return 2
    if any(word.startswith(ql) for word in re.split(r"[\s\-.,&()]+", name)):
        return 3
    if ql in name:
        return 4
    return 5


def search_forums(raw_query, user=None, limit: int = SEARCH_LIMIT) -> list[dict]:
    """Forums by company name (or a former name) or ticker, case-insensitive
    and partial; ranked by _rank, then by members, then by name."""
    q = clean_query(raw_query)
    if not q:
        return []
    # Ordered in the database by the same tiers as _rank before the cut:
    # cut first, a short query that matches more than SEARCH_CANDIDATES
    # names kept the first of them by name, and an exact ticker whose name
    # sorts late was never ranked (code review, 2026-12-01). "A word of the
    # name" is approximated here by a space before it; _rank decides it
    # exactly on what is kept.
    tier = Case(
        When(ticker_symbol__iexact=q, then=Value(0)),
        When(ticker_symbol__istartswith=q, then=Value(1)),
        When(name__istartswith=q, then=Value(2)),
        When(name__icontains=" " + q, then=Value(3)),
        When(name__icontains=q, then=Value(4)),
        default=Value(5),
        output_field=IntegerField(),
    )
    candidates = list(
        visible_companies(user)
        .filter(Company.name_q(q) | Q(ticker_symbol__icontains=q))
        .annotate(search_tier=tier)
        .order_by("search_tier", "name", "id")[:SEARCH_CANDIDATES]
    )
    ids = [c.id for c in candidates]
    members = member_counts(ids)
    candidates.sort(key=lambda c: (_rank(c, q), -members.get(c.id, 0), c.name.lower()))
    top = candidates[:limit]
    top_ids = [c.id for c in top]
    lasts = last_active(top_ids)
    acts = activity_by_company(window_start(DEFAULT_WINDOW), top_ids)
    joined = joined_ids(user, top_ids)
    return _mark_joined(
        [_row(c, acts.get(c.id), lasts.get(c.id), members.get(c.id, 0)) for c in top],
        joined,
    )


def set_membership(user, company, joined: bool) -> dict:
    """Join or leave; idempotent either way. Returns the state and the
    forum's member count after it."""
    if joined:
        ForumMembership.objects.get_or_create(user=user, company=company)
    else:
        ForumMembership.objects.filter(user=user, company=company).delete()
    bump_version()
    return {
        "company_id": company.id,
        "joined": joined,
        "members": ForumMembership.objects.filter(company=company).count(),
    }
