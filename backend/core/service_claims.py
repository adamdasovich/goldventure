"""
Claiming a directory profile, or asking for it to be removed (Phase 2).

1. A signed-in user asks from the firm's page with a work email and a job
   title (create_claim). A link is mailed to that address; only its SHA-256
   is stored.
2. The link confirms the address (verify). The claim then waits for an admin,
   who is mailed a notice.
3. The admin approves or rejects on /admin/service-providers (decide). A
   claim adds the user as a member and marks the profile claimed; a removal
   marks it opted_out, which takes it off every public surface. The
   requester is mailed the outcome.

The work email's domain is compared with the firm's website domain and the
match is shown to the admin; it is evidence, not a gate, because many seeded
firms have no website on record yet.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from datetime import timedelta
from typing import Optional, Tuple

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

LINK_DAYS = 7
MAX_OPEN_PER_USER = 3
FREE_MAIL = {'gmail.com', 'yahoo.com', 'yahoo.ca', 'hotmail.com', 'outlook.com', 'live.com', 'icloud.com',
             'me.com', 'aol.com', 'proton.me', 'protonmail.com', 'gmx.com', 'shaw.ca', 'rogers.com',
             'sympatico.ca', 'telus.net', 'bell.net', 'videotron.ca'}
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[a-z]{2,}$', re.I)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _site() -> str:
    return getattr(settings, 'SITE_URL', 'https://juniorminingintelligence.com').rstrip('/')


def _send(to_email: str, subject: str, text: str, label: str) -> bool:
    from .email_service import EmailService
    if not EmailService.is_configured():
        logger.warning(f'[SERVICES] email not configured, not sent: {label}')
        return False
    return EmailService._send_html(to_email, subject, None, text, label)


def create_claim(user, provider, intent: str, work_email: str, job_title: str,
                 message: str = '') -> Tuple[Optional[object], Optional[str]]:
    """(claim, None) with the link mailed, or (None, reason)."""
    from .models.services import ServiceClaimRequest, ServiceProviderMember

    intent = intent if intent in dict(ServiceClaimRequest.INTENTS) else ''
    work_email = (work_email or '').strip().lower()
    job_title = re.sub(r'\s+', ' ', job_title or '').strip()
    message = (message or '').strip()[:1000]
    if not intent:
        return None, 'Choose whether to claim the profile or ask for it to be removed.'
    if not EMAIL_RE.match(work_email) or len(work_email) > 254:
        return None, 'Enter your work email address.'
    if work_email.rsplit('@', 1)[-1] in FREE_MAIL:
        return None, "Use your email address at the firm, not a personal one: it is how we check you work there."
    if not job_title or len(job_title) > 120:
        return None, 'Enter your job title (120 characters at most).'
    if intent == 'claim' and ServiceProviderMember.objects.filter(user=user, provider=provider).exists():
        return None, 'You already manage this profile.'
    if ServiceClaimRequest.objects.filter(user=user, status__in=ServiceClaimRequest.OPEN).count() >= MAX_OPEN_PER_USER:
        return None, f'You have {MAX_OPEN_PER_USER} requests open already; wait for those to be reviewed.'

    token = secrets.token_urlsafe(32)
    try:
        with transaction.atomic():
            claim = ServiceClaimRequest.objects.create(
                user=user, provider=provider, intent=intent, work_email=work_email,
                job_title=job_title, message=message, token_hash=_hash(token))
    except IntegrityError:
        return None, 'You already have a request open for this firm. Check your work email for the link.'

    what = 'claim the profile of' if intent == 'claim' else 'remove the profile of'
    link = f'{_site()}/services/verify?token={token}'
    _send(work_email, f'Confirm your request for {provider.name} on Junior Mining Intelligence', (
        f'Someone signed in as {user.email} asked to {what} {provider.name} in the Junior Mining '
        f'Intelligence directory and gave this address as their work email.\n\n'
        f'If that was you, confirm the address here (the link works for {LINK_DAYS} days):\n{link}\n\n'
        f'We then check the request and email you the outcome. If it was not you, ignore this email '
        f'and nothing changes.\n\nJunior Mining Intelligence\n{_site()}'
    ), f'service claim link {claim.pk}')
    return claim, None


def verify(token: str) -> Tuple[Optional[object], Optional[str]]:
    from .models.services import ServiceClaimRequest

    token = (token or '').strip()
    if not token or len(token) > 200:
        return None, 'That link is not valid.'
    claim = (ServiceClaimRequest.objects.select_related('provider', 'user')
             .filter(token_hash=_hash(token)).first())
    if claim is None:
        return None, 'That link is not valid.'
    if claim.status != 'awaiting_email':
        return claim, None  # a second click: already confirmed, nothing to do
    if claim.created_at < timezone.now() - timedelta(days=LINK_DAYS):
        claim.status = 'cancelled'
        claim.save(update_fields=['status'])
        return None, f'That link is more than {LINK_DAYS} days old. Ask again from the firm\'s page.'
    claim.email_verified_at = timezone.now()
    claim.status = 'pending'
    claim.save(update_fields=['email_verified_at', 'status'])
    from .email_service import EmailService
    EmailService.send_admin_notice(
        f'Directory {claim.intent}: {claim.provider.name}',
        f'{claim.user.email} ({claim.job_title}, {claim.work_email}) asks to {claim.get_intent_display().lower()} '
        f'"{claim.provider.name}" (website domain: {claim.provider.domain or "none on record"}; '
        f'email domain {"matches" if claim.domain_matches else "does not match"}).\n\n'
        f'Message: {claim.message or "(none)"}\n\nReview: {_site()}/admin/service-providers')
    return claim, None


def decide(claim, reviewer, approve: bool, notes: str = '') -> Optional[str]:
    """Apply an admin's decision. None on success, else why not."""
    from .models.services import ServiceProviderMember
    from .service_directory import bump_cache

    if claim.status != 'pending':
        return f'This request is {claim.get_status_display().lower()}, not waiting for review.'
    p = claim.provider
    with transaction.atomic():
        claim.status = 'approved' if approve else 'rejected'
        claim.reviewer = reviewer
        claim.review_notes = (notes or '').strip()[:500]
        claim.reviewed_at = timezone.now()
        claim.save(update_fields=['status', 'reviewer', 'review_notes', 'reviewed_at'])
        if approve and claim.intent == 'claim':
            via = 'domain_email' if claim.domain_matches else 'admin'
            ServiceProviderMember.objects.get_or_create(user=claim.user, provider=p, defaults={'verified_via': via})
            if p.status == 'unclaimed':
                p.status = 'claimed'
            p.verified_at, p.verified_by, p.verification_method = timezone.now(), reviewer, via
            p.save(update_fields=['status', 'verified_at', 'verified_by', 'verification_method', 'updated_at'])
        elif approve and claim.intent == 'remove':
            p.status = 'opted_out'
            p.save(update_fields=['status', 'updated_at'])
    bump_cache()

    if approve and claim.intent == 'claim':
        text = (f'Your claim of {p.name} in the Junior Mining Intelligence directory was approved. '
                f'You can edit the profile here:\n{_site()}/account/service-listing\n\n'
                f'The page itself: {_site()}{p.profile_path}')
    elif approve:
        text = (f'As you asked, {p.name} has been removed from the Junior Mining Intelligence directory. '
                f'Its page now answers "not found", and Ask Socrates no longer lists it.')
    else:
        text = (f'Your request about {p.name} in the Junior Mining Intelligence directory was not approved.'
                + (f'\n\nNote from the reviewer: {claim.review_notes}' if claim.review_notes else '')
                + '\n\nReply to this email if you think that is wrong.')
    _send(claim.user.email, f'Your request about {p.name}', text, f'service claim decision {claim.pk}')
    return None
