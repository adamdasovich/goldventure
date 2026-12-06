"""
Email Notification Utilities
Sends email alerts for important system events like NI 43-101 discoveries and new financings
"""

import logging
from django.core.mail import send_mail
from django.conf import settings
from django.template.loader import render_to_string
from django.utils.html import strip_tags

from .email_service import _get_sendgrid_api_key

logger = logging.getLogger(__name__)


def _parse_from_email():
    """DEFAULT_FROM_EMAIL is written as "Name <addr>"; SendGrid wants them apart."""
    raw = getattr(settings, 'DEFAULT_FROM_EMAIL', '') or 'noreply@juniorminingintelligence.com'
    if '<' in raw and '>' in raw:
        return raw.split('<')[1].split('>')[0].strip(), raw.split('<')[0].strip()
    return raw, 'Junior Mining Intelligence'


def _deliver(subject, plain_message, html_message, recipient):
    """
    Send one notification through the SendGrid Web API, falling back to SMTP.

    These four alerts used Django's send_mail over SMTP while the rest of the
    platform's mail already went through the API. That difference was invisible
    until it mattered: DigitalOcean blocks outbound 25/465/587 on this droplet,
    so every one of them connected to nothing and hung until Celery's soft time
    limit killed the task. Nothing was sent, nothing was logged as sent, and
    nothing appeared in any Sent folder. Fixed on 2026-08-27 by moving
    EMAIL_PORT to 2525, which SendGrid also listens on; going over HTTPS here
    means no blocked port can reproduce it.

    SMTP remains the fallback for local development, where SENDGRID_API_KEY is
    usually absent. Raises on failure so the callers' existing try/except keeps
    logging the same way.
    """
    api_key = _get_sendgrid_api_key()
    if not (api_key and api_key.startswith('SG.')):
        logger.info("SendGrid key absent; sending %r over SMTP instead", subject)
        send_mail(
            subject=subject,
            message=plain_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            html_message=html_message,
            fail_silently=False,
        )
        return True

    from sendgrid import SendGridAPIClient
    from sendgrid.helpers.mail import Mail, Email, To, Content, HtmlContent

    from_email, from_name = _parse_from_email()
    message = Mail(
        from_email=Email(from_email, from_name),
        to_emails=To(recipient),
        subject=subject,
        plain_text_content=Content("text/plain", plain_message),
        html_content=HtmlContent(html_message),
    )

    response = SendGridAPIClient(api_key).send(message)
    # 2xx is accepted-for-delivery; anything else is a failure worth raising so
    # the caller logs it rather than reporting a send that did not happen.
    if not 200 <= response.status_code < 300:
        raise RuntimeError(
            f"SendGrid rejected the message with status {response.status_code}"
        )
    return True


def mail_recipients_once(key, ttl, subject, text, log_tag):
    """
    Mail a plain operational alert to the Socrates report recipients
    (socrates_quality.report_recipients: the superusers, unless
    SOCRATES_REPORT_EMAILS says otherwise), at most once per `ttl` seconds.

    `key` is the cache key that records a delivered alert; it is set only
    after one delivery succeeded, because a key claimed before the attempt
    silenced six hours of outage when the recipient list was empty
    (claude_integration/billing.py, 2026-10-22). `key + ':sending'` is held
    for two minutes while one process mails, so parallel failures do not
    each send. Returns True when at least one copy was delivered; raises
    nothing the caller has to handle beyond what the cache itself raises.
    """
    import time

    from django.core.cache import cache
    from django.utils.html import escape

    from core.socrates_quality import report_recipients

    if cache.get(key) is not None:
        return False
    if not cache.add(f'{key}:sending', time.time(), 120):
        return False
    recipients = report_recipients()
    if not recipients:
        logger.error(f'{log_tag} nobody to mail: SOCRATES_REPORT_EMAILS is unset '
                     'and no superuser has a real address')
        return False
    html = '<pre style="font: 13px/1.4 monospace">' + escape(text) + '</pre>'
    delivered = 0
    for email in recipients:
        try:
            _deliver(subject, text, html, email)
            delivered += 1
        except Exception:  # noqa: BLE001
            logger.exception(f'{log_tag} could not mail {email}')
    if delivered:
        cache.set(key, time.time(), ttl)
    else:
        logger.error(f'{log_tag} no delivery succeeded; will retry on the next error')
    return delivered > 0


def send_ni43101_discovery_notification(document, company):
    """
    Send email notification when a new NI 43-101 report is discovered.

    Args:
        document: Document instance (NI 43-101 report)
        company: Company instance
    """
    subject = f'🔔 New NI 43-101 Report Discovered: {company.name}'

    # Email content
    html_message = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px; background-color: #f5f5f5;">
            <div style="background-color: #ffffff; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                <h2 style="color: #D4AF37; margin-top: 0;">New NI 43-101 Report Discovered</h2>

                <div style="background-color: #f9f9f9; padding: 20px; border-left: 4px solid #D4AF37; margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>Company:</strong> {company.name}</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Ticker:</strong> {company.ticker_symbol}</p>' if company.ticker_symbol else ''}
                    <p style="margin: 0 0 10px 0;"><strong>Document Title:</strong> {document.title}</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Document Date:</strong> {document.document_date}</p>' if document.document_date else ''}
                    {f'<p style="margin: 0;"><strong>URL:</strong> <a href="{document.file_url}" style="color: #D4AF37;">{document.file_url}</a></p>' if document.file_url else ''}
                </div>

                <p style="color: #666; font-size: 14px; margin-top: 20px;">
                    This NI 43-101 report was automatically discovered and will be processed for resource estimates,
                    economic data, and added to the RAG system for chatbot queries.
                </p>

                <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #ddd;">
                    <p style="color: #999; font-size: 12px; margin: 0;">
                        Junior Mining Intelligence Platform<br>
                        Automated Document Discovery System
                    </p>
                </div>
            </div>
        </div>
    </body>
    </html>
    """

    plain_message = f"""
New NI 43-101 Report Discovered

Company: {company.name}
{'Ticker: ' + company.ticker_symbol if company.ticker_symbol else ''}
Document Title: {document.title}
{'Document Date: ' + str(document.document_date) if document.document_date else ''}
{'URL: ' + document.file_url if document.file_url else ''}

This NI 43-101 report was automatically discovered and will be processed for resource estimates,
economic data, and added to the RAG system for chatbot queries.

---
Junior Mining Intelligence Platform
Automated Document Discovery System
    """

    try:
        _deliver(subject, plain_message, html_message, settings.NI43101_NOTIFICATION_EMAIL)
        logger.info(f"Sent NI 43-101 discovery notification for {company.name}")
        return True
    except Exception as e:
        logger.error(f"Failed to send NI 43-101 notification: {str(e)}")
        return False


def send_financing_flag_notification(flag, company, news_release):
    """
    Send email notification when a news release is flagged for potential financing.

    Args:
        flag: NewsReleaseFlag instance
        company: Company instance
        news_release: NewsRelease instance
    """
    subject = f'🚩 Financing Alert: {company.name} - News Release Flagged'

    # Jev verdict line, when the decision model ran on this release
    jev_line = ''
    if getattr(flag, 'jev_probability', None) is not None:
        kind = (flag.jev_financing_type or '').replace('_', ' ')
        stage = getattr(flag, 'jev_stage', '') or ''
        text = f'{flag.jev_probability:.0%} likely a financing'
        if kind and kind != 'none':
            text += f', reads as {kind}'
        if stage == 'new':
            text += ', a new announcement'
        elif stage == 'update':
            text += ', an update on a round announced earlier'
            try:
                from core.financing_decisions import recent_financings
                # A round is named only when it is the only one in the
                # window; the date alone picked the wrong one about half
                # the time (22 right of 47).
                on_file = list(recent_financings(company, news_release.release_date)[:3])
            except Exception:  # noqa: BLE001 - the email must go out regardless
                on_file = []
            if len(on_file) == 1:
                existing = on_file[0]
                amount = f'${existing.amount_raised_usd:,.0f}' if existing.amount_raised_usd else 'amount not set'
                text += f' (on file: {existing.announced_date}, {amount})'
            elif on_file:
                count = '3 or more' if len(on_file) > 2 else '2'
                # recent_financings' window: 120 days before to 14 after.
                text += f' ({count} rounds on file announced near this release; check which one)'
        jev_line = f'<p style="margin: 0 0 10px 0; color: #856404;"><strong>Jev:</strong> {text}</p>'

    # Email content
    html_message = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px; background-color: #f5f5f5;">
            <div style="background-color: #ffffff; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                <h2 style="color: #D4AF37; margin-top: 0;">🚩 Potential Financing Detected</h2>

                <div style="background-color: #fff9e6; padding: 20px; border-left: 4px solid #ffc107; margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>Company:</strong> {company.name}</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Ticker:</strong> {company.ticker_symbol}</p>' if company.ticker_symbol else ''}
                    <p style="margin: 0 0 10px 0;"><strong>News Title:</strong> {news_release.title}</p>
                    <p style="margin: 0 0 10px 0;"><strong>Release Date:</strong> {news_release.release_date}</p>
                    <p style="margin: 0;"><strong>URL:</strong> <a href="{news_release.url}" style="color: #D4AF37;">{news_release.url}</a></p>
                </div>

                <div style="margin: 20px 0;">
                    {jev_line}
                    <p style="margin: 0 0 10px 0; color: #856404;"><strong>Detected Keywords:</strong></p>
                    <div style="display: flex; flex-wrap: wrap; gap: 8px;">
                        {''.join([f'<span style="display: inline-block; padding: 4px 12px; background-color: #D4AF37; color: white; border-radius: 4px; font-size: 14px; margin-right: 8px; margin-bottom: 8px;">{kw}</span>' for kw in flag.detected_keywords])}
                    </div>
                </div>

                <div style="background-color: #e3f2fd; padding: 15px; border-left: 4px solid #2196F3; margin: 20px 0;">
                    <p style="margin: 0; color: #1565C0;"><strong>⚡ Action Required:</strong></p>
                    <p style="margin: 5px 0 0 0; color: #1565C0; font-size: 14px;">
                        Review this news release at <a href="https://juniorminingintelligence.com/admin/news-flags" style="color: #1565C0; text-decoration: underline;">Admin Panel → News Flags</a>
                    </p>
                </div>

                <p style="color: #666; font-size: 14px; margin-top: 20px;">
                    This news release was automatically flagged by the financing detection system based on the title{' and the Jev decision model' if jev_line else ''}.
                    Please review and confirm if this represents an actual financing announcement.
                </p>

                <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #ddd;">
                    <p style="color: #999; font-size: 12px; margin: 0;">
                        Junior Mining Intelligence Platform<br>
                        Automated Financing Detection System
                    </p>
                </div>
            </div>
        </div>
    </body>
    </html>
    """

    plain_message = f"""
🚩 Potential Financing Detected

Company: {company.name}
{'Ticker: ' + company.ticker_symbol if company.ticker_symbol else ''}
News Title: {news_release.title}
Release Date: {news_release.release_date}
URL: {news_release.url}

Detected Keywords: {', '.join(flag.detected_keywords)}

⚡ Action Required:
Review this news release at: https://juniorminingintelligence.com/admin/news-flags

This news release was automatically flagged by the financing detection system based on keywords in the title.
Please review and confirm if this represents an actual financing announcement.

---
Junior Mining Intelligence Platform
Automated Financing Detection System
    """

    try:
        _deliver(subject, plain_message, html_message, settings.FINANCING_NOTIFICATION_EMAIL)
        logger.info(f"Sent financing flag notification for {company.name}")
        return True
    except Exception as e:
        logger.error(f"Failed to send financing flag notification: {str(e)}")
        return False


def send_financing_created_notification(financing, company, news_release=None):
    """
    Send email notification when a new financing is created.

    Args:
        financing: Financing instance
        company: Company instance
        news_release: Optional NewsRelease instance (if created from flagged news)
    """
    subject = f'💰 New Financing Created: {company.name} - ${financing.amount_raised_usd:,.0f}'

    # Format financing details
    financing_type = financing.get_financing_type_display()
    status = financing.get_status_display()

    # Email content
    html_message = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px; background-color: #f5f5f5;">
            <div style="background-color: #ffffff; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                <h2 style="color: #D4AF37; margin-top: 0;">New Financing Created</h2>

                <div style="background-color: #f9f9f9; padding: 20px; border-left: 4px solid #D4AF37; margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>Company:</strong> {company.name}</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Ticker:</strong> {company.ticker_symbol}</p>' if company.ticker_symbol else ''}
                    <p style="margin: 0 0 10px 0;"><strong>Financing Type:</strong> {financing_type}</p>
                    <p style="margin: 0 0 10px 0;"><strong>Status:</strong> {status}</p>
                    <p style="margin: 0 0 10px 0;"><strong>Amount Raised:</strong> ${financing.amount_raised_usd:,.2f} USD</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Price Per Share:</strong> ${financing.price_per_share}</p>' if financing.price_per_share else ''}
                    {f'<p style="margin: 0 0 10px 0;"><strong>Shares Issued:</strong> {financing.shares_issued:,}</p>' if financing.shares_issued else ''}
                    <p style="margin: 0 0 10px 0;"><strong>Announced Date:</strong> {financing.announced_date}</p>
                    {f'<p style="margin: 0 0 10px 0;"><strong>Closing Date:</strong> {financing.closing_date}</p>' if financing.closing_date else ''}
                    {f'<p style="margin: 0 0 10px 0;"><strong>Lead Agent:</strong> {financing.lead_agent}</p>' if financing.lead_agent else ''}
                    {f'<p style="margin: 0;"><strong>Has Warrants:</strong> Yes (Strike: ${financing.warrant_strike_price})</p>' if financing.has_warrants else '<p style="margin: 0;"><strong>Has Warrants:</strong> No</p>'}
                </div>

                {f'''
                <div style="background-color: #fff9e6; padding: 15px; border-left: 4px solid #ffc107; margin: 20px 0;">
                    <p style="margin: 0 0 10px 0; color: #856404;"><strong>📰 Source:</strong></p>
                    <p style="margin: 0; font-size: 14px;">{news_release.title}</p>
                    <p style="margin: 5px 0 0 0;"><a href="{news_release.url}" style="color: #D4AF37; font-size: 14px;">View News Release →</a></p>
                </div>
                ''' if news_release else ''}

                {f'''
                <div style="margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>Use of Proceeds:</strong></p>
                    <p style="margin: 0; color: #666; font-size: 14px;">{financing.use_of_proceeds}</p>
                </div>
                ''' if financing.use_of_proceeds else ''}

                {f'''
                <div style="margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>Notes:</strong></p>
                    <p style="margin: 0; color: #666; font-size: 14px;">{financing.notes}</p>
                </div>
                ''' if financing.notes else ''}

                <p style="color: #666; font-size: 14px; margin-top: 20px;">
                    {'This financing was automatically detected from a news release and confirmed by a superuser.' if news_release else 'This financing was manually created by a superuser.'}
                </p>

                <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #ddd;">
                    <p style="color: #999; font-size: 12px; margin: 0;">
                        Junior Mining Intelligence Platform<br>
                        {'Automated Financing Detection System' if news_release else 'Financing Management System'}
                    </p>
                </div>
            </div>
        </div>
    </body>
    </html>
    """

    plain_message = f"""
New Financing Created

Company: {company.name}
{'Ticker: ' + company.ticker_symbol if company.ticker_symbol else ''}
Financing Type: {financing_type}
Status: {status}
Amount Raised: ${financing.amount_raised_usd:,.2f} USD
{'Price Per Share: $' + str(financing.price_per_share) if financing.price_per_share else ''}
{'Shares Issued: ' + f'{financing.shares_issued:,}' if financing.shares_issued else ''}
Announced Date: {financing.announced_date}
{'Closing Date: ' + str(financing.closing_date) if financing.closing_date else ''}
{'Lead Agent: ' + financing.lead_agent if financing.lead_agent else ''}
Has Warrants: {'Yes (Strike: $' + str(financing.warrant_strike_price) + ')' if financing.has_warrants else 'No'}

{f'''
Source News Release:
{news_release.title}
{news_release.url}
''' if news_release else ''}

{'Use of Proceeds: ' + financing.use_of_proceeds if financing.use_of_proceeds else ''}

{'Notes: ' + financing.notes if financing.notes else ''}

{'This financing was automatically detected from a news release and confirmed by a superuser.' if news_release else 'This financing was manually created by a superuser.'}

---
Junior Mining Intelligence Platform
{'Automated Financing Detection System' if news_release else 'Financing Management System'}
    """

    try:
        _deliver(subject, plain_message, html_message, settings.FINANCING_NOTIFICATION_EMAIL)
        logger.info(f"Sent financing notification for {company.name} - ${financing.amount_raised_usd:,.0f}")
        return True
    except Exception as e:
        logger.error(f"Failed to send financing notification: {str(e)}")
        return False


def send_editor_question_notification(thread, message):
    """Alert the editor that a user asked a question from the "Message the Editor" widget.

    The widget is a live WebSocket chat, but nobody sits on the inbox all day,
    so an unanswered question would otherwise just sit there. Throttled by the
    caller (see core.tasks.notify_editor_question_task) so a burst of messages
    in one conversation produces one email, not ten.

    Args:
        thread: EditorQuestionThread instance
        message: EditorQuestionMessage instance that triggered the alert
    """
    asker = thread.user
    asker_name = asker.get_full_name() or asker.username
    inbox_url = 'https://juniorminingintelligence.com/admin/ask-editor'

    subject = f'💬 Question from {asker_name} — Message the Editor'

    html_message = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px; background-color: #f5f5f5;">
            <div style="background-color: #ffffff; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
                <h2 style="color: #D4AF37; margin-top: 0;">New question from a reader</h2>

                <div style="background-color: #f9f9f9; padding: 20px; border-left: 4px solid #D4AF37; margin: 20px 0;">
                    <p style="margin: 0 0 10px 0;"><strong>From:</strong> {asker_name} ({asker.username})</p>
                    <p style="margin: 0 0 10px 0;"><strong>Email:</strong> {asker.email or 'not set'}</p>
                    <p style="margin: 0 0 16px 0;"><strong>Asked:</strong> {message.created_at.strftime('%b %d, %Y at %I:%M %p UTC')}</p>
                    <p style="margin: 0; white-space: pre-wrap;">{strip_tags(message.content)}</p>
                </div>

                <p style="margin: 24px 0;">
                    <a href="{inbox_url}"
                       style="background-color: #D4AF37; color: #1e293b; padding: 12px 24px;
                              border-radius: 6px; text-decoration: none; font-weight: bold;">
                        Reply in the editor inbox
                    </a>
                </p>

                <p style="color: #666; font-size: 14px;">
                    Replies you send from the inbox appear in the reader's widget instantly.
                </p>

                <div style="margin-top: 30px; padding-top: 20px; border-top: 1px solid #ddd;">
                    <p style="color: #999; font-size: 12px; margin: 0;">
                        Junior Mining Intelligence Platform<br>
                        Message the Editor
                    </p>
                </div>
            </div>
        </div>
    </body>
    </html>
    """

    plain_message = f"""
New question from a reader

From: {asker_name} ({asker.username})
Email: {asker.email or 'not set'}
Asked: {message.created_at.strftime('%b %d, %Y at %I:%M %p UTC')}

{strip_tags(message.content)}

Reply in the editor inbox: {inbox_url}

---
Junior Mining Intelligence Platform
Message the Editor
    """

    recipient = getattr(settings, 'EDITOR_NOTIFICATION_EMAIL', '') or ''
    if not recipient:
        logger.warning("EDITOR_NOTIFICATION_EMAIL is not set; skipping editor question alert")
        return False

    try:
        _deliver(subject, plain_message, html_message, recipient)
        logger.info(f"Sent editor question notification for thread {thread.id}")
        return True
    except Exception as e:
        logger.error(f"Failed to send editor question notification: {str(e)}")
        return False


def _report_digest_recipient():
    """
    ADMIN_EMAIL, the admin-notice recipient; when that is the placeholder
    or unset, the technical-report alert mailbox. Production's .env had no
    ADMIN_EMAIL until 2026-12-05, so it read the settings default
    admin@example.com and an admin-only digest would have reached no one.
    """
    for name in ('ADMIN_EMAIL', 'NI43101_NOTIFICATION_EMAIL'):
        address = (getattr(settings, name, '') or '').strip()
        if address and not address.endswith('@example.com'):
            return address
    return ''


def send_report_hunt_digest(entries, stats=None):
    """
    Email the admin the flags the nightly report hunt auto-queued; nothing
    when it queued none. Entries come from core.report_hunt_digest.entry().

    It goes through _deliver rather than EmailService.send_admin_notice: that
    one hands SendGrid the whole DEFAULT_FROM_EMAIL ('Junior Mining
    Intelligence <noreply@...>') as the address, since sendgrid 6.12.5 only
    splits that form when no name is passed, and it has never been seen to
    send. _deliver splits it and has sent the discovery and financing alerts
    over the Web API since 2026-08-27 (outbound SMTP is blocked on the
    droplet).
    """
    if not entries:
        return False
    recipient = _report_digest_recipient()
    if not recipient:
        logger.warning("Neither ADMIN_EMAIL nor NI43101_NOTIFICATION_EMAIL is set; "
                       "skipping the report hunt digest")
        return False

    from core.report_hunt_digest import format_digest

    subject, plain_message, html_message = format_digest(entries, stats)
    try:
        _deliver(f"[JMI] {subject}", plain_message, html_message, recipient)
        logger.info("Sent report hunt digest: %d flag(s)", len(entries))
        return True
    except Exception as e:
        logger.error(f"Failed to send report hunt digest: {str(e)}")
        return False
