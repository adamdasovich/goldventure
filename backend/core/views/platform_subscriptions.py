"""
API Views for Platform User Subscriptions.
Handles checkout, status, cancellation, billing portal, and webhooks.
"""

import logging
from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response

from ..entitlements import CHAT_LIMITS, FREE_TOOLS, MINER_TOOLS
from ..models import PlatformSubscription, PlatformSubscriptionInvoice
from ..security_utils import validate_checkout_redirect
from ..platform_stripe_service import (
    PlatformStripeService,
    process_platform_webhook,
    TIER_PRICING,
    TRIAL_DAYS,
)

logger = logging.getLogger(__name__)


@api_view(['GET'])
@permission_classes([AllowAny])
def platform_subscription_tiers(request):
    """
    GET /api/platform/tiers/
    Public endpoint returning available subscription tiers and pricing.

    Investor plans only. The company plan is not a tier — it buys editing
    rights on one company's page, not access to this platform — and lives at
    /api/company/plan/.
    """
    def money(cents):
        """$10 / $100 - whole dollars, since every plan is priced that way."""
        return f"${cents // 100:,}"

    prospector = TIER_PRICING['prospector']

    tiers = [
        {
            'id': 'explorer',
            'name': 'Explorer',
            'tagline': 'Get started with mining intelligence',
            'monthly_price_cents': 0,
            'annual_price_cents': 0,
            'monthly_price': 'Free',
            'annual_price': 'Free',
            'trial_days': 0,
            'features': {
                'daily_chat_limit': CHAT_LIMITS['explorer'],
                'investor_tools': list(FREE_TOOLS),
            }
        },
        {
            'id': 'prospector',
            'name': 'Prospector',
            'tagline': 'Full access for serious investors',
            'monthly_price_cents': prospector['month'],
            'annual_price_cents': prospector['year'],
            'monthly_price': money(prospector['month']),
            'annual_price': money(prospector['year']),
            'annual_savings': money(prospector['month'] * 12 - prospector['year']),
            'trial_days': TRIAL_DAYS,
            'features': {
                'daily_chat_limit': CHAT_LIMITS['prospector'],
                # MINER_TOOLS is empty since Miner was retired, so this excludes
                # nothing — Prospector has every tool.
                'investor_tools': {'excludes': list(MINER_TOOLS)},
            }
        },
    ]
    return Response({'tiers': tiers})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def platform_subscription_status(request):
    """
    GET /api/platform/subscription/
    Get the current user's subscription status and feature flags.
    """
    user = request.user
    try:
        sub = PlatformSubscription.objects.get(user=user)
        data = {
            'tier': sub.tier,
            'effective_tier': sub.effective_tier,
            # Local check only - no Stripe round-trip on a hot endpoint. Lets
            # the pricing page stop promising a trial to returning customers,
            # who no longer get one at checkout.
            'trial_eligible': not PlatformStripeService.has_used_trial(user),
            'status': sub.status,
            'is_active': sub.is_active,
            'plan_interval': sub.plan_interval,
            'price_cents': sub.price_cents,
            # Is there a Stripe customer behind this row at all? A comp grant
            # has none, so the pricing page must not offer those users a
            # billing portal that can only 404 at them.
            'has_billing_account': bool(sub.stripe_customer_id),
            'trial_end': sub.trial_end.isoformat() if sub.trial_end else None,
            'current_period_end': sub.current_period_end.isoformat() if sub.current_period_end else None,
            'cancel_at_period_end': sub.cancel_at_period_end,
            'features': sub.features,
        }
    except PlatformSubscription.DoesNotExist:
        # User has no subscription record -> explorer
        data = {
            'tier': 'explorer',
            'effective_tier': 'explorer',
            # No record at all means no prior Stripe subscription.
            'trial_eligible': True,
            'has_billing_account': False,
            'status': 'active',
            'is_active': True,
            'plan_interval': None,
            'price_cents': 0,
            'trial_end': None,
            'current_period_end': None,
            'cancel_at_period_end': False,
            'features': {
                'tier': 'explorer',
                'daily_chat_limit': CHAT_LIMITS['explorer'],
                'investor_tools': list(FREE_TOOLS),
                'miner_only_tools': list(MINER_TOOLS),
            }
        }

    return Response(data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def platform_create_checkout(request):
    """
    POST /api/platform/checkout/
    Body: { "tier": "prospector", "interval": "month"|"year" }
    Creates a Stripe Checkout Session and returns the URL.

    Validated against TIER_PRICING rather than a hardcoded list, so retiring a
    tier (Miner, 2026-08-31) closes its checkout in the same edit that removes
    its price, instead of leaving a purchasable plan with no price behind it.
    """
    if getattr(settings, 'BETA_FREE_ACCESS', False):
        return Response(
            {'error': 'beta_free_access',
             'detail': 'The platform is free during the beta — no subscription needed.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE
        )

    tier = request.data.get('tier')
    interval = request.data.get('interval', 'month')

    if tier not in TIER_PRICING:
        return Response(
            {'error': f'Invalid tier. Must be one of: {", ".join(sorted(TIER_PRICING))}.'},
            status=status.HTTP_400_BAD_REQUEST
        )
    if interval not in ('month', 'year'):
        return Response(
            {'error': 'Invalid interval. Must be "month" or "year".'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not PlatformStripeService.is_configured():
        return Response(
            {'error': 'Payment processing is not configured.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE
        )

    # Block only a *real* Stripe subscription. A comp grant from
    # grant_free_month() also reads as an active paid tier, and until
    # 2026-08-31 that alone was enough to refuse checkout — while the billing
    # portal this points them at 404s for exactly those users, because a comp
    # carries no Stripe customer. Every comped early-access reader was
    # therefore unable to pay us anything. They upgrade through a normal
    # checkout instead; the webhook overwrites the comp row with the real
    # subscription.
    #
    # "Live" is not the same as "active": a past_due subscription is not active,
    # because the card failed, but it still exists in Stripe. Testing is_active
    # alone let that customer check out again and end up paying for two. Only a
    # subscription Stripe considers finished may be replaced with a new one.
    from ..company_access import DEAD_SUBSCRIPTION_STATUSES

    try:
        existing = PlatformSubscription.objects.get(user=request.user)
        if (
            existing.stripe_subscription_id
            and existing.status not in DEAD_SUBSCRIPTION_STATUSES
        ):
            return Response(
                {'error': 'You already have a subscription. Use the billing portal to '
                          'change plans or update your payment method.'},
                status=status.HTTP_400_BAD_REQUEST
            )
    except PlatformSubscription.DoesNotExist:
        pass

    # base_url is caller-supplied and ends up as the Stripe redirect target, so
    # it has to resolve to an origin we control. Unvalidated, this drops a
    # paying customer wherever the caller likes, straight off a real checkout.
    base_url = request.data.get('base_url', 'https://juniorminingintelligence.com')
    ok, reason = validate_checkout_redirect(base_url)
    if not ok:
        logger.warning(
            f"Rejected base_url from user {request.user.id}: {reason} ({base_url!r})"
        )
        return Response({'error': 'Invalid base_url'}, status=status.HTTP_400_BAD_REQUEST)

    base_url = base_url.rstrip('/')
    success_url = f"{base_url}/pricing?success=true&session_id={{CHECKOUT_SESSION_ID}}"
    cancel_url = f"{base_url}/pricing?canceled=true"

    try:
        session = PlatformStripeService.create_checkout_session(
            user=request.user,
            tier=tier,
            interval=interval,
            success_url=success_url,
            cancel_url=cancel_url,
        )
        return Response({
            'checkout_url': session.url,
            'session_id': session.id,
        })
    except Exception as e:
        logger.error(f"Platform checkout error: {str(e)}")
        return Response(
            {'error': 'Failed to create checkout session. Please try again.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def platform_confirm_checkout(request):
    """
    POST /api/platform/checkout/confirm/
    Body: { "session_id": "cs_..." }

    Reconcile a just-completed checkout against Stripe.

    The webhook remains the source of truth, but it arrives asynchronously, so
    a customer redirected back from Stripe can otherwise be shown the free tier
    seconds after paying. This lets the success page settle the question
    immediately. Safe to call repeatedly - the underlying upsert is idempotent,
    and the session must belong to the calling user.
    """
    session_id = request.data.get('session_id')
    if not session_id:
        return Response({'error': 'session_id is required'}, status=status.HTTP_400_BAD_REQUEST)

    import stripe
    from ..api_utils import get_stripe_api_key
    from ..platform_stripe_service import sync_checkout_session

    get_stripe_api_key()
    try:
        session = stripe.checkout.Session.retrieve(session_id)
    except Exception as e:
        logger.warning(f"Could not retrieve checkout session {session_id!r}: {e}")
        return Response({'error': 'Unknown checkout session'}, status=status.HTTP_404_NOT_FOUND)

    if session.get('payment_status') not in ('paid', 'no_payment_required'):
        # Trials complete with no payment taken, hence the second case.
        return Response(
            {'status': 'pending', 'detail': 'Checkout is not complete yet.'},
            status=status.HTTP_202_ACCEPTED
        )

    try:
        sync_checkout_session(session, expected_user=request.user)
    except PermissionError:
        logger.warning(
            f"User {request.user.id} tried to confirm session {session_id!r} belonging to another user"
        )
        return Response({'error': 'Unknown checkout session'}, status=status.HTTP_404_NOT_FOUND)
    except ValueError as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as e:
        logger.error(f"Failed to confirm checkout {session_id!r}: {e}")
        return Response(
            {'error': 'Could not confirm checkout. Your subscription will activate shortly.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

    sub = PlatformSubscription.objects.get(user=request.user)
    return Response({
        'status': 'active',
        'tier': sub.tier,
        'effective_tier': sub.effective_tier,
        'plan_interval': sub.plan_interval,
        'price_cents': sub.price_cents,
        'current_period_end': sub.current_period_end.isoformat() if sub.current_period_end else None,
        'features': sub.features,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def platform_billing_portal(request):
    """
    POST /api/platform/billing-portal/
    Creates a Stripe Billing Portal session for managing subscription.
    """
    try:
        sub = PlatformSubscription.objects.get(user=request.user)
        if not sub.stripe_customer_id:
            return Response(
                {'error': 'No billing account found.'},
                status=status.HTTP_404_NOT_FOUND
            )
    except PlatformSubscription.DoesNotExist:
        return Response(
            {'error': 'No subscription found.'},
            status=status.HTTP_404_NOT_FOUND
        )

    return_url = request.data.get('return_url', 'https://juniorminingintelligence.com/pricing')
    ok, reason = validate_checkout_redirect(return_url)
    if not ok:
        logger.warning(
            f"Rejected return_url from user {request.user.id}: {reason} ({return_url!r})"
        )
        return Response({'error': 'Invalid return_url'}, status=status.HTTP_400_BAD_REQUEST)

    try:
        session = PlatformStripeService.create_billing_portal_session(
            sub.stripe_customer_id, return_url
        )
        return Response({'portal_url': session.url})
    except Exception as e:
        logger.error(f"Billing portal error: {str(e)}")
        return Response(
            {'error': 'Failed to open billing portal.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def platform_cancel_subscription(request):
    """
    POST /api/platform/cancel/
    Cancel the current user's subscription at period end.
    """
    try:
        sub = PlatformSubscription.objects.get(user=request.user)
        if not sub.stripe_subscription_id:
            return Response({'error': 'No active subscription to cancel.'}, status=status.HTTP_400_BAD_REQUEST)
    except PlatformSubscription.DoesNotExist:
        return Response({'error': 'No subscription found.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        PlatformStripeService.cancel_subscription(sub.stripe_subscription_id, at_period_end=True)
        sub.cancel_at_period_end = True
        sub.save(update_fields=['cancel_at_period_end'])
        return Response({'message': 'Subscription will cancel at end of billing period.'})
    except Exception as e:
        logger.error(f"Cancel error: {str(e)}")
        return Response({'error': 'Failed to cancel subscription.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def platform_reactivate_subscription(request):
    """
    POST /api/platform/reactivate/
    Reactivate a subscription that was set to cancel at period end.
    """
    try:
        sub = PlatformSubscription.objects.get(user=request.user)
        if not sub.cancel_at_period_end:
            return Response({'error': 'Subscription is not set to cancel.'}, status=status.HTTP_400_BAD_REQUEST)
    except PlatformSubscription.DoesNotExist:
        return Response({'error': 'No subscription found.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        PlatformStripeService.reactivate_subscription(sub.stripe_subscription_id)
        sub.cancel_at_period_end = False
        sub.canceled_at = None
        sub.save(update_fields=['cancel_at_period_end', 'canceled_at'])
        return Response({'message': 'Subscription reactivated.'})
    except Exception as e:
        logger.error(f"Reactivate error: {str(e)}")
        return Response({'error': 'Failed to reactivate.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['POST'])
@permission_classes([AllowAny])
def platform_stripe_webhook(request):
    """
    POST /api/platform/webhooks/stripe/
    Stripe webhook endpoint for platform subscription events.
    """
    payload = request.body
    sig_header = request.META.get('HTTP_STRIPE_SIGNATURE', '')

    try:
        event = PlatformStripeService.construct_webhook_event(payload, sig_header)
    except ValueError:
        return Response({'error': 'Invalid payload'}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        return Response({'error': 'Invalid signature'}, status=status.HTTP_400_BAD_REQUEST)

    result = process_platform_webhook(event)

    if result.get('success'):
        return Response({'status': 'ok'})
    return Response({'error': result.get('error', 'Processing failed')}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([AllowAny])
def platform_signup_offer(request):
    """
    GET /api/platform/signup-offer/
    Public. Describes what a brand-new registration actually grants *right now*.

    Exists so landing-page copy can state the offer truthfully instead of
    hardcoding it. Registration calls deliver_welcome() -> grant_free_month(),
    but only when WELCOME_FREE_MONTH_ENABLED is on. That is an env var: flip it
    off to end the promo and any hardcoded "free month" copy silently becomes a
    lie, with nothing to catch it. Read this instead.

    `free_trial_days` is introspected from grant_free_month's own default rather
    than repeated here, so changing the grant length cannot leave the marketing
    copy behind.
    """
    import inspect

    enabled = bool(getattr(settings, 'WELCOME_FREE_MONTH_ENABLED', True))
    days = inspect.signature(
        PlatformSubscription.grant_free_month
    ).parameters['days'].default

    return Response({
        # Free beta: every account gets full access with no clock running. The
        # frontend prefers this over the trial copy below when it's true.
        'beta_free_access': bool(getattr(settings, 'BETA_FREE_ACCESS', False)),
        # What a new signup gets today.
        'free_trial_enabled': enabled,
        'free_trial_days': days,
        'free_trial_tier': 'prospector',
        # Unlimited chat is the strongest thing in the offer, so derive it
        # rather than asserting it. CHAT_LIMITS uses 0 to mean unlimited.
        'free_trial_unlimited_chat': CHAT_LIMITS.get('prospector', 5) == 0,
        # Where they land when the grant lapses -- is_active checks trial_end at
        # read time, so this happens on its own with no job involved.
        'fallback_tier': 'explorer',
        'fallback_chat_limit': CHAT_LIMITS.get('explorer', 3),
        # What a brand-new account can ask Socrates today, so the copy on the
        # sign-in card and the landing pages states the cap instead of a
        # promise. During the beta the cap is the free tier's whatever the
        # comp grant says (entitlements.chat_limit_for); otherwise it is the
        # grant's tier while the grant runs.
        'signup_chat_limit': (
            CHAT_LIMITS['explorer']
            if getattr(settings, 'BETA_FREE_ACCESS', False)
            else CHAT_LIMITS['prospector'] if enabled else CHAT_LIMITS['explorer']
        ),
    })
