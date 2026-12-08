"""
API Views for GoldVenture Platform
"""

import json
import time
import logging
import requests
import anthropic
from datetime import datetime

from celery.exceptions import SoftTimeLimitExceeded

from django.http import StreamingHttpResponse

from rest_framework import viewsets, status, permissions

# Configure logger for views
logger = logging.getLogger(__name__)

from ..constants import CacheTTL, Timeouts
from ..entitlements import TOKEN_LIMITS, chat_limit_for

from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination
from django.db.models import Count, Q

from ..models import (
    Company, Project, ResourceEstimate, EconomicStudy,
    Financing, MarketData, NewsRelease, Document,
    SpeakerEvent, EventSpeaker, EventRegistration, EventQuestion, EventReaction,
    # Property Exchange models
    ProspectorProfile, PropertyListing, PropertyMedia, PropertyInquiry,
    PropertyWatchlist, ProspectorCommissionAgreement,
    InquiryMessage, FeaturedPropertyConfig,
    # News models
    NewsSource, NewsArticle, NewsScrapeJob,
    # Company Portal models
    CompanyResource, SpeakingEvent, CompanySubscription, SubscriptionInvoice,
    CompanyAccessRequest,
    # Investment Interest models
    InvestmentInterest, InvestmentInterestAggregate,
    # Store models
    StoreCategory, StoreProduct, StoreProductImage, StoreProductVariant,
    StoreDigitalAsset, StoreCart, StoreCartItem, StoreOrder, StoreOrderItem,
    StoreShippingRate, StoreProductShare, StoreRecentPurchase,
    StoreProductInquiry, UserStoreBadge,
    # Glossary
    GlossaryTerm, GlossaryTermSubmission,
)

from claude_integration import billing
from claude_integration.client_optimized import OptimizedClaudeClient
from claude_integration.socrates import merge_sources, socrates_system_prompt, socrates_turn_context
from core import socrates_thesis, socrates_wit
from core.company_requests import missed_companies, only_not_on_file
from core.socrates_publishing import text_unwritten
# The injection patterns moved to mcp_servers.data_filter on 2026-10-24 so the
# chat client can run the same check over tool results (flagging, never
# dropping); re-exported here because core/tests.py imports them from this module.
from mcp_servers.data_filter import PROMPT_INJECTION_PATTERNS, check_prompt_injection  # noqa: F401
from .socrates import chat_options, persist_turns

from ..serializers import (
    CompanySerializer, CompanyDetailSerializer,
    ProjectSerializer, ProjectDetailSerializer,
    ResourceEstimateSerializer, EconomicStudySerializer,
    FinancingSerializer,
    MarketDataSerializer, NewsReleaseSerializer, DocumentSerializer,
    SpeakerEventListSerializer, SpeakerEventDetailSerializer,
    SpeakerEventCreateSerializer, EventQuestionSerializer, EventReactionSerializer,
    # Property Exchange serializers
    ProspectorProfileSerializer, PropertyListingListSerializer,
    PropertyListingDetailSerializer, PropertyListingCreateSerializer,
    PropertyMediaSerializer, PropertyInquirySerializer, PropertyWatchlistSerializer,
    PropertyChoicesSerializer,
    ProspectorCommissionAgreementSerializer, ProspectorCommissionAgreementCreateSerializer,
    # Inquiry message serializers
    InquiryMessageSerializer, InquiryMessageCreateSerializer, PropertyInquiryWithMessagesSerializer,
    # Company Portal serializers
    CompanyResourceSerializer, CompanyResourceCreateSerializer, CompanyResourceChoicesSerializer,
    SpeakingEventSerializer, SpeakingEventCreateSerializer, SpeakingEventListSerializer,
    SpeakingEventChoicesSerializer, CompanySubscriptionSerializer, CompanySubscriptionStatusSerializer,
    SubscriptionInvoiceSerializer,
    # Company Access Request serializers
    CompanyAccessRequestSerializer, CompanyAccessRequestCreateSerializer,
    CompanyAccessRequestReviewSerializer, CompanyAccessRequestChoicesSerializer,
    # Investment Interest serializers
    InvestmentInterestSerializer, InvestmentInterestCreateSerializer,
    InvestmentInterestAggregateSerializer, InvestmentInterestStatusSerializer,
    # Store serializers
    StoreCategorySerializer, StoreProductListSerializer, StoreProductDetailSerializer,
    StoreCartSerializer, StoreCartItemSerializer, StoreOrderSerializer,
    StoreShippingRateSerializer, StoreRecentPurchaseSerializer,
    StoreProductShareSerializer, StoreProductInquirySerializer,
    StoreProductInquiryCreateSerializer, UserStoreBadgeSerializer,
    AddToCartSerializer, UpdateCartItemSerializer, CheckoutSerializer,
    # Store Admin serializers
    StoreCategoryAdminSerializer, StoreProductAdminListSerializer,
    StoreProductAdminDetailSerializer, StoreProductAdminCreateSerializer,
    StoreProductImageAdminSerializer, StoreProductVariantAdminSerializer,
    StoreDigitalAssetAdminSerializer, StoreOrderAdminSerializer,
    # Glossary serializers
    GlossaryTermSerializer, GlossaryTermSubmissionSerializer,
    GlossaryTermSubmissionCreateSerializer,
)






def get_or_create_ai_usage(user):
    """Get or create AI usage record for user, with tier-aware limits."""
    from ..models import UserAIUsage, PlatformSubscription
    usage, created = UserAIUsage.objects.get_or_create(user=user)

    # Sync daily limits with subscription tier
    try:
        sub = PlatformSubscription.objects.get(user=user)
        tier_limit = sub.daily_chat_limit  # 0 = unlimited for paid tiers
        # Token limit must be synced here too: only the Stripe checkout path
        # ever zeroed it, so comp grants and the 30-day signup Prospector
        # trial kept the 100k default and hit "Daily token limit reached"
        # mid-trial despite the unlimited-messages promise.
        token_limit = TOKEN_LIMITS.get(sub.effective_tier, TOKEN_LIMITS['explorer'])
        update_fields = []
        if usage.daily_message_limit != tier_limit:
            usage.daily_message_limit = tier_limit
            update_fields.append('daily_message_limit')
        if usage.daily_token_limit != token_limit:
            usage.daily_token_limit = token_limit
            update_fields.append('daily_token_limit')
        if update_fields:
            usage.save(update_fields=update_fields)
    except PlatformSubscription.DoesNotExist:
        # No subscription = explorer = CHAT_LIMITS['explorer'] messages a day,
        # beta or not: the free beta's Prospector override covers the tools
        # and the financings, never the chat cap (entitlements.chat_limit_for).
        # Until 2026-10-17 a row-less beta user was synced to unlimited here.
        if not user.is_superuser:
            message_limit = chat_limit_for(user)
            update_fields = []
            if usage.daily_message_limit != message_limit:
                usage.daily_message_limit = message_limit
                update_fields.append('daily_message_limit')
            # Row-less explorers otherwise keep whatever token limit the model
            # default gave them at creation; sync it like the subscription path.
            if usage.daily_token_limit != TOKEN_LIMITS['explorer']:
                usage.daily_token_limit = TOKEN_LIMITS['explorer']
                update_fields.append('daily_token_limit')
            if update_fields:
                usage.save(update_fields=update_fields)
        elif usage.daily_token_limit != 0:
            # A row-less superuser keeps the model's message default but
            # must not keep its token default (300k): with the meter
            # counting every prompt token that is about ten questions, and
            # no tier has a token cap.
            usage.daily_token_limit = 0
            usage.save(update_fields=['daily_token_limit'])

    return usage




@api_view(['POST'])
@permission_classes([IsAuthenticated])
def claude_chat(request):
    """
    Handle Claude chat requests with MCP tool access.

    POST /api/claude/chat/
    {
        "message": "What are our total gold resources?",
        "conversation_history": [...],  # optional, see _clean_conversation_history
    }

    "system_prompt" and "optimized" are no longer read; see the comment above
    _validate_chat_request.

    Rate limited per tier by CHAT_LIMITS (messages a day); TOKEN_LIMITS is 0
    for every tier, see entitlements.py.
    """

    message, conversation_history, usage, error_response = _validate_chat_request(request)
    if error_response is not None:
        return error_response
    options = chat_options(request)

    try:
        # answer_question gives the reserved message back if the model
        # call fails, so the handlers below only shape the response.
        return Response(answer_question(
            request.user, message, usage=usage, options=options,
            conversation_history=conversation_history, log_tag='claude_chat',
        ))

    except anthropic.APIStatusError as e:
        msg, http_status = _provider_error('claude_chat', request.user.id, e)
        return Response({'error': msg, 'counted': False}, status=http_status)
    except Exception as e:
        logger.error(f"Claude chat error for user {request.user.id}: {str(e)}")
        return Response(
            {'error': GENERIC_ERROR, 'counted': isinstance(e, AnsweredButNotSaved)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


class AnsweredButNotSaved(Exception):
    """The model answered and the message was charged, but recording or
    saving the answer then failed. A caller that retries on failure (the
    Saturday re-ask) must not ask again: that would charge it twice."""


class StoppedAfterAnswer(SoftTimeLimitExceeded):
    """The Celery soft limit fired after the model had answered (the call
    is billed), while the answer was being recorded or saved. Still a
    SoftTimeLimitExceeded, so the recurring run stops on it; but a caller
    that would retry a stopped question must not, as for
    AnsweredButNotSaved."""


def answer_question(user, message: str, *, usage, options: dict, company=None,
                    conversation_history=None, log_tag: str = 'claude_chat',
                    client_options: dict = None) -> dict:
    """
    One blocking Socrates answer, end to end: the tool loop, the tokens
    recorded against the message the caller already reserved
    (usage.try_reserve_message()), the log line and the saved turns.
    Returns the payload the blocking views send (answer, follow-up, sources,
    the dialogue brief, the quota left; tool inputs and results stripped).

    Shared by claude_chat, company_chat and the Saturday re-ask of recurring
    dialogues (core/tasks_socrates.py), so the pipeline a scheduled question
    runs through cannot drift from the one a reader's question does.

    If the client or the model call raises, the reservation is given back
    (a request that produced nothing stays free) and the exception goes to
    the caller, which classifies it (_provider_error, billing.notice). Once
    the model has answered, the message counts, and any later failure is
    raised as AnsweredButNotSaved.

    `client_options` (timeout, max_retries) go to OptimizedClaudeClient; the
    views pass none and keep the SDK's defaults.
    """
    started = time.monotonic()
    # A plain question that reads as a thesis about one company is answered
    # as one (core/socrates_thesis.py): stored with the mode, and like a
    # cross-examination it gets no closing line and no counter-question.
    options = dict(options, mode=socrates_thesis.mode_for(message, options.get('mode') or '', company))
    # Whether this answer may end on a closing line, and the counter-question
    # that may take its follow-up's place (core/socrates_wit.py). Never
    # raises; a cross-examination and the Saturday re-ask get neither.
    wit = socrates_wit.begin(user, usage, message, company=company, mode=options.get('mode') or '',
                             history=conversation_history)
    try:
        extra = client_options or {}
        client = (OptimizedClaudeClient(company_id=company.id, user=user, **extra) if company is not None
                  else OptimizedClaudeClient(user=user, **extra))
        # Server-built prompt only: Socrates (with the company block when the
        # dialogue is scoped); the date, the entities the question names and
        # the cross-examine directive open the user turn. A request body's
        # system_prompt is never read (see _validate_chat_request).
        result = client.chat(
            message=message,
            conversation_history=conversation_history or [],
            system_prompt=_company_system_prompt(company) if company is not None else socrates_system_prompt(),
            turn_context=socrates_turn_context(message, company=company, user=user, mode=options.get('mode'),
                                               closing_offer=wit.offer),
        )
    except Exception:
        wit.finish('', counted=False)
        _release_if_unrecorded(usage, False)
        raise

    recorded = False
    try:
        given_back = _given_back(result.get('message', ''), bool(result.get('partial')),
                                 result.get('tool_log'), user.id)
        if given_back:
            # Nothing was written (blank, or the client's RAN_OUT_TEXT /
            # NO_ANSWER_TEXT stand-in), or the only finding was a company
            # not on file: the question is given back (2026-12-02,
            # 2026-12-08). The cost is still in the SocratesSpend ledger.
            _release_if_unrecorded(usage, False)
        else:
            # Record the real cost of the whole tool loop as the API reported it.
            usage.record_usage(
                result.get('usage', {}).get('total_tokens') or FALLBACK_TOKENS_PER_MESSAGE,
                reserved=True,
            )
        recorded = True
        tools_called = [tc.get('tool') for tc in result.get('tool_calls', [])]
        _log_assistant_turn(log_tag, user.id, tools_called, result.get('usage', {}))

        result['usage_remaining'] = _usage_remaining(usage)
        # The mode the question was answered in ('thesis' when it read as
        # one): the page labels the turn and the chip by it.
        result['mode'] = options.get('mode') or ''
        # False when the question was given back: the page may then say
        # "this one did not count" and be telling the truth. `given_back`
        # says why ('unwritten', 'not_on_file'; '' when it counted).
        result['counted'] = not given_back
        result['given_back'] = given_back
        result['first_question'] = not given_back and _is_first_question(usage)
        # Company names no tool could resolve: the page offers "Email me
        # when it is added" under the answer (core/company_requests.py).
        result['not_on_file'] = missed_companies(result.get('tool_log'))
        counter_question = wit.finish(result.get('message', ''), counted=not given_back,
                                      partial=bool(result.get('partial')))
        if counter_question:
            result['follow_up'] = counter_question
        saved = persist_turns(
            user, options, company, message, result.get('message', ''),
            result.get('sources'), result.get('follow_up'), tools_called,
            stats=_turn_stats(started, result),
        )
    except SoftTimeLimitExceeded as e:
        # A Celery soft limit is the caller's signal to stop, not a save
        # failure: let it through (the recurring run stops on it), marked
        # as coming after the answer so the re-ask keeps its claim.
        _release_if_unrecorded(usage, recorded)
        raise StoppedAfterAnswer(*e.args) from e
    except Exception as e:
        # If the usage could not be recorded the reader is not charged for
        # an answer they never see, as before; once it is recorded, the
        # question counts.
        _release_if_unrecorded(usage, recorded)
        raise AnsweredButNotSaved(str(e)) from e
    result['dialogue'] = saved
    result['dialogue_id'] = saved['id'] if saved else None
    # Tool inputs/results are the model's business, not the browser's.
    result.pop('conversation_history', None)
    result['tool_calls'] = [{'tool': tc.get('tool')} for tc in result.get('tool_calls', [])]
    return result


def _given_back(text: str, partial: bool, tool_log, user_id) -> str:
    """Why a finished answer gives its question back, or '' when it counts:
    'unwritten' (blank, or the client's stand-in marked partial; 2026-12-02)
    or 'not_on_file' (its only finding was a company not on file;
    company_requests.only_not_on_file, the owner's decision of 2026-12-08).
    Never raises: a rule that fails charges the question, as before."""
    if text_unwritten(text, partial):
        return 'unwritten'
    try:
        if only_not_on_file(tool_log):
            logger.info("[SOCRATES] question given back for user %s: only finding was not on file", user_id)
            return 'not_on_file'
    except Exception:  # noqa: BLE001
        logger.exception("[SOCRATES] not-on-file rule failed for user %s", user_id)
    return ''


def _release_if_unrecorded(usage, recorded: bool):
    """A request that failed before the model produced anything stays free:
    give back the message _validate_chat_request reserved. Never raises."""
    if recorded:
        return
    try:
        usage.release_message()
    except Exception:  # noqa: BLE001
        logger.exception("could not release a reserved chat message for usage %s", getattr(usage, 'pk', None))


# The request body is untrusted, and everything in it reaches the model on
# the platform's API key.
#
# claude_chat and claude_chat_stream used to read "system_prompt" from the
# body and send it in place of the platform prompt, so any signed-in user
# could strip it; "optimized": false switched to the legacy client, which
# handed the model every server's tools, Docling processing included.
# Neither field is read any more. The frontend never sent either.
#
# conversation_history is held by the browser and replayed verbatim. The
# injection check covered only `message`, and history went through with any
# role and any content: forged tool_use / tool_result blocks, document blocks
# with a URL for Anthropic to fetch, or megabytes of text billed to us. The
# frontend only ever sends {role: "user" | "assistant", content: <string>},
# so anything else is a 400. Long histories are trimmed from the oldest end
# rather than refused, so a legitimate long conversation keeps working.
#
# A user turn that fails the injection check or the length cap is dropped,
# not refused. ChatInterface.tsx and CompanyChatbot.tsx keep a message the
# server refused in local state, followed by their "Sorry, I encountered an
# error" reply, and replay both as history on every later send. Refusing the
# whole request there locked the chat after one false positive ("pretend you
# are an investor...") or one message over the cap, until a page reload.
# Dropped content still never reaches the model.
MAX_CHAT_MESSAGE_CHARS = 8000
MAX_HISTORY_MESSAGES = 20
MAX_HISTORY_ASSISTANT_CHARS = 16000
MAX_HISTORY_TOTAL_CHARS = 60000


def _clean_conversation_history(raw):
    """
    Validate and bound client-held history.

    Returns (history, error): history is a new list of plain
    {'role', 'content'} dicts, the most recent turns that fit the limits and
    starting with a user turn; error is a message for a 400, else None.
    Only a structural problem is an error. A user turn that fails the
    injection check or the length cap is dropped with the assistant turn
    that answered it.
    """
    if raw in (None, ''):
        return [], None
    if not isinstance(raw, list):
        return None, 'conversation_history must be a list of messages.'

    turns = []
    drop_reply = False
    for item in raw:
        if not isinstance(item, dict):
            return None, 'Each conversation_history entry must be an object.'
        role = item.get('role')
        content = item.get('content')
        if role not in ('user', 'assistant') or not isinstance(content, str):
            return None, ('conversation_history entries must have role "user" or '
                          '"assistant" and text content.')
        if role == 'user':
            # Either this was refused when it was sent as `message` (and the
            # frontend kept it), or the history was edited. Both go.
            drop_reply = (len(content) > MAX_CHAT_MESSAGE_CHARS
                          or not check_prompt_injection(content)[0])
            if drop_reply:
                continue
        elif drop_reply:
            # The frontend's error text for the refused turn, or an answer
            # to content the model must not see.
            drop_reply = False
            continue
        elif len(content) > MAX_HISTORY_ASSISTANT_CHARS:
            content = content[:MAX_HISTORY_ASSISTANT_CHARS]
        # The API rejects empty text blocks.
        if not content.strip():
            continue
        turns.append({'role': role, 'content': content})

    kept = []
    total = 0
    for turn in reversed(turns):
        total += len(turn['content'])
        if len(kept) >= MAX_HISTORY_MESSAGES or total > MAX_HISTORY_TOTAL_CHARS:
            break
        kept.append(turn)
    kept.reverse()

    # Trimming can cut between a question and its answer.
    while kept and kept[0]['role'] != 'user':
        kept.pop(0)
    return kept, None


def _validate_chat_request(request):
    """
    Shared preamble of the four chat views: extract the message, run the
    injection check, validate the history, and take one message of the
    daily quota (an atomic reservation since 2026-10-24: the check-then-act
    let parallel requests all pass on the last message of the day). A view
    that then fails before the model answers releases it.

    Returns (message, conversation_history, usage, error_response) — exactly
    one of usage/error_response is None.
    """
    message = request.data.get('message')

    if not message:
        return None, None, None, Response(
            {'error': 'message is required'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if not isinstance(message, str):
        return None, None, None, Response(
            {'error': 'message must be text'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if len(message) > MAX_CHAT_MESSAGE_CHARS:
        return None, None, None, Response(
            {'error': f'Message is too long (maximum {MAX_CHAT_MESSAGE_CHARS:,} characters).'},
            status=status.HTTP_400_BAD_REQUEST
        )

    is_safe, _ = check_prompt_injection(message)
    if not is_safe:
        return None, None, None, Response(
            {'error': 'Message contains disallowed content patterns.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    conversation_history, history_error = _clean_conversation_history(
        request.data.get('conversation_history', [])
    )
    if history_error:
        return None, None, None, Response(
            {'error': history_error},
            status=status.HTTP_400_BAD_REQUEST
        )

    usage = get_or_create_ai_usage(request.user)
    can_send, limit_error = usage.try_reserve_message()
    if not can_send:
        # The count rides on the refusal too (2026-11-27): the page then
        # shows the cap as it stands, with the time it lifts, where it used
        # to print this error in a red bubble with "Try again in a moment".
        return None, None, None, Response(
            {'error': limit_error, 'limit_reached': True,
             'usage_remaining': _usage_remaining(usage)},
            status=status.HTTP_429_TOO_MANY_REQUESTS
        )

    return message, conversation_history, usage, None


def _usage_remaining(usage) -> dict:
    """The quota snapshot returned to the client after every chat message,
    with a refused one, and by socrates/usage/ when a surface opens.
    ``resets_at`` is the instant the count turns over (Toronto's midnight):
    the page says when in the reader's own time and unlocks itself then.
    ``resets_in`` is the same as seconds from now, by this server's clock:
    the page counts down and unlocks by it, so a reader whose own clock is
    wrong is neither let through early into a refusal nor held late."""
    import math

    from django.utils import timezone

    from core.socrates_cap import resets_at
    now = timezone.now()
    turns = resets_at(now)
    return {
        'messages_today': usage.messages_today,
        'message_limit': usage.daily_message_limit,
        'tokens_today': usage.tokens_today,
        'token_limit': usage.daily_token_limit,
        'resets_at': turns.isoformat(),
        # Rounded up: the page must not unlock before this server's day has
        # turned, or its first question would be refused.
        'resets_in': max(1, math.ceil((turns - now).total_seconds())),
    }


def _is_first_question(usage) -> bool:
    """True on the answer that takes an account's lifetime count from 0 to 1.

    Read after record_usage(), which refreshes total_messages. It rides on
    the final payload of both chat paths, and the browser turns it into the
    GA4 event socrates_first_question: the moment an account has tried
    Socrates, and the conversion Google Ads can import (2026-11-26). An
    answer the reader abandoned mid-stream is counted by record_usage() and
    sends no final event, so an account whose first stream was cut short
    never fires it; the database remains the measure of record.
    """
    return getattr(usage, 'total_messages', None) == 1


def _log_assistant_turn(tag, user_id, tools_called, usage_dict):
    """
    One log line per answered message: which tools ran, and the tokens.

    UserAIUsage keeps only daily counters, so nothing recorded which tools a
    message used; measuring the old keyword router's miss rate (28 of 49
    questions preloaded the tool they needed) meant rebuilding it by hand
    from transcripts. The 'core' logger writes to the console, which under
    gunicorn is journald: `journalctl -u gunicorn | grep assistant_turn`.
    UserAIUsage totals before 2026-09-12 were a flat 1000 per message and
    stay estimates; they cannot be reconstructed.
    """
    names = [t for t in tools_called if t]
    logger.info(
        "assistant_turn %s user=%s tool_calls=%d tools=%s input_tokens=%s output_tokens=%s",
        tag, user_id, len(names), ','.join(names) or '-',
        usage_dict.get('input_tokens'), usage_dict.get('output_tokens'),
    )


# Both chat paths record the input+output total the API reported for the
# whole tool loop (2026-09-12; previously a flat 1000/message because chat()
# never returned total_tokens). Since 2026-10-05 the input side counts every
# prompt token — cache writes and reads too; input_tokens alone is only the
# uncached tail — so a two-step question records ~31k, not ~150. No tier has
# a token cap any more (TOKEN_LIMITS in entitlements.py); the totals are for
# reporting. The fallback debit covers the case with no reported total: a
# streamed chat aborted before its 'done' event. It is the measured cost of a
# two-step question on 2026-10-05, so an abort is not recorded as nearly free.
# ---------------------------------------------------------------------------
# Provider errors
#
# On 2026-10-22 the Anthropic account ran out of prepaid credit at 15:00 ET
# and every chat call came back 400 "Your credit balance is too low".
# The views treated any non-429/529 status as "An error occurred ... Please
# try again", so the page told the owner to retry something no retry could
# fix, and nothing told anyone to top up the account. The out-of-credit
# case is recognised and alerted by claude_integration.billing (shared with
# every other Claude caller); this classifies the status for the three views.
# ---------------------------------------------------------------------------


def _provider_error(tag, user_id, e):
    """(message, http status) for an anthropic.APIStatusError, logged here.

    The status is relayed to the browser (the stream's `code`, the blocking
    views' response status) so it can react without matching the text; 402
    marks the billing pause, which the page shows without a retry hint."""
    if billing.notice(tag, e, user_id=user_id):
        return billing.PAUSE_MESSAGE, status.HTTP_402_PAYMENT_REQUIRED
    logger.error(f"{tag} API error for user {user_id}: {e.status_code} {str(e)}")
    if e.status_code == 529:
        return ('The AI service is temporarily busy. Please try again in a moment.',
                status.HTTP_503_SERVICE_UNAVAILABLE)
    if e.status_code == 429:
        return ('AI rate limit reached. Please wait a minute and try again.',
                status.HTTP_429_TOO_MANY_REQUESTS)
    return ('An error occurred processing your request. Please try again.',
            status.HTTP_500_INTERNAL_SERVER_ERROR)


FALLBACK_TOKENS_PER_MESSAGE = 31_000
GENERIC_ERROR = 'An error occurred processing your request. Please try again.'


def _stream_error(msg: str, code: int, answer_parts, tools_called) -> dict:
    """The stream's error event. `counted` says whether the question is
    charged: only when answer text had been delivered (the stream's finally
    gives it back otherwise), so the page can say "this one did not count"
    and be telling the truth. `after_tools` when a tool round had been
    announced before the failure."""
    return {'type': 'error', 'error': msg, 'code': code,
            'counted': bool(''.join(answer_parts).strip()),
            'after_tools': bool(tools_called)}


def _turn_stats(started: float, done: dict) -> dict:
    """What persist_turns records about one answer: wall time of the whole
    tool loop, rounds, tokens and the per-tool log (core/socrates_quality);
    ``partial`` when the stream was cut off and this is what got through."""
    return {
        'duration_ms': int((time.monotonic() - started) * 1000),
        'rounds': done.get('rounds'),
        'usage': done.get('usage') or {},
        'tool_log': done.get('tool_log') or [],
        'partial': bool(done.get('partial')),
        # None with receipts switched off (the client sends no key then).
        'receipts': ({'items': done.get('receipts') or [],
                      'uncited': int((done.get('receipt_stats') or {}).get('uncited') or 0)}
                     if 'receipts' in done else None),
    }


def _company_system_prompt(company, mode: str = '', message: str = '') -> str:
    """
    Company-scoped system prompt shared by company_chat and its stream:
    Socrates with a company block (claude_integration.socrates). Stable
    across turns; the entities the question names and the cross-examine
    directive go in the turn context (``mode`` and ``message`` are kept for
    the signature only).
    """
    return socrates_system_prompt(company=company)


def _sse_chat_response(client, usage, message, conversation_history,
                       system_prompt, user_id, log_tag, persist=None,
                       turn_context=None, wit=None, mode=''):
    """
    Shared body of the streaming chat views: run the client's chat_stream
    generator and frame its events as SSE, recording usage on completion.

    ``persist(answer_text, done_event)`` is called once on the 'done' event
    and its return value (the dialogue id, or None) rides on that event.
    When the reader disconnects mid-answer it is called from the finally
    instead with ``{'partial': True, ...}`` and the text streamed so far.

    ``wit`` (socrates_wit.Turn) settles the closing-line and counter-question
    counters once the answer is whole, and may put a counter-question in
    place of the done event's follow-up before the turn is saved.

    ``mode`` rides on the done event: 'thesis' when the question was
    answered as one (core/socrates_thesis.py), so the page labels the turn.
    """
    def event_stream():
        answer_parts = []
        # Metering must not depend on the stream ending cleanly: a client
        # disconnect closes this generator with GeneratorExit (a BaseException
        # the except clauses below never see), and a mid-stream API error
        # jumps to the handlers — in both cases Anthropic tokens were already
        # spent. The finally records exactly once for any stream that
        # delivered at least one event, so aborting mid-answer cannot dodge
        # the daily message limit — while a request that failed before
        # producing anything stays free (its reservation is released),
        # matching the blocking views.
        recorded = False
        delivered = False
        persisted = False
        # The stream ended on an error (API or ours), not on the reader
        # leaving: with no answer text delivered, the question is given back
        # (2026-12-02). A reader who leaves before any text is still charged,
        # as before.
        failed = False
        # chat_stream announces each tool with a status event before running it.
        tools_called = []
        sources_seen = []

        def record_once(tokens_used):
            nonlocal recorded
            if recorded:
                return
            recorded = True
            try:
                usage.record_usage(tokens_used, reserved=True)
            except Exception:
                logger.exception(f"{log_tag} failed to record usage for user {user_id}")

        try:
            for event in client.chat_stream(
                message=message,
                conversation_history=conversation_history,
                system_prompt=system_prompt,
                turn_context=turn_context,
            ):
                if event.get('type') == 'keepalive':
                    # The model is thinking. An SSE comment, which readers
                    # skip, keeps nginx's 300 s read timeout on /api/ from
                    # closing a long silent round (client_optimized
                    # STREAM_THINKING). Not `delivered`: a reader who leaves
                    # before any answer still pays nothing, as before.
                    yield ": keep-alive\n\n"
                    continue
                if event.get('type') == 'status':
                    tools_called.append(event.get('tool'))
                elif event.get('type') == 'text':
                    answer_parts.append(event.get('text') or '')
                elif event.get('type') == 'sources':
                    sources_seen.extend(event.get('items') or [])
                if event.get('type') == 'done':
                    given_back = _given_back(''.join(answer_parts), bool(event.get('partial')),
                                             event.get('tool_log'), user_id)
                    if given_back:
                        # Nothing was written, or the only finding was a
                        # company not on file: the question is given back
                        # (2026-12-02, 2026-12-08), and the finally below
                        # charges nothing.
                        recorded = True
                        _release_if_unrecorded(usage, False)
                    else:
                        record_once(
                            event.get('usage', {}).get('total_tokens')
                            or FALLBACK_TOKENS_PER_MESSAGE
                        )
                    _log_assistant_turn(log_tag, user_id, tools_called,
                                        event.get('usage', {}))
                    event['usage_remaining'] = _usage_remaining(usage)
                    event['mode'] = mode or ''
                    event['counted'] = not given_back
                    event['given_back'] = given_back
                    event['first_question'] = not given_back and _is_first_question(usage)
                    event['not_on_file'] = missed_companies(event.get('tool_log'))
                    if wit is not None:
                        counter_question = wit.finish(''.join(answer_parts), counted=not given_back,
                                                      partial=bool(event.get('partial')))
                        if counter_question:
                            event['follow_up'] = counter_question
                    saved = persist(''.join(answer_parts), event) if persist else None
                    persisted = True
                    event['dialogue'] = saved
                    event['dialogue_id'] = saved['id'] if saved else None
                yield f"data: {json.dumps(event, default=str)}\n\n"
                delivered = True
        except anthropic.APIStatusError as e:
            failed = True
            # 'code' mirrors the status _provider_error chose so the client
            # can react without string-matching the message text.
            msg, code = _provider_error(log_tag, user_id, e)
            yield f"data: {json.dumps(_stream_error(msg, code, answer_parts, tools_called))}\n\n"
        except Exception as e:
            failed = True
            logger.error(f"{log_tag} error for user {user_id}: {str(e)}")
            yield f"data: {json.dumps(_stream_error(GENERIC_ERROR, 500, answer_parts, tools_called))}\n\n"
        finally:
            if wit is not None:
                # No done event (an error, or the reader left): a closing-line
                # slot the answer did not use goes back; no counter-question.
                # A no-op after the done event.
                text = ''.join(answer_parts)
                wit.finish(text, counted=delivered and not failed and bool(text.strip()), partial=True)
            if delivered and failed and not ''.join(answer_parts).strip():
                # A tool round was announced, then the stream failed before
                # any answer text: nothing to read, so nothing charged.
                _release_if_unrecorded(usage, recorded)
            elif delivered:
                # Aborted before 'done': the real multi-round total is unknown.
                record_once(FALLBACK_TOKENS_PER_MESSAGE)
                # The reader left mid-answer (GeneratorExit). The turn was
                # charged, so keep what was streamed, marked partial; until
                # 2026-10-24 the dialogue simply lost it.
                if persist and not persisted and ''.join(answer_parts).strip():
                    try:
                        persist(''.join(answer_parts), {
                            'partial': True,
                            'tools_called': tools_called,
                            'sources': merge_sources([sources_seen]),
                            'follow_up': None,
                            'rounds': None,
                            'usage': {},
                            'tool_log': [],
                        })
                    except Exception:  # noqa: BLE001
                        logger.exception(f"{log_tag} could not persist the partial answer for user {user_id}")
            else:
                _release_if_unrecorded(usage, recorded)

    response = StreamingHttpResponse(event_stream(), content_type='text/event-stream')
    response['Cache-Control'] = 'no-cache'
    # Tells nginx not to buffer this response; without it the whole point of
    # streaming is lost — chunks pile up in the proxy until the request ends.
    response['X-Accel-Buffering'] = 'no'
    return response


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def claude_chat_stream(request):
    """
    Streaming variant of claude_chat: Server-Sent Events over a plain POST.

    POST /api/claude/chat/stream/
    Body is identical to /api/claude/chat/. The response is
    text/event-stream, each event a JSON object:

        {"type": "status", "text": "Searching technical reports"}
        {"type": "text", "text": "answer delta"}
        {"type": "done", "usage": {...}, "usage_remaining": {...}}
        {"type": "error", "error": "readable message"}

    Same auth, injection check, history validation and rate limiting as
    claude_chat; usage is recorded once per delivered stream.
    """
    message, conversation_history, usage, error_response = _validate_chat_request(request)
    if error_response is not None:
        return error_response
    options = chat_options(request)
    options['mode'] = socrates_thesis.mode_for(message, options['mode'])
    user = request.user

    started = time.monotonic()

    def persist(answer, done):
        return persist_turns(
            user, options, None, message, answer,
            done.get('sources'), done.get('follow_up'), done.get('tools_called'),
            stats=_turn_stats(started, done),
        )

    wit = socrates_wit.begin(request.user, usage, message, mode=options['mode'], history=conversation_history)
    return _sse_chat_response(
        client=OptimizedClaudeClient(user=request.user),
        usage=usage,
        message=message,
        conversation_history=conversation_history,
        # Server-built prompt only; the body's system_prompt is ignored, see
        # the comment above _validate_chat_request.
        system_prompt=socrates_system_prompt(),
        turn_context=socrates_turn_context(message, user=request.user, mode=options['mode'],
                                           closing_offer=wit.offer),
        user_id=request.user.id,
        log_tag='claude_chat_stream',
        persist=persist,
        wit=wit,
        mode=options['mode'],
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def company_chat_stream(request, company_id):
    """
    Streaming variant of company_chat, same wire format as claude_chat_stream.

    POST /api/companies/{company_id}/chat/stream/
    """
    message, conversation_history, usage, error_response = _validate_chat_request(request)
    if error_response is not None:
        return error_response
    options = chat_options(request)

    try:
        company = Company.objects.get(pk=company_id)
    except Company.DoesNotExist:
        _release_if_unrecorded(usage, False)
        return Response(
            {'error': 'Company not found'},
            status=status.HTTP_404_NOT_FOUND
        )

    options['mode'] = socrates_thesis.mode_for(message, options['mode'], company)
    user = request.user

    started = time.monotonic()

    def persist(answer, done):
        return persist_turns(
            user, options, company, message, answer,
            done.get('sources'), done.get('follow_up'), done.get('tools_called'),
            stats=_turn_stats(started, done),
        )

    wit = socrates_wit.begin(request.user, usage, message, company=company, mode=options['mode'],
                             history=conversation_history)
    return _sse_chat_response(
        client=OptimizedClaudeClient(company_id=company_id, user=request.user),
        usage=usage,
        message=message,
        conversation_history=conversation_history,
        system_prompt=_company_system_prompt(company),
        turn_context=socrates_turn_context(message, company=company, user=request.user, mode=options['mode'],
                                           closing_offer=wit.offer),
        user_id=request.user.id,
        log_tag=f'company_chat_stream[{company_id}]',
        persist=persist,
        wit=wit,
        mode=options['mode'],
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def company_chat(request, company_id):
    """
    Handle company-specific Claude chat requests with MCP tool access.

    POST /api/companies/{company_id}/chat/
    {
        "message": "What are the latest news releases?",
        "conversation_history": [...],  # optional, see _clean_conversation_history
    }

    "optimized" is no longer read; see the comment above _validate_chat_request.

    Rate limited per tier by CHAT_LIMITS (messages a day); TOKEN_LIMITS is 0
    for every tier, see entitlements.py.
    """

    message, conversation_history, usage, error_response = _validate_chat_request(request)
    if error_response is not None:
        return error_response
    options = chat_options(request)

    try:
        company = Company.objects.get(pk=company_id)
    except Company.DoesNotExist:
        _release_if_unrecorded(usage, False)
        return Response(
            {'error': 'Company not found'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        # answer_question gives the reserved message back if the model
        # call fails, so the handlers below only shape the response.
        return Response(answer_question(
            request.user, message, usage=usage, options=options, company=company,
            conversation_history=conversation_history, log_tag=f'company_chat[{company_id}]',
        ))

    except anthropic.APIStatusError as e:
        msg, http_status = _provider_error(f'company_chat[{company_id}]', request.user.id, e)
        return Response({'error': msg, 'counted': False}, status=http_status)
    except Exception as e:
        logger.error(f"company_chat error for company {company_id}: {str(e)}")
        return Response(
            {'error': GENERIC_ERROR, 'counted': isinstance(e, AnsweredButNotSaved)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )




@api_view(['GET'])
@permission_classes([AllowAny])
def available_tools(request):
    """
    Get list of all available MCP tools.

    GET /api/claude/tools/
    GET /api/claude/tools/?query=stock&detail=full

    Query parameters:
    - query: Search for tools by keyword
    - category: Filter by category (mining, financial, market, documents, news, search)
    - detail: Level of detail (name_only, description, full)
    """
    from mcp_servers.tool_registry import get_registry, ToolCategory, DetailLevel

    try:
        query = request.query_params.get('query')
        category_str = request.query_params.get('category')
        detail_str = request.query_params.get('detail', 'description')

        # Map detail level
        detail_map = {
            'name_only': DetailLevel.NAME_ONLY,
            'description': DetailLevel.WITH_DESCRIPTION,
            'full': DetailLevel.FULL_SCHEMA
        }
        detail_level = detail_map.get(detail_str, DetailLevel.WITH_DESCRIPTION)

        # Map category
        category = None
        if category_str:
            category_map = {
                'mining': ToolCategory.MINING,
                'financial': ToolCategory.FINANCIAL,
                'market': ToolCategory.MARKET,
                'documents': ToolCategory.DOCUMENTS,
                'news': ToolCategory.NEWS,
                'search': ToolCategory.SEARCH,
                'glossary': ToolCategory.GLOSSARY,
                'guides': ToolCategory.GUIDES,
                'people': ToolCategory.PEOPLE,
            }
            category = category_map.get(category_str)

        # Use registry for progressive discovery
        registry = get_registry()
        result = registry.search_tools(
            query=query,
            category=category,
            detail_level=detail_level,
            limit=50
        )

        # Add category list for reference
        result['available_categories'] = ['mining', 'financial', 'market', 'documents', 'news', 'search', 'glossary', 'guides', 'people']

        return Response(result)

    except Exception as e:
        logger.error(f"available_tools error: {str(e)}")
        return Response(
            {'error': 'Failed to retrieve available tools. Please try again later.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

