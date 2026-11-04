"""
Tier entitlements - the single source of truth for what a plan unlocks.

Server-side enforcement for the paid platform tiers. Free and anonymous callers
get a truncated "teaser" payload rather than a hard 403, mirroring the pattern
already established by the open financings list (core/views/open_financings.py):
enough to see what exists, not enough to use it.
"""

import functools


# 'miner' is retired (2026-08-31) but kept in every mapping here: stored rows
# and Stripe metadata can still say 'miner', and a tier that resolves to nothing
# would silently drop a paying customer to Explorer. Prospector is the top
# investor tier now. Mining companies pay for editing rights on their own page
# instead, through CompanySubscription, which is not a tier at all.
PAID_TIERS = ('prospector', 'miner')

# Tiers are cumulative: Miner got everything Prospector gets.
TIER_RANK = {'explorer': 0, 'prospector': 1, 'miner': 2}

# The tool split is the substance of the paid tiers, so it is defined here once
# and read by the model's feature flags, the public tiers endpoint and the
# decorators on the views. Anything not listed is Prospector-and-up.
FREE_TOOLS = ('grade-ranker', 'sector-pulse')

# Empty since Miner was retired: Warrant Overhang Radar moved to Prospector,
# which now gets every tool. The tuple stays because the split is worth keeping
# ready — put a slug back here and it is Miner-only again, and re-add the tier's
# entry to TIER_PRICING.
MINER_TOOLS = ()

# Chat messages per day. 0 means unlimited.
# The early-access email of 2026-08-04 promised 'Unlimited on Prospector'.
# Explorer went 5 -> 3 on 2026-10-17: the owner's standing offer is a free
# tier of three Socrates questions a day for anyone who registers, with the
# paid tier switched on only when demand for more shows up. During the free
# beta the cap applies to every account that is not Stripe-backed or a
# superuser -- see chat_limit_for().
CHAT_LIMITS = {'explorer': 3, 'prospector': 0, 'miner': 0}

# Daily AI token cap per tier. 0 means unlimited — every tier, since
# 2026-10-09. The explorer cap (300k) was an anti-abuse backstop behind the
# message cap, sized when the meter counted only the uncached tail of each
# prompt (~150 tokens a question). The meter now records every prompt token,
# cached or not (~31k for a two-step question, up to ~225k for a 15-round
# one), so the backstop would have tripped before the 5-message cap. The
# message cap bounds the day's cost on its own: a question is bounded by
# MAX_TOOL_ROUNDS and max_tokens (worst case well under a dollar). Totals
# are still recorded, for reporting.
TOKEN_LIMITS = {'explorer': 0, 'prospector': 0, 'miner': 0}


def meets_tier(user, required='prospector') -> bool:
    """True if `user`'s effective tier is at or above `required`."""
    return TIER_RANK.get(resolve_effective_tier(user), 0) >= TIER_RANK.get(required, 1)

# How many rows a free caller sees in full before the teaser cuts in.
FREE_PREVIEW_COUNT = 3

# Trailing points kept for continuous time series. Cutting one to
# FREE_PREVIEW_COUNT leaves a chart too sparse to render as anything but
# broken, so series keep a recent window instead - clearly limited, still legible.
FREE_WINDOW_SIZE = 30

# A redacted row keeps only enough to identify its subject. Every other field
# is nulled out, so the shape stays stable for the frontend.
IDENTITY_FIELDS = frozenset({
    'id', 'financing_id', 'insider_number', 'slug', 'name', 'title', 'symbol', 'ticker', 'exchange',
    'ticker_symbol', 'company_id', 'company_slug', 'company_name',
    'company_ticker', 'company_exchange',
})


def resolve_effective_tier(user) -> str:
    """Return the tier `user` should be treated as right now.

    'explorer' for anonymous users and for anyone with no subscription row.
    Delegates to PlatformSubscription.effective_tier, which already handles
    superusers, lapsed paid plans and expired comp grants.

    During the free beta (settings.BETA_FREE_ACCESS) every authenticated user
    resolves to 'prospector'. This one override unlocks every tier_gated /
    requires_tier view, the CSV export, the financing teasers and the chat
    limits, because they all resolve tier through here. Anonymous callers still
    see the Explorer teasers — the gate that drives account creation stays.
    """
    from django.conf import settings

    from .models import PlatformSubscription

    if not user or not getattr(user, 'is_authenticated', False):
        return 'explorer'
    if getattr(settings, 'BETA_FREE_ACCESS', False):
        return 'prospector'
    try:
        return user.platform_subscription.effective_tier
    except PlatformSubscription.DoesNotExist:
        return 'explorer'


def chat_limit_for(user) -> int:
    """Messages a day for `user`'s Socrates chat. 0 means unlimited.

    Outside the beta this is CHAT_LIMITS by effective tier, comp grants
    included. During the free beta (settings.BETA_FREE_ACCESS) every account
    resolves to Prospector for the tools and the financings, but the chat cap
    does NOT follow that override: the free tier is three questions a day
    whoever you are, and only a Stripe-backed paid plan (the one live
    subscription) or a superuser gets its tier's limit. That is the owner's
    decision of 2026-10-17 -- registration stays the gate, the free tier
    stays free, and the paid tier is switched on when demand for more than
    three a day appears.
    """
    from django.conf import settings

    from .models import PlatformSubscription

    if not user or not getattr(user, 'is_authenticated', False):
        return CHAT_LIMITS['explorer']
    if getattr(user, 'is_superuser', False):
        return 0
    try:
        sub = user.platform_subscription
    except PlatformSubscription.DoesNotExist:
        sub = None
    if getattr(settings, 'BETA_FREE_ACCESS', False):
        if sub is not None and sub.stripe_subscription_id and sub.is_active:
            tier = 'prospector' if sub.tier == 'miner' else sub.tier
            return CHAT_LIMITS.get(tier, CHAT_LIMITS['explorer'])
        return CHAT_LIMITS['explorer']
    if sub is None:
        return CHAT_LIMITS['explorer']
    return CHAT_LIMITS.get(sub.effective_tier, CHAT_LIMITS['explorer'])


def is_paid(user) -> bool:
    """True if `user` is on a paid tier right now."""
    return resolve_effective_tier(user) in PAID_TIERS


def locked_row(row):
    """Redact one result row down to its identifying fields.

    Returns None for anything that isn't a dict - the caller drops those, since
    there's nothing meaningful left to show.
    """
    if not isinstance(row, dict):
        return None
    stub = {k: (v if k in IDENTITY_FIELDS else None) for k, v in row.items()}
    stub['is_locked'] = True
    return stub


def tier_gated(*, stub=(), truncate=(), window=(), requires='prospector',
               free_count=FREE_PREVIEW_COUNT, window_size=FREE_WINDOW_SIZE):
    """Truncate a tool's response for callers below Prospector.

    ``stub``     keys holding row lists whose rows carry identity fields. The
                 first `free_count` rows survive intact; the rest are redacted
                 to identity only, so the upgrade prompt can still name what's
                 being withheld.
    ``truncate`` keys holding discrete lists that can't be redacted
                 field-by-field. Everything past `free_count` is dropped.
    ``window``   keys holding a continuous time series. The most recent
                 `window_size` points are kept so the chart still renders.

    Gate every key that exposes the same subject. A tool returning parallel
    lists (say `series` and `summary`, one row per company) leaks the withheld
    rows through whichever list you forget.

    Apply this closest to the view function so it wraps *every* exit path,
    including the early ``return Response(cached)`` returns. Non-200 responses
    pass through untouched.

    The response dict is shallow-copied and gated lists are rebuilt rather than
    mutated, so gating a cache hit never writes back into the cached object.
    """
    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            response = view(request, *args, **kwargs)

            if meets_tier(getattr(request, 'user', None), requires):
                return response
            if getattr(response, 'status_code', 200) != 200:
                return response

            data = getattr(response, 'data', None)
            if not isinstance(data, dict):
                return response

            gated = dict(data)
            locked_total = 0

            for key in stub:
                rows = gated.get(key)
                if not isinstance(rows, list):
                    continue
                locked_total += max(0, len(rows) - free_count)
                kept = []
                for i, row in enumerate(rows):
                    if i < free_count:
                        kept.append(row)
                        continue
                    redacted = locked_row(row)
                    if redacted is not None:
                        kept.append(redacted)
                gated[key] = kept

            for key in truncate:
                rows = gated.get(key)
                if not isinstance(rows, list):
                    continue
                locked_total += max(0, len(rows) - free_count)
                gated[key] = rows[:free_count]

            for key in window:
                rows = gated.get(key)
                if not isinstance(rows, list):
                    continue
                # Deliberately not added to locked_total: these are datapoints
                # trimmed off a chart, not withheld results, and counting them
                # would have the banner claim "341 more results" for what is
                # really one company's price history.
                gated[key] = rows[-window_size:]

            gated['is_locked'] = True
            gated['required_tier'] = requires
            gated['preview_count'] = free_count
            gated['locked_count'] = locked_total

            response.data = gated
            return response

        return wrapper
    return decorator


def requires_tier(required='prospector'):
    """Hard-block a view for callers below `required`.

    Companion to ``tier_gated``, for *actions* rather than reads. Truncating a
    GET into a teaser is the house pattern and the better one, but there is no
    partial version of registering interest in a financing — the write either
    happens or it does not — so the honest answer is a 403 that names what is
    missing, rather than a half-completed action or a silently dropped one.

    Prefer ``tier_gated`` for anything that returns data. Reach for this only
    where a teaser is meaningless.

    Returns the structured payload the frontend already understands from the
    tool teasers, so an upgrade prompt can be rendered without special-casing.
    """
    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            user = getattr(request, 'user', None)
            if meets_tier(user, required):
                return view(request, *args, **kwargs)
            return upgrade_refusal(user, required)
        return wrapper
    return decorator


def upgrade_refusal(user, required='prospector'):
    """The 403 requires_tier answers. `code` is the house refusal code (the
    export limits answer {error: <sentence>, code}); `error` stays
    'upgrade_required' because older clients compare it, so the sentence is
    in `detail`."""
    from rest_framework.response import Response
    from rest_framework import status

    return Response(
        {
            'error': 'upgrade_required',
            'code': 'upgrade_required',
            'detail': (
                'This action is available on the Prospector plan and above.'
                if required == 'prospector'
                else f'This action requires the {required.title()} plan.'
            ),
            'required_tier': required,
            'current_tier': resolve_effective_tier(user),
            'is_locked': True,
        },
        status=status.HTTP_403_FORBIDDEN,
    )
