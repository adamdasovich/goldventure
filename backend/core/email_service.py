"""
Email Service for GoldVenture Platform

Handles sending transactional emails for:
- Order confirmations
- Shipping notifications
- Digital download links

Uses SendGrid Web API for reliable email delivery.
"""

import logging
import os
import re
from html import unescape as html_unescape
from django.conf import settings
from django.utils.html import escape, strip_tags
from celery.exceptions import SoftTimeLimitExceeded

logger = logging.getLogger(__name__)

SITE_URL = 'https://juniorminingintelligence.com'

# An href into the site, in either quote style; the URL stops at the quote.
_SITE_HREF = re.compile(
    r'href=(["\'])(https://(?:www\.)?juniorminingintelligence\.com(?:[/?#][^"\']*)?)\1'
)


def utm_url(url, campaign):
    """`url` with utm_source=email, utm_medium=email and utm_campaign added,
    for GA4 to tell a visit from an email apart from direct traffic.

    Left alone: unsubscribe links (a click there is not a visit, and the
    token must reach the view untouched), /api/ URLs (served by Django, which
    runs no analytics), and a URL that already carries utm_ tags. Written
    with &amp; because the result goes into an HTML attribute."""
    if '/unsubscribe' in url or '/api/' in url or 'utm_' in url:
        return url
    base, hash_mark, fragment = url.partition('#')
    if base.rstrip('/') == SITE_URL or base.rstrip('/') == SITE_URL.replace('://', '://www.'):
        base = base.rstrip('/') + '/'
    joiner = '&amp;' if '?' in base else '?'
    tagged = (f'{base}{joiner}utm_source=email&amp;utm_medium=email'
              f'&amp;utm_campaign={campaign}')
    return f'{tagged}{hash_mark}{fragment}'


def add_utm(html, campaign):
    """utm_url() applied to every link into the site in an email's HTML."""
    return _SITE_HREF.sub(
        lambda m: f'href={m.group(1)}{utm_url(m.group(2), campaign)}{m.group(1)}',
        html or '',
    )


def snapshot_cite_line(week_ending):
    """The Weekly Snapshot's citation for one week, as the report page's
    "Use these figures" block gives it (`weeklyCiteLine` in
    frontend/lib/weeklyReportLinks.ts; keep the two in step)."""
    label = f'{week_ending:%B} {week_ending.day}, {week_ending.year}'
    return (
        f'Junior Mining Intelligence, "Weekly Snapshot, week ending {label}", '
        f'{SITE_URL}/reports/weekly/{week_ending.isoformat()} (CC BY 4.0).'
    )


def snapshot_attribution_html(week_ending):
    """The Friday email's attribution paragraph: the licence, the week's
    citation and a link to the page's "Use these figures" block. The
    citation's address is text, not a link, so a copy of it carries no
    utm tags."""
    cite = snapshot_cite_line(week_ending)
    page = f'{SITE_URL}/reports/weekly/{week_ending.isoformat()}#use-these-figures'
    return (
        f'<p style="margin:0 0 8px 0;">Quoting this report? The JMI index '
        f'levels and the figures it computes are free to republish with a link '
        f'(CC BY 4.0); the closing prices and the companies\' releases are not '
        f'covered. Cite as: {escape(cite)} '
        f'The report page\'s <a href="{page}" style="color:#555;">Use these '
        f'figures</a> section also has a link to copy and the JMI chart to '
        # The newline is the plain-text part's line break (strip_tags).
        f'embed.</p>\n'
    )


def email_href(url, base=''):
    """`url` as a link a mail client can open, or None.

    Scraped release URLs are sometimes site-relative ('/wp-content/...pdf';
    the web app resolves them in lib/newsReleases.ts releaseHref), and an
    href like that is dead in every mail client. Resolved against `base`
    (the company's website) when it is one; anything that is not http(s)
    after that (mailto:, javascript:, a bare path with no base) is dropped,
    and the caller shows the title without a link."""
    from urllib.parse import urljoin

    url = (url or '').strip()
    if not url:
        return None
    if url.startswith('//'):
        url = 'https:' + url
    elif not url.lower().startswith(('http://', 'https://')):
        base = (base or '').strip()
        if not base.lower().startswith(('http://', 'https://')):
            return None
        url = urljoin(base if base.endswith('/') else base + '/', url)
    return url if url.lower().startswith(('http://', 'https://')) else None


# A recurring Socrates answer in the Saturday email is cut to about this much
# text; the full answer is one link away.
RECURRING_ANSWER_CHARS = 1200

_MD_LINK = re.compile(r'\[([^\]]+)\]\([^)]*\)')
_MD_CODE = re.compile(r'`([^`]+)`')
_MD_BOLD = re.compile(r'\*\*(.+?)\*\*')
_MD_HEADING = re.compile(r'^\s{0,3}#{1,6}\s+(.*)$')
_MD_BULLET = re.compile(r'^\s*[-*+]\s+(.*)$')
_MD_NUMBERED = re.compile(r'^\s*(\d+)[.)]\s+(.*)$')
# A horizontal rule or a table's |---|:--:| separator row.
_MD_RULE = re.compile(r'^\s*\|?[\s:|-]*-{2,}[\s:|-]*\|?\s*$')

_MD_BLOCK_HTML = {
    'h': '<div style="color:#f1f5f9;font-weight:600;margin:10px 0 4px;">{}</div>',
    'p': '<p style="margin:0 0 8px;">{}</p>',
    'li': '<div style="margin:0 0 4px;padding-left:10px;">{}</div>',
}


def _md_plain(text):
    """Inline markdown dropped: link text kept, code and bold marks removed."""
    return _MD_CODE.sub(r'\1', _MD_LINK.sub(r'\1', text)).replace('**', '')


def _md_inline_html(text):
    """Escaped text with **bold** kept. Links become their text: an email
    full of the answer's sources reads as a link farm, and the dialogue one
    click away has them all."""
    out = escape(_MD_CODE.sub(r'\1', _MD_LINK.sub(r'\1', text)))
    return _MD_BOLD.sub(r'<strong style="color:#f1f5f9;">\1</strong>', out).replace('**', '')


def _markdown_email_html(md, limit):
    """(html, truncated): a Socrates markdown answer (the subset
    SocratesMarkdown renders: headings, bold, lists, tables, links) as
    inline-styled paragraphs and lines a mail client shows as written, cut
    at a word boundary after about `limit` characters of text. A table
    becomes one line per row, cells separated by middots."""
    blocks, para = [], []

    def flush():
        if para:
            blocks.append(('p', ' '.join(para)))
            para.clear()

    for raw in (md or '').splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith('[[follow-up]]') or _MD_RULE.match(line):
            continue
        heading = _MD_HEADING.match(line)
        bullet = _MD_BULLET.match(line)
        numbered = _MD_NUMBERED.match(line)
        if heading:
            flush()
            blocks.append(('h', heading.group(1)))
        elif bullet:
            flush()
            blocks.append(('li', '• ' + bullet.group(1)))
        elif numbered:
            flush()
            blocks.append(('li', f'{numbered.group(1)}. {numbered.group(2)}'))
        elif line.startswith('|'):
            flush()
            cells = [c.strip() for c in line.strip('|').split('|')]
            blocks.append(('li', ' · '.join(c for c in cells if c)))
        else:
            para.append(line)
    flush()

    html, used = [], 0
    for kind, text in blocks:
        plain = _md_plain(text)
        if used + len(plain) > limit:
            room = limit - used
            if room > 40:
                cut = plain[:room].rsplit(' ', 1)[0].rstrip(',;:.') + '…'
                html.append(_MD_BLOCK_HTML[kind].format(escape(cut)))
            return ''.join(html), True
        html.append(_MD_BLOCK_HTML[kind].format(_md_inline_html(text)))
        used += len(plain)
    return ''.join(html), False


def _get_sendgrid_api_key():
    """Get SendGrid API key from settings or environment"""
    # Check settings first (EMAIL_HOST_PASSWORD stores the API key)
    api_key = getattr(settings, 'EMAIL_HOST_PASSWORD', None)
    if not api_key:
        api_key = os.getenv('SENDGRID_API_KEY') or os.getenv('EMAIL_HOST_PASSWORD')
    return api_key


class EmailService:
    """Service class for sending transactional emails using SendGrid Web API"""

    @staticmethod
    def is_configured():
        """Check if SendGrid is properly configured"""
        api_key = _get_sendgrid_api_key()
        return api_key and api_key.startswith('SG.')

    @staticmethod
    def send_admin_notice(subject, text):
        """Plain-text note to ADMIN_EMAIL for operational warnings."""
        to_email = getattr(settings, 'ADMIN_EMAIL', '')
        if not to_email or not EmailService.is_configured():
            logger.warning("Admin notice not sent (email not configured): %s", subject)
            return False
        return EmailService._send_html(
            to_email, f"[JMI] {subject}", None, text, f"admin notice '{subject}'",
        )

    @staticmethod
    def send_order_confirmation(order):
        """
        Send order confirmation email after successful purchase.
        Uses SendGrid Web API for reliable delivery.

        Args:
            order: StoreOrder instance with items prefetched
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping order confirmation email")
            return False

        # Get recipient email
        recipient_email = order.customer_email
        if not recipient_email and order.user:
            recipient_email = order.user.email

        if not recipient_email:
            logger.warning(f"No email address for order {order.id}")
            return False

        # Build context
        try:
            context = EmailService._build_order_context(order)
        except Exception as e:
            logger.error(f"Failed to build email context for order {order.id}: {str(e)}")
            return False

        try:
            html_content = EmailService._render_order_confirmation_html(context)
            text_content = html_unescape(strip_tags(html_content))
        except Exception as e:
            logger.error(f"Failed to render order confirmation email for order {order.id}: {str(e)}")
            return False

        return EmailService._send_html(
            recipient_email, f"Order Confirmation - #{context['order_id']}",
            html_content, text_content,
            f"order confirmation email for order {context['order_id']} to {recipient_email}",
        )

    @staticmethod
    def _build_order_context(order):
        """Build context dictionary for order email templates"""
        items = []
        has_digital = False
        has_physical = False

        for item in order.items.all():
            item_data = {
                'name': item.product_name,
                'variant': item.variant_name,
                'quantity': item.quantity,
                'unit_price': item.price_cents / 100,
                'total': item.line_total_cents / 100,
                'is_digital': bool(item.digital_download_url),
                'download_url': item.digital_download_url,
            }
            items.append(item_data)

            if item.digital_download_url:
                has_digital = True
            else:
                has_physical = True

        # Format shipping address
        shipping_address = None
        if order.shipping_address and isinstance(order.shipping_address, dict):
            addr = order.shipping_address
            if addr.get('line1'):
                shipping_address = {
                    'name': addr.get('name', ''),
                    'line1': addr.get('line1', ''),
                    'line2': addr.get('line2', ''),
                    'city': addr.get('city', ''),
                    'state': addr.get('state', ''),
                    'postal_code': addr.get('postal_code', ''),
                    'country': addr.get('country', ''),
                }

        return {
            'order_id': order.id,
            'order_date': order.created_at,
            'items': items,
            'subtotal': order.subtotal_cents / 100,
            'shipping': order.shipping_cents / 100,
            'tax': order.tax_cents / 100,
            'total': order.total_cents / 100,
            'shipping_address': shipping_address,
            'has_digital': has_digital,
            'has_physical': has_physical,
            'tracking_number': order.tracking_number,
            # Same isinstance guard as the block above — a non-dict value in
            # the JSON field raised AttributeError here and the paid customer
            # silently got no confirmation email
            'customer_name': order.shipping_address.get('name', '')
                             if isinstance(order.shipping_address, dict) else '',
            'site_url': 'https://juniorminingintelligence.com',
        }

    @staticmethod
    def _render_order_confirmation_html(context):
        """Render order confirmation email as HTML"""
        # Inline HTML template for better email client compatibility
        items_html = ""
        for item in context['items']:
            # escape(): product, variant and address text are typed by the
            # customer or a store admin and land in HTML (audit 2026-10-24).
            variant_text = f" - {escape(item['variant'])}" if item['variant'] else ""
            download_link = ""
            if item['is_digital'] and item['download_url']:
                download_link = f'''
                    <div style="margin-top: 8px;">
                        <a href="{escape(item['download_url'])}" style="color: #D4AF37; text-decoration: none; font-size: 14px;">
                            📥 Download Now
                        </a>
                    </div>
                '''

            items_html += f'''
                <tr>
                    <td style="padding: 16px 0; border-bottom: 1px solid #334155;">
                        <div style="font-weight: 500; color: #F1F5F9;">{escape(item['name'])}{variant_text}</div>
                        <div style="font-size: 14px; color: #94A3B8; margin-top: 4px;">
                            Qty: {item['quantity']} × ${item['unit_price']:.2f}
                        </div>
                        {download_link}
                    </td>
                    <td style="padding: 16px 0; border-bottom: 1px solid #334155; text-align: right; color: #F1F5F9; font-weight: 500;">
                        ${item['total']:.2f}
                    </td>
                </tr>
            '''

        # Shipping address section
        shipping_html = ""
        if context['has_physical'] and context['shipping_address']:
            addr = context['shipping_address']
            shipping_html = f'''
                <div style="margin-top: 32px; padding-top: 24px; border-top: 1px solid #334155;">
                    <h3 style="color: #D4AF37; font-size: 16px; margin: 0 0 12px 0;">Shipping Address</h3>
                    <div style="color: #94A3B8; font-size: 14px; line-height: 1.6;">
                        <div>{escape(addr['name'])}</div>
                        <div>{escape(addr['line1'])}</div>
                        {'<div>' + escape(addr['line2']) + '</div>' if addr['line2'] else ''}
                        <div>{escape(addr['city'])}, {escape(addr['state'])} {escape(addr['postal_code'])}</div>
                        <div>{escape(addr['country'])}</div>
                    </div>
                </div>
            '''

        # Digital downloads notice
        digital_notice = ""
        if context['has_digital']:
            digital_notice = '''
                <div style="background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%); border: 1px solid #D4AF37; border-radius: 8px; padding: 16px; margin-top: 24px;">
                    <div style="color: #D4AF37; font-weight: 600; margin-bottom: 8px;">📚 Digital Downloads Ready</div>
                    <div style="color: #94A3B8; font-size: 14px;">
                        Your digital items are available for immediate download. Click the download links above or visit your
                        <a href="https://juniorminingintelligence.com/account/orders" style="color: #D4AF37;">orders page</a>.
                    </div>
                </div>
            '''

        # Shipping row
        shipping_row = ""
        if context['shipping'] > 0:
            shipping_row = f'''
                <tr>
                    <td style="padding: 8px 0; color: #94A3B8;">Shipping</td>
                    <td style="padding: 8px 0; text-align: right; color: #94A3B8;">${context['shipping']:.2f}</td>
                </tr>
            '''

        # Tax row
        tax_row = ""
        if context['tax'] > 0:
            tax_row = f'''
                <tr>
                    <td style="padding: 8px 0; color: #94A3B8;">Tax</td>
                    <td style="padding: 8px 0; text-align: right; color: #94A3B8;">${context['tax']:.2f}</td>
                </tr>
            '''

        from django.utils import timezone as dj_timezone

        html = f'''
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Order Confirmation</title>
</head>
<body style="margin: 0; padding: 0; background-color: #0F172A; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #0F172A;">
        <tr>
            <td align="center" style="padding: 40px 20px;">
                <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width: 600px;">

                    <!-- Header -->
                    <tr>
                        <td style="text-align: center; padding-bottom: 32px;">
                            <div style="font-size: 24px; font-weight: 700; color: #D4AF37; letter-spacing: 1px;">
                                JUNIOR GOLD MINING INTELLIGENCE
                            </div>
                        </td>
                    </tr>

                    <!-- Main Card -->
                    <tr>
                        <td style="background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%); border: 1px solid #334155; border-radius: 16px; padding: 32px;">

                            <!-- Success Icon -->
                            <div style="text-align: center; margin-bottom: 24px;">
                                <div style="display: inline-block; width: 64px; height: 64px; background: linear-gradient(135deg, #D4AF37 0%, #B8860B 100%); border-radius: 50%; line-height: 64px; font-size: 32px;">
                                    ✓
                                </div>
                            </div>

                            <!-- Title -->
                            <h1 style="color: #F1F5F9; font-size: 28px; text-align: center; margin: 0 0 8px 0;">
                                Thank You for Your Order!
                            </h1>
                            <p style="color: #94A3B8; text-align: center; margin: 0 0 32px 0;">
                                Order #{context['order_id']} has been confirmed
                            </p>

                            <!-- Order Items -->
                            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                                <thead>
                                    <tr>
                                        <th style="text-align: left; color: #64748B; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; padding-bottom: 12px; border-bottom: 1px solid #334155;">Item</th>
                                        <th style="text-align: right; color: #64748B; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; padding-bottom: 12px; border-bottom: 1px solid #334155;">Total</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {items_html}
                                </tbody>
                            </table>

                            <!-- Order Summary -->
                            <div style="margin-top: 24px; padding-top: 16px; border-top: 2px solid #334155;">
                                <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                                    <tr>
                                        <td style="padding: 8px 0; color: #94A3B8;">Subtotal</td>
                                        <td style="padding: 8px 0; text-align: right; color: #94A3B8;">${context['subtotal']:.2f}</td>
                                    </tr>
                                    {shipping_row}
                                    {tax_row}
                                    <tr>
                                        <td style="padding: 16px 0 0 0; color: #F1F5F9; font-size: 18px; font-weight: 600; border-top: 1px solid #334155;">Total</td>
                                        <td style="padding: 16px 0 0 0; text-align: right; color: #D4AF37; font-size: 18px; font-weight: 600; border-top: 1px solid #334155;">${context['total']:.2f}</td>
                                    </tr>
                                </table>
                            </div>

                            {digital_notice}
                            {shipping_html}

                            <!-- CTA Button -->
                            <div style="text-align: center; margin-top: 32px;">
                                <a href="https://juniorminingintelligence.com/account/orders"
                                   style="display: inline-block; background: linear-gradient(135deg, #D4AF37 0%, #B8860B 100%); color: #0F172A; text-decoration: none; padding: 14px 32px; border-radius: 8px; font-weight: 600; font-size: 16px;">
                                    View Your Orders
                                </a>
                            </div>

                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="text-align: center; padding-top: 32px;">
                            <p style="color: #64748B; font-size: 14px; margin: 0 0 8px 0;">
                                Questions about your order? Contact us at support@juniorminingintelligence.com
                            </p>
                            <p style="color: #475569; font-size: 12px; margin: 0;">
                                © {dj_timezone.localdate().year} Junior Mining Intelligence. All rights reserved.
                            </p>
                        </td>
                    </tr>

                </table>
            </td>
        </tr>
    </table>
</body>
</html>
        '''

        return html

    @staticmethod
    def send_shipping_notification(order):
        """
        Send shipping notification email when order is shipped.
        Uses SendGrid Web API for reliable delivery.

        Args:
            order: StoreOrder instance with tracking information
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping shipping notification email")
            return False

        recipient_email = order.customer_email
        if not recipient_email and order.user:
            recipient_email = order.user.email

        if not recipient_email:
            logger.warning(f"No email address for order {order.id}")
            return False

        try:
            # Simple shipping notification
            html_content = f'''
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #0F172A; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #0F172A;">
        <tr>
            <td align="center" style="padding: 40px 20px;">
                <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width: 600px;">
                    <tr>
                        <td style="text-align: center; padding-bottom: 32px;">
                            <div style="font-size: 24px; font-weight: 700; color: #D4AF37;">JUNIOR GOLD MINING INTELLIGENCE</div>
                        </td>
                    </tr>
                    <tr>
                        <td style="background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%); border: 1px solid #334155; border-radius: 16px; padding: 32px; text-align: center;">
                            <div style="font-size: 48px; margin-bottom: 16px;">📦</div>
                            <h1 style="color: #F1F5F9; font-size: 28px; margin: 0 0 16px 0;">Your Order Has Shipped!</h1>
                            <p style="color: #94A3B8; margin: 0 0 24px 0;">Order #{order.id} is on its way to you.</p>

                            {f'<div style="background: #0F172A; border: 1px solid #334155; border-radius: 8px; padding: 16px; margin-bottom: 24px;"><div style="color: #64748B; font-size: 12px; text-transform: uppercase; margin-bottom: 8px;">Tracking Number</div><div style="color: #D4AF37; font-family: monospace; font-size: 18px;">{escape(order.tracking_number)}</div></div>' if order.tracking_number else ''}

                            <a href="https://juniorminingintelligence.com/account/orders" style="display: inline-block; background: linear-gradient(135deg, #D4AF37 0%, #B8860B 100%); color: #0F172A; text-decoration: none; padding: 14px 32px; border-radius: 8px; font-weight: 600;">
                                Track Your Order
                            </a>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>
            '''

            text_content = html_unescape(strip_tags(html_content))

        except Exception as e:
            logger.error(f"Failed to render shipping notification for order {order.id}: {str(e)}")
            return False

        return EmailService._send_html(
            recipient_email, f"Your Order #{order.id} Has Shipped!", html_content, text_content,
            f"shipping notification email for order {order.id}",
        )

    @staticmethod
    def send_subscription_confirmation(subscription, user, company):
        """
        Send subscription confirmation email when user becomes a company representative.
        Uses SendGrid Web API for reliable delivery.

        Args:
            subscription: CompanySubscription instance
            user: User who subscribed
            company: Company being represented
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping subscription confirmation email")
            return False

        recipient_email = user.email
        if not recipient_email:
            logger.warning(f"No email address for user {user.id}")
            return False

        try:
            # Calculate trial end date for display
            trial_end_str = ""
            if subscription.trial_end:
                trial_end_str = subscription.trial_end.strftime("%B %d, %Y")

            from django.utils import timezone as dj_timezone

            html_content = f'''
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Welcome to GoldVenture Company Portal</title>
</head>
<body style="margin: 0; padding: 0; background-color: #0F172A; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #0F172A;">
        <tr>
            <td align="center" style="padding: 40px 20px;">
                <table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width: 600px;">

                    <!-- Header -->
                    <tr>
                        <td style="text-align: center; padding-bottom: 32px;">
                            <div style="font-size: 24px; font-weight: 700; color: #D4AF37; letter-spacing: 1px;">
                                JUNIOR GOLD MINING INTELLIGENCE
                            </div>
                        </td>
                    </tr>

                    <!-- Main Card -->
                    <tr>
                        <td style="background: linear-gradient(135deg, #1E293B 0%, #0F172A 100%); border: 1px solid #334155; border-radius: 16px; padding: 32px;">

                            <!-- Success Icon -->
                            <div style="text-align: center; margin-bottom: 24px;">
                                <div style="display: inline-block; width: 64px; height: 64px; background: linear-gradient(135deg, #D4AF37 0%, #B8860B 100%); border-radius: 50%; line-height: 64px; font-size: 32px;">
                                    🏢
                                </div>
                            </div>

                            <!-- Title -->
                            <h1 style="color: #F1F5F9; font-size: 28px; text-align: center; margin: 0 0 8px 0;">
                                Welcome, Company Representative!
                            </h1>
                            <p style="color: #94A3B8; text-align: center; margin: 0 0 32px 0;">
                                You are now the official representative for <strong style="color: #D4AF37;">{escape(company.name)}</strong>
                            </p>

                            <!-- Subscription Details -->
                            <div style="background: #0F172A; border: 1px solid #334155; border-radius: 12px; padding: 24px; margin-bottom: 24px;">
                                <h3 style="color: #D4AF37; font-size: 16px; margin: 0 0 16px 0; text-transform: uppercase; letter-spacing: 1px;">
                                    Subscription Details
                                </h3>
                                <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                                    <tr>
                                        <td style="padding: 8px 0; color: #94A3B8; font-size: 14px;">Plan</td>
                                        <td style="padding: 8px 0; text-align: right; color: #F1F5F9; font-size: 14px; font-weight: 500;">Company Portal Access</td>
                                    </tr>
                                    <tr>
                                        <td style="padding: 8px 0; color: #94A3B8; font-size: 14px;">Price</td>
                                        <td style="padding: 8px 0; text-align: right; color: #F1F5F9; font-size: 14px; font-weight: 500;">$50/month</td>
                                    </tr>
                                    {f'<tr><td style="padding: 8px 0; color: #94A3B8; font-size: 14px;">Free Trial Until</td><td style="padding: 8px 0; text-align: right; color: #22C55E; font-size: 14px; font-weight: 500;">{trial_end_str}</td></tr>' if trial_end_str else ''}
                                </table>
                            </div>

                            <!-- What You Can Do -->
                            <div style="margin-bottom: 24px;">
                                <h3 style="color: #D4AF37; font-size: 16px; margin: 0 0 16px 0;">
                                    What You Can Do Now
                                </h3>
                                <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                                    <tr>
                                        <td style="padding: 12px 0; border-bottom: 1px solid #334155;">
                                            <div style="display: flex; align-items: center;">
                                                <span style="color: #22C55E; margin-right: 12px; font-size: 18px;">✓</span>
                                                <span style="color: #F1F5F9; font-size: 14px;">Upload company resources (reports, presentations, documents)</span>
                                            </div>
                                        </td>
                                    </tr>
                                    <tr>
                                        <td style="padding: 12px 0; border-bottom: 1px solid #334155;">
                                            <div style="display: flex; align-items: center;">
                                                <span style="color: #22C55E; margin-right: 12px; font-size: 18px;">✓</span>
                                                <span style="color: #F1F5F9; font-size: 14px;">Create investor financing opportunities</span>
                                            </div>
                                        </td>
                                    </tr>
                                    <tr>
                                        <td style="padding: 12px 0; border-bottom: 1px solid #334155;">
                                            <div style="display: flex; align-items: center;">
                                                <span style="color: #22C55E; margin-right: 12px; font-size: 18px;">✓</span>
                                                <span style="color: #F1F5F9; font-size: 14px;">Manage company profile and information</span>
                                            </div>
                                        </td>
                                    </tr>
                                    <tr>
                                        <td style="padding: 12px 0;">
                                            <div style="display: flex; align-items: center;">
                                                <span style="color: #22C55E; margin-right: 12px; font-size: 18px;">✓</span>
                                                <span style="color: #F1F5F9; font-size: 14px;">Engage with the investor community</span>
                                            </div>
                                        </td>
                                    </tr>
                                </table>
                            </div>

                            <!-- CTA Button -->
                            <div style="text-align: center; margin-top: 32px;">
                                <a href="https://juniorminingintelligence.com/companies/{company.id}"
                                   style="display: inline-block; background: linear-gradient(135deg, #D4AF37 0%, #B8860B 100%); color: #0F172A; text-decoration: none; padding: 14px 32px; border-radius: 8px; font-weight: 600; font-size: 16px;">
                                    Go to Company Portal
                                </a>
                            </div>

                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="text-align: center; padding-top: 32px;">
                            <p style="color: #64748B; font-size: 14px; margin: 0 0 8px 0;">
                                Need help? Contact us at support@juniorminingintelligence.com
                            </p>
                            <p style="color: #475569; font-size: 12px; margin: 0;">
                                © {dj_timezone.localdate().year} Junior Mining Intelligence. All rights reserved.
                            </p>
                        </td>
                    </tr>

                </table>
            </td>
        </tr>
    </table>
</body>
</html>
            '''

            text_content = html_unescape(strip_tags(html_content))

        except Exception as e:
            logger.error(f"Failed to render subscription confirmation email for company {company.id}: {str(e)}")
            return False

        return EmailService._send_html(
            recipient_email, f"Welcome! You're Now the Representative for {company.name}",
            html_content, text_content,
            f"subscription confirmation email for company {company.id} to {recipient_email}",
        )

    # ----------------------------------------------------------------------
    # Welcome / onboarding email
    # ----------------------------------------------------------------------

    @staticmethod
    def send_welcome_email(user):
        """
        Send the one-time welcome email to a new (or backfilled) user.

        Sent from info@juniorminingintelligence.com (not the noreply default)
        because the email invites replies. Returns True on success.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping welcome email")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        try:
            from django.template.loader import render_to_string

            first_name = (user.first_name or '').strip()
            # Build the greeting in Python rather than with a template {% if %}:
            # this HTML file is auto-formatted, which mangles multi-token tags.
            welcome_heading = (
                f"Welcome aboard, {first_name}!" if first_name else "Welcome aboard!"
            )
            # During the free beta the trial/upgrade framing would be a lie, so
            # a copy of the template with beta copy is used instead. The
            # original is untouched; delete the beta file at reactivation.
            from django.conf import settings as django_settings
            template_name = (
                'welcome_email_beta.html'
                if getattr(django_settings, 'BETA_FREE_ACCESS', False)
                else 'welcome_email_draft.html'
            )
            # Socrates is the email's first box, with three questions as
            # links (core/socrates_emails.py). Built in Python for the same
            # reason as the greeting; its links carry their own campaign,
            # which add_utm leaves alone.
            from core.socrates_emails import welcome_box_html
            # Counts in the copy are floors from one place (core/count_floors.py).
            from core.count_floors import FLOORS
            html_content = add_utm(
                render_to_string(
                    template_name,
                    {'first_name': first_name, 'welcome_heading': welcome_heading,
                     'socrates_box_html': welcome_box_html(user),
                     'floors': FLOORS},
                ),
                'welcome',
            )
            text_content = html_unescape(strip_tags(html_content))
        except Exception as e:
            logger.error(f"Failed to render welcome email to {recipient_email}: {str(e)}")
            return False

        # Welcome mail always comes from the monitored info@ inbox so replies
        # (feature requests, company-add requests) land somewhere a human reads.
        return EmailService._send_html(
            recipient_email, "Welcome to Junior Mining Intelligence — here's where to start",
            html_content, text_content, f"welcome email to {recipient_email}",
            from_email='info@juniorminingintelligence.com',
        )

    # ----------------------------------------------------------------------
    # Forgot password
    # ----------------------------------------------------------------------

    @staticmethod
    def send_password_reset(user, reset_url):
        """Email a one-hour password reset link. Returns True on success.

        Sent from the noreply default, not info@: replies to this message
        are not useful and the link must not look like a conversation.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping password reset email")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        try:
            from django.template.loader import render_to_string

            first_name = (user.first_name or '').strip()
            greeting = f"Hi {escape(first_name)}." if first_name else "Hi."
            expiry_minutes = int(getattr(settings, 'PASSWORD_RESET_TIMEOUT', 3600) // 60)

            html_content = render_to_string(
                'password_reset_email.html',
                {
                    'greeting': greeting,
                    'reset_url': reset_url,
                    'expiry_minutes': expiry_minutes,
                },
            )
            text_content = (
                f"{greeting} Someone asked to reset the password for the Junior "
                f"Mining Intelligence account on this email address. If that was "
                f"you, open this link (valid for {expiry_minutes} minutes, works "
                f"once):\n\n{reset_url}\n\nIf you did not ask for this, ignore "
                f"this email — your password has not changed."
            )
        except Exception as e:
            logger.error(f"Failed to render password reset email to user {user.pk}: {str(e)}")
            return False

        return EmailService._send_html(
            recipient_email, "Reset your Junior Mining Intelligence password",
            html_content, text_content, f"password reset email to user {user.pk}",
        )

    # ----------------------------------------------------------------------
    # Early-access comp grant expiry
    # ----------------------------------------------------------------------

    @staticmethod
    def send_grant_expiry_notice(user, subscription, days_left, promo_code=None):
        """Warn a comp-grant holder that their early access is about to lapse.

        Sent once per subscription, a few days out, by
        core.tasks.notify_expiring_comp_grants_task. Returns True on success.

        `promo_code` is optional: when a launch discount is configured the code
        is offered here, at the moment the loss of access is concrete.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping grant expiry notice")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        try:
            from django.template.loader import render_to_string

            first_name = (user.first_name or '').strip()
            greeting = (
                f"{first_name}, your early access is ending"
                if first_name
                else "Your early access is ending"
            )

            from django.utils import timezone as dj_timezone

            # Convert to the site's timezone before taking a date. Stored values
            # are UTC, and a grant expiring 00:05 UTC is the previous evening in
            # Toronto - reading .date() off the UTC value tells a customer their
            # access ends a day later than it does.
            expiry = subscription.trial_end or subscription.current_period_end
            expiry_local = dj_timezone.localtime(expiry) if expiry else None

            # Not strftime('%B %-d'): the no-pad flag is glibc-only and blows up
            # on Windows, where this gets exercised in development.
            expiry_date = (
                f"{expiry_local.strftime('%B')} {expiry_local.day}"
                if expiry_local
                else 'shortly'
            )

            # Phrase from calendar dates, not elapsed hours: a grant ending in
            # six hours rounds up to "1 day", which would read as "tomorrow"
            # when it actually ends today. Both sides are local dates so the
            # phrase always agrees with the date shown in the subject line.
            if expiry_local:
                delta_days = (expiry_local.date() - dj_timezone.localdate()).days
            else:
                delta_days = days_left

            if delta_days <= 0:
                days_phrase = ' — today'
            elif delta_days == 1:
                days_phrase = ' — tomorrow'
            else:
                days_phrase = f' — {delta_days} days from now'

            # Built here rather than with template {% if %}: these HTML files are
            # auto-formatted, which mangles multi-token template tags.
            discount_blurb = ''
            if promo_code:
                discount_blurb = (
                    '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" '
                    'style="background:#1e293b;border:1px solid #d4af37;border-radius:8px;'
                    'margin-bottom:24px;"><tr><td style="padding:18px 20px;">'
                    '<div style="color:#d4af37;font-size:11px;letter-spacing:1px;'
                    'text-transform:uppercase;margin-bottom:8px;">Early-access offer</div>'
                    '<div style="color:#94a3b8;font-size:14px;line-height:1.6;">'
                    'Use code <strong style="color:#f1f5f9;letter-spacing:1px;">'
                    f'{promo_code}</strong> at checkout to keep going at a discount. '
                    'Enter it on the payment page.'
                    '</div></td></tr></table>'
                )

            tier_name = subscription.get_tier_display().replace(' (Free)', '')
            expiry_sentence = (
                f'Your early-access {escape(tier_name)} plan ends on '
                f'<strong style="color:#f1f5f9">{escape(expiry_date)}</strong>'
                f'{escape(days_phrase)}. After that your account moves to '
                'Explorer, our free plan.'
            )

            # The free plan's daily Socrates cap, read rather than typed: the
            # template said "5 messages a day" until 2026-11-27, two months
            # after the cap became 3.
            from .entitlements import CHAT_LIMITS

            html_content = render_to_string(
                'grant_expiry_notice.html',
                {
                    'greeting': greeting,
                    'expiry_sentence': expiry_sentence,
                    'discount_blurb': discount_blurb,
                    'free_chat_limit': CHAT_LIMITS['explorer'],
                    'pricing_url': 'https://juniorminingintelligence.com/pricing',
                },
            )

            # The formatter re-wraps these templates, and a {{ }} broken across
            # a newline renders literally rather than substituting. Catch it
            # here instead of mailing "{{ days_phrase }}" to a customer.
            if '{{' in html_content or '{%' in html_content:
                logger.error(
                    "Grant expiry template rendered with unsubstituted tags; "
                    "not sending. Check for formatter-split template tags."
                )
                return False
            # strip_tags leaves entities as written ("&bull;", "&mdash;",
            # autoescape's "&#x27;"), which a plain-text part prints as is.
            text_content = html_unescape(strip_tags(html_content))
        except Exception as e:
            logger.error(
                f"Failed to render grant expiry notice to {recipient_email}: {str(e)}"
            )
            return False

        return EmailService._send_html(
            recipient_email, f"Your early access ends {expiry_date}",
            html_content, text_content,
            f"grant expiry notice to {recipient_email} (days_left: {days_left})",
            from_email='info@juniorminingintelligence.com',
        )

    # ----------------------------------------------------------------------
    # Weekly watchlist briefing
    # ----------------------------------------------------------------------

    @staticmethod
    def send_weekly_briefing(user, briefing, unsubscribe_url, recurring=None):
        """
        Send the weekly watchlist briefing email.

        Args:
            user: the recipient User
            briefing: the dict from core.views.dashboard.build_briefing()
            unsubscribe_url: a one-click unsubscribe URL for this user
            recurring: this week's "Ask this every Saturday" answers, from
                core.tasks_socrates.recurring_answers(); rendered as "Your
                Saturday questions". With an empty watchlist the email is that
                section alone.
        Returns True on success.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping weekly briefing")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        # CASL: a commercial message carries the sender's mailing address,
        # as the Friday report and the alerts digest do; none goes out
        # without it (added to this email 2026-11-03).
        postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
        if not postal_address:
            logger.error(
                "Weekly briefing not sent to user %s: OUTREACH_POSTAL_ADDRESS "
                "is required (CASL)", getattr(user, 'id', '?'),
            )
            return False

        try:
            html_content = add_utm(
                EmailService._render_weekly_briefing_html(
                    user, briefing, unsubscribe_url, recurring or [],
                    postal_address=postal_address,
                    first=EmailService.is_first_email(user, 'briefing'),
                ),
                # The sample week (a reader who watches nothing) is counted
                # apart, so its clicks can be read on their own.
                'saturday_sample' if briefing.get('sample') else 'saturday_briefing',
            )
            text_content = html_unescape(strip_tags(html_content))
            if briefing.get('sample'):
                subject = "Your Saturday briefing: five gold juniors, until you pick your own"
            else:
                subject = (
                    "Your Saturday watchlist briefing"
                    if briefing.get('has_watchlist')
                    else "Your Saturday questions, answered by Socrates"
                )

        except SoftTimeLimitExceeded:
            # The task's signal to stop, not a failed email.
            raise
        except Exception as e:
            logger.error(
                f"Failed to render weekly briefing to {recipient_email}: {str(e)}"
            )
            return False

        return EmailService._send_html(
            recipient_email, subject, html_content, text_content,
            f"weekly briefing email to {recipient_email}",
        )

    # ----------------------------------------------------------------------
    # Weekly industry report
    # ----------------------------------------------------------------------

    @staticmethod
    def send_weekly_industry_report(user, report, public_url, unsubscribe_url=''):
        """
        Send the Friday weekly industry report to a single user.

        Args:
            user: recipient User
            report: WeeklyIndustryReport instance (must have .html populated)
            public_url: absolute URL to the public archive page for this week
            unsubscribe_url: one-click unsubscribe URL for this user. The
                email is opt-out (default on since 2026-09-22), so this is a
                CASL requirement, not a courtesy: the send is refused without
                one, as it is without a postal address.
        Returns True on success.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping weekly industry report")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
        if not unsubscribe_url or not postal_address:
            logger.error(
                "Weekly industry report not sent to user %s: an unsubscribe URL "
                "and OUTREACH_POSTAL_ADDRESS are both required (CASL)",
                getattr(user, 'id', '?'),
            )
            return False

        try:
            html_content = report.html or ''
            # One question for Socrates about the week, under the summary
            # (core/socrates_emails.py). In the email only: the
            # stored report carries a comment there, which the PDF and the
            # browser view do not show. Left out on any failure; the report
            # still goes.
            # Above it since 2026-12-02, the reader's own week at their
            # watched companies (core/snapshot_watchlist.py). Each block is
            # left out on its own failure.
            watch_block = ''
            try:
                from core.snapshot_watchlist import watchlist_block_html
                watch_block = watchlist_block_html(user)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                logger.warning(
                    f"Snapshot watchlist block left out for user "
                    f"{getattr(user, 'id', '?')}: {e}"
                )
            # Under the Socrates block since 2026-12-05, the week's Phrase of
            # the Week when the editor has published it before the send
            # (core/phrase_of_the_week.py); nothing when not.
            phrase_block = ''
            try:
                from core.phrase_of_the_week import email_block_html
                phrase_block = email_block_html(report.week_ending)
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                logger.warning(f"Snapshot Phrase of the Week left out: {e}")
            try:
                from core.socrates_emails import inject_snapshot_block, snapshot_block_html
                html_content = inject_snapshot_block(
                    html_content, watch_block + snapshot_block_html(report, user) + phrase_block,
                )
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                logger.warning(
                    f"Snapshot Socrates block left out for user "
                    f"{getattr(user, 'id', '?')}: {e}"
                )
                if watch_block or phrase_block:
                    try:
                        from core.socrates_emails import inject_snapshot_block
                        html_content = inject_snapshot_block(html_content, watch_block + phrase_block)
                    except Exception:  # noqa: BLE001
                        pass
            # What is new on the platform, per member: the Daily Briefing's
            # announcements, so a feature is in the Snapshot for the same
            # window and stops once this member has used it.
            html_content = (
                EmailService._announcements_html(user) + html_content
            )
            if public_url:
                html_content = (
                    f'<div style="background:#faf6ec;border-left:3px solid #b8860b;'
                    f'padding:8px 12px;margin-bottom:12px;font-family:Helvetica,Arial,'
                    f'sans-serif;font-size:13px;">'
                    f'View this report in your browser: '
                    f'<a href="{public_url}">{public_url}</a></div>'
                ) + html_content

            # CASL footer: why they got it, how to stop it, who sent it.
            # Above it, how to quote the week (2026-12-11, the SEO audit's
            # area 6): the citation the report page's "Use these figures"
            # block offers, word for word, and a link to that block.
            footer = (
                f'<div style="margin-top:16px;padding-top:10px;border-top:1px solid '
                f'#ddd;font-family:Helvetica,Arial,sans-serif;font-size:11px;'
                f'color:#777;line-height:1.6;">'
                f'{snapshot_attribution_html(report.week_ending)}'
                f'You are receiving the Weekly Snapshot because you have a '
                f'Junior Mining Intelligence account. '
                f'<a href="{escape(unsubscribe_url)}" style="color:#555;">'
                f'Unsubscribe</a> &middot; '
                f'<a href="https://juniorminingintelligence.com/dashboard" '
                f'style="color:#555;">Manage on your dashboard</a><br>'
                f'Junior Mining Intelligence &middot; jmi.rocks &middot; {escape(postal_address)}'
                f'</div>'
            )
            # Keep the footer inside <body> so mail clients render it.
            if '</body>' in html_content:
                html_content = html_content.replace('</body>', footer + '</body>', 1)
            else:
                html_content += footer
            # Last, so the footer's dashboard link is tagged too; the
            # unsubscribe and /api/ browser-view links are left alone.
            html_content = add_utm(html_content, 'weekly_report')

            text_content = html_unescape(strip_tags(html_content)) + (
                f"\n\nUnsubscribe: {unsubscribe_url}\n"
                f"Junior Mining Intelligence (jmi.rocks), {postal_address}\n"
            )

            subject = (
                f'Weekly Snapshot — week ending {report.week_ending.isoformat()}'
            )
        except SoftTimeLimitExceeded:
            # The task's signal to stop, not a failed email.
            raise
        except Exception as e:
            logger.error(
                f"Failed to render weekly industry report to {recipient_email}: {e}"
            )
            return False

        return EmailService._send_html(
            recipient_email, subject, html_content, text_content,
            f"weekly industry report to {recipient_email}",
        )

    @staticmethod
    def _announcements_html(user, dark=False):
        """`user`'s current announcements (core.views.dashboard._announcements)
        as a block for the top of the Friday Snapshot; empty when there are
        none. A failure here leaves the block out and never stops the send.
        `dark` gives the Saturday briefing's version: a table row in that
        email's colours."""
        try:
            from core.views.dashboard import _announcements
            items = _announcements(user)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            logger.warning(
                f"Snapshot announcements left out for user "
                f"{getattr(user, 'id', '?')}: {e}"
            )
            return ''
        if not items:
            return ''
        if dark:
            rows = ''.join(
                f'<div style="margin-top:6px;color:#cbd5e1;">'
                f'<strong style="color:#f8fafc;">{escape(a["title"])}</strong> '
                f'<span style="color:#d4af37;font-size:11px;font-weight:700;">NEW</span><br>'
                f'{escape(a["text"])} '
                f'<a href="{escape(SITE_URL + a["href"])}" '
                f'style="color:#d4af37;font-weight:600;">{escape(a["cta"])} →</a>'
                f'</div>'
                for a in items
            )
            return (
                f'<tr><td style="padding:8px 32px 8px;">'
                f'<div style="background:#0f172a;border-left:3px solid #d4af37;'
                f'padding:10px 12px;font-size:13px;line-height:1.5;">'
                f'<div style="font-size:11px;font-weight:700;letter-spacing:.06em;'
                f'text-transform:uppercase;color:#d4af37;">'
                f'New on Junior Mining Intelligence</div>'
                f'{rows}</div></td></tr>'
            )
        rows = ''.join(
            f'<div style="margin-top:6px;">'
            f'<strong>{escape(a["title"])}</strong> '
            f'<span style="color:#b8860b;font-size:11px;font-weight:700;">NEW</span><br>'
            f'{escape(a["text"])} '
            f'<a href="{escape(SITE_URL + a["href"])}" '
            f'style="color:#8a6508;font-weight:600;">{escape(a["cta"])} →</a>'
            f'</div>'
            for a in items
        )
        return (
            f'<div style="background:#faf6ec;border-left:3px solid #b8860b;'
            f'padding:10px 12px;margin-bottom:12px;font-family:Helvetica,Arial,'
            f'sans-serif;font-size:13px;line-height:1.5;color:#333;">'
            f'<div style="font-size:11px;font-weight:700;letter-spacing:.06em;'
            f'text-transform:uppercase;color:#8a6508;">'
            f'New on Junior Mining Intelligence</div>'
            f'{rows}</div>'
        )

    @staticmethod
    def _signed_pct(v):
        """The report renderer's signed percent, one decimal, in the
        briefing email's colour span."""
        from core.reports.render import _fmt_pct
        if v is None:
            return '—'
        color = '#34d399' if v > 0 else '#f87171' if v < 0 else '#94a3b8'
        return f'<span style="color:{color};font-weight:700;">{_fmt_pct(round(v, 1))}</span>'

    @staticmethod
    def _clip(text, limit=220):
        """`text` cut at a word boundary to about `limit` characters."""
        text = ' '.join((text or '').split())
        if len(text) <= limit:
            return text
        return text[:limit].rsplit(' ', 1)[0].rstrip(',;:.') + '…'

    @staticmethod
    def _conviction_line(conviction, company_id):
        """The insider conviction score (0-100, 50 = no lean) as one small
        line linking to the profile's Insiders tab. Empty without a score."""
        if not conviction or conviction.get('score') is None:
            return ''
        score = conviction['score']
        color = '#34d399' if score >= 60 else '#f87171' if score <= 40 else '#94a3b8'
        label = escape(conviction.get('label') or '')
        days = conviction.get('window_days') or 90
        return (
            f'<div style="color:#94a3b8;font-size:12px;margin-top:5px;">'
            f'<a href="{SITE_URL}/companies/{company_id}?tab=insiders" '
            f'style="color:#94a3b8;text-decoration:none;">Insider conviction: '
            f'<strong style="color:{color};">{score}</strong>'
            f'{" · " + label if label else ""} ({days} days)</a></div>'
        )

    # ----------------------------------------------------------------------
    # Daily watchlist alerts digest (core/tasks_alerts.py)
    # ----------------------------------------------------------------------

    @staticmethod
    def send_watchlist_alerts(user, digest, unsubscribe_url):
        """
        Send one user's daily watchlist alerts digest.

        Args:
            user: recipient User (email_alerts_enabled)
            digest: the dict from core.tasks_alerts.collect_alerts()
            unsubscribe_url: one-click unsubscribe URL for this user
        The digest is on by default since 2026-12-08, and every commercial message needs an
        unsubscribe link and the sender's postal address (CASL): the send is
        refused without either, as the Friday report's is. Returns True on
        success.
        """
        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping watchlist alerts")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
        if not unsubscribe_url or not postal_address:
            logger.error(
                "Watchlist alerts not sent to user %s: an unsubscribe URL and "
                "OUTREACH_POSTAL_ADDRESS are both required (CASL)",
                getattr(user, 'id', '?'),
            )
            return False

        html_content = add_utm(
            EmailService._render_watchlist_alerts_html(
                user, digest, unsubscribe_url, postal_address,
                first=EmailService.is_first_email(user, 'alerts'),
            ),
            'alerts_digest',
        )
        text_content = html_unescape(strip_tags(html_content)) + (
            f"\n\nUnsubscribe: {unsubscribe_url}\n"
            f"Junior Mining Intelligence (jmi.rocks), {postal_address}\n"
        )
        return EmailService._send_html(
            recipient_email, EmailService.watchlist_alerts_subject(digest),
            html_content, text_content, log_label=f'watchlist alerts to user {user.pk}',
        )

    # ----------------------------------------------------------------------
    # The first-question note (core/socrates_emails.py)
    # ----------------------------------------------------------------------

    @staticmethod
    def send_first_question_note(user, unsubscribe_url):
        """
        Send one account the note about Socrates: sent once, two days after
        sign-up, to an account that has not asked him anything.

        A commercial message to an account holder, so it needs what the
        Friday report needs (CASL): an unsubscribe link, here one that stops
        every email, and the sender's postal address. The send is refused
        without either. From the monitored info@ inbox, as the welcome email
        is: a reply lands with a person. Returns True on success.
        """
        from core import socrates_emails

        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping first-question note")
            return False

        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
        if not unsubscribe_url or not postal_address:
            logger.error(
                "First-question note not sent to user %s: an unsubscribe URL "
                "and OUTREACH_POSTAL_ADDRESS are both required (CASL)",
                getattr(user, 'id', '?'),
            )
            return False

        try:
            # Its links carry their own campaign; add_utm has nothing to add
            # and leaves the unsubscribe link alone.
            html_content = add_utm(
                socrates_emails.note_html(user, unsubscribe_url, postal_address),
                socrates_emails.CAMPAIGN_NOTE,
            )
            text_content = socrates_emails.note_text(user, unsubscribe_url, postal_address)
            subject = socrates_emails.note_subject(user)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            logger.error(f"Failed to render first-question note for user {user.pk}: {e}")
            return False

        return EmailService._send_html(
            recipient_email, subject, html_content, text_content,
            log_label=f'first-question note to user {user.pk}',
            from_email=socrates_emails.NOTE_FROM,
        )

    @staticmethod
    def send_cap_reminder(reminder, unsubscribe_url):
        """
        Send the one note a reader asked for at the day's cap ("Email me when
        I can ask again", core/socrates_cap.py): their questions are back,
        with the one that was kept for them as a link that types it in.

        Asked for by the reader, once, so it does not wait on any of the
        three email switches; it still carries the unsubscribe link and the
        sender's postal address, and the send is refused without either, as
        the first-question note's is. From the monitored info@ inbox.
        Returns True on success.
        """
        from core import socrates_cap, socrates_emails

        if not EmailService.is_configured():
            logger.warning("Email not configured, skipping cap reminder")
            return False

        user = reminder.user
        recipient_email = getattr(user, 'email', None)
        if not recipient_email:
            logger.warning(f"No email address for user {getattr(user, 'id', '?')}")
            return False

        postal_address = os.getenv('OUTREACH_POSTAL_ADDRESS', '').strip()
        if not unsubscribe_url or not postal_address:
            logger.error(
                "Cap reminder not sent to user %s: an unsubscribe URL and "
                "OUTREACH_POSTAL_ADDRESS are both required (CASL)",
                getattr(user, 'id', '?'),
            )
            return False

        try:
            # Its one link carries its own campaign; add_utm has nothing to
            # add and leaves the unsubscribe link alone.
            html_content = add_utm(
                socrates_cap.reminder_html(reminder, unsubscribe_url, postal_address),
                socrates_cap.CAMPAIGN_REMINDER,
            )
            text_content = socrates_cap.reminder_text(reminder, unsubscribe_url, postal_address)
            subject = socrates_cap.reminder_subject(reminder)
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            logger.error(f"Failed to render cap reminder for user {user.pk}: {e}")
            return False

        return EmailService._send_html(
            recipient_email, subject, html_content, text_content,
            log_label=f'cap reminder to user {user.pk}',
            from_email=socrates_emails.NOTE_FROM,
        )

    @staticmethod
    def _send_html(to_email, subject, html_content, text_content, log_label,
                   from_email=None, from_name='Junior Mining Intelligence'):
        """
        One SendGrid send; True on success.

        Every sender in this class goes through here (nine older ones each
        repeated the From parsing, Mail, send and error log until
        2026-11-04, and five fallback names had drifted to "Junior Gold
        Mining Intelligence"). From is DEFAULT_FROM_EMAIL ("Name <addr>" or
        a bare address, then named `from_name`) unless `from_email` is
        given. `html_content` None sends plain text only. A Celery soft
        time limit raised mid-send is re-raised, not logged as a failed
        email: the calling task's loop stops on it instead of running on
        until the hard limit.
        """
        try:
            from sendgrid import SendGridAPIClient
            from sendgrid.helpers.mail import Mail, Email, To, Content, HtmlContent

            if from_email is None:
                from_email_setting = getattr(
                    settings, 'DEFAULT_FROM_EMAIL',
                    'noreply@juniorminingintelligence.com',
                )
                if '<' in from_email_setting and '>' in from_email_setting:
                    from_email = from_email_setting.split('<')[1].split('>')[0].strip()
                    from_name = from_email_setting.split('<')[0].strip() or from_name
                else:
                    from_email = from_email_setting

            message = Mail(
                from_email=Email(from_email, from_name),
                to_emails=To(to_email),
                subject=subject,
                plain_text_content=Content('text/plain', text_content),
                **({'html_content': HtmlContent(html_content)} if html_content else {}),
            )
            response = SendGridAPIClient(_get_sendgrid_api_key()).send(message)
            logger.info(f"Sent {log_label} (status: {response.status_code})")
            return True
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            logger.error(f"Failed to send {log_label}: {e}")
            return False

    @staticmethod
    def watchlist_alerts_subject(digest):
        """'Watchlist alerts: ABC, DEF and 2 more' — the companies with news,
        busiest first, so the inbox line says whose day it was."""
        names = [c['ticker'] or c['name'] for c in digest.get('companies', [])]
        if not names:
            return 'Your watchlist alerts'
        shown = ', '.join(names[:2])
        more = len(names) - 2
        return f"Watchlist alerts: {shown}{f' and {more} more' if more > 0 else ''}"

    # Both watchlist emails are on by default since 2026-12-08 (the owner's
    # decision; CLAUDE.md "Watchlist emails on by default"). A reader's first
    # email of each kind says why it came and how to stop it, at the top.
    FIRST_EMAIL_NOTICE = {
        'alerts': ("Since December 8, 2026, watchlist emails are on by default: an evening "
                   "email on a day something is recorded at the companies you watch, none "
                   "on a quiet day. This is your first."),
        'briefing': ("Since December 8, 2026, watchlist emails are on by default: this "
                     "Saturday round-up of the companies you watch. This is your first."),
        'briefing_sample': ("Since December 8, 2026, the Saturday email is on by default for "
                            "every account. This is your first."),
    }

    @staticmethod
    def is_first_email(user, kind):
        """True when `user` has never been sent an email of this
        WeeklyMailLog kind ('alerts', 'briefing'). Never raises: unknown is
        not first."""
        try:
            from core.models.users import WeeklyMailLog
            return not WeeklyMailLog.objects.filter(user=user, kind=kind).exists()
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _first_email_notice_html(kind, unsubscribe_url):
        from django.utils.html import escape
        text = EmailService.FIRST_EMAIL_NOTICE[kind]
        return f'''
        <tr><td style="padding:8px 32px 4px;">
          <div style="border:1px solid #d4af37;border-radius:10px;padding:12px 14px;
                      background:#1a1708;color:#e2e8f0;font-size:13px;line-height:1.55;">
            {escape(text)} Don&#39;t want it?
            <a href="{escape(unsubscribe_url)}" style="color:#d4af37;font-weight:700;">Switch it off</a>
            with one click, or choose in
            <a href="{SITE_URL}/account/notifications" style="color:#d4af37;">notification settings</a>.
          </div>
        </td></tr>'''

    @staticmethod
    def _render_watchlist_alerts_html(user, digest, unsubscribe_url, postal_address, first=False):
        """The digest as dark, inline-styled HTML, matching the Saturday
        briefing: one block per company, its events in a fixed order (price
        move, financings, insider trades, releases)."""
        first_name = (user.get_full_name() or user.username or 'there').split(' ')[0]
        day_label = digest.get('date_label') or ''

        blocks = ''
        for c in digest.get('companies', []):
            lines = ''
            move = c.get('price_move')
            if move:
                lines += (
                    f'<div style="font-size:13px;color:#e2e8f0;margin-top:6px;">'
                    f'Closed at {move["close"]:.3f} {escape(move["currency"])}, '
                    f'{EmailService._signed_pct(move["change_pct"])} on the day '
                    f'<span style="color:#64748b;">(previous close {move["previous_close"]:.3f}, '
                    f'{escape(move["previous_date"])})</span></div>'
                )
            for f in c.get('financings', []):
                lines += (
                    f'<div style="font-size:13px;color:#d4af37;margin-top:6px;">'
                    f'{escape(f["text"])}</div>'
                )
            for t in c.get('insiders', []):
                color = '#34d399' if t['is_buy'] else '#f87171'
                lines += (
                    f'<div style="font-size:13px;color:#cbd5e1;margin-top:6px;">'
                    f'<span style="color:{color};font-weight:600;">'
                    f'{"Insider buy" if t["is_buy"] else "Insider sell"}</span> · '
                    f'{escape(t["text"])}</div>'
                )
            # New technical reports and filings (2026-12-02).
            for d in c.get('documents', []):
                doc_title = escape(EmailService._clip(d.get('title') or d['kind'], 140))
                href = d.get('url') or ''
                if href.startswith(('http://', 'https://')):
                    doc_title = (f'<a href="{escape(href)}" style="color:#f1f5f9;'
                                 f'text-decoration:none;">{doc_title}</a>')
                dated = (f' <span style="color:#64748b;font-size:12px;">{escape(d["date"])}</span>'
                         if d.get('date') else '')
                lines += (
                    f'<div style="font-size:13px;color:#f1f5f9;margin-top:6px;line-height:1.5;">'
                    f'<span style="color:#93c5fd;font-weight:600;">{escape(d["kind"])}</span> · '
                    f'{doc_title}{dated}</div>'
                )
            for n in c.get('news', []):
                title = escape(n['title'])
                href = email_href(n.get('url'), c.get('website') or '')
                if href:
                    title = (f'<a href="{escape(href)}" style="color:#f1f5f9;'
                             f'text-decoration:none;">{title}</a>')
                summary = (
                    f'<div style="color:#94a3b8;font-size:12px;line-height:1.5;margin-top:2px;">'
                    f'{escape(EmailService._clip(n["summary"]))}</div>'
                    if n.get('summary') else ''
                )
                lines += (
                    f'<div style="font-size:13px;color:#f1f5f9;margin-top:8px;line-height:1.5;">'
                    f'{title} <span style="color:#64748b;font-size:12px;">'
                    f'{escape(n["date"])}</span>{summary}</div>'
                )
            blocks += f'''
            <tr><td style="padding:14px 0;border-bottom:1px solid #1e293b;">
              <div style="font-size:15px;">
                <a href="{SITE_URL}/companies/{c["company_id"]}"
                   style="color:#f8fafc;font-weight:600;text-decoration:none;">{escape(c["name"])}</a>
                <span style="color:#64748b;font-size:13px;">&nbsp;{escape(c.get("ticker") or "")}</span>
              </div>
              {lines}
            </td></tr>'''

        withheld = ''
        if digest.get('insider_values_withheld'):
            withheld = (
                '<p style="color:#64748b;font-size:12px;margin:8px 0 0;">'
                'Insider trade values are shown on the Prospector plan.</p>'
            )

        return f'''<!doctype html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#0f172a;font-family:system-ui,-apple-system,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background:#0f172a;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="600" cellpadding="0" cellspacing="0"
             style="max-width:600px;background:#111827;border:1px solid #1e293b;
                    border-radius:16px;overflow:hidden;">
        <tr><td style="padding:28px 32px 8px;">
          <div style="color:#d4af37;font-size:12px;letter-spacing:2px;
                      text-transform:uppercase;">Watchlist alerts · {escape(day_label)}</div>
          <div style="color:#ffffff;font-size:20px;font-weight:700;margin-top:6px;">
            {escape(first_name)}, here is what changed at your watched companies.
          </div>
          <p style="color:#64748b;font-size:12px;margin:8px 0 0;">
            Recorded on the platform since {escape(digest.get('since_label') or 'your last alert')}.
            Prices are the day&#39;s closes.
          </p>
        </td></tr>
        {EmailService._first_email_notice_html('alerts', unsubscribe_url) if first else ''}
        <tr><td style="padding:8px 32px 16px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            {blocks}
          </table>
          {withheld}
        </td></tr>
        <tr><td style="padding:8px 32px 28px;" align="center">
          <a href="{SITE_URL}/dashboard"
             style="display:inline-block;background:#d4af37;color:#0f172a;
                    font-weight:700;font-size:14px;text-decoration:none;
                    padding:12px 28px;border-radius:10px;">
            Open your dashboard →
          </a>
        </td></tr>
        <tr><td style="padding:20px 32px;background:#0c1322;
                       border-top:1px solid #1e293b;">
          <p style="color:#64748b;font-size:12px;margin:0;line-height:1.6;">
            You're receiving this because watchlist alerts are on for your Junior
            Mining Intelligence account (on by default since December 8, 2026).<br>
            <a href="{escape(unsubscribe_url)}" style="color:#94a3b8;">Unsubscribe</a>
            &nbsp;·&nbsp;
            <a href="{SITE_URL}/account/notifications" style="color:#94a3b8;">Choose what the alerts include</a><br>
            Junior Mining Intelligence &middot; jmi.rocks &middot; {escape(postal_address)}
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>'''

    @staticmethod
    def _render_briefing_indexes_html(indexes, window_days):
        """The JMI index strip for the weekly briefing email: one row per
        index with its level and the week's change, and the one-paragraph
        introduction while an index is new. Empty when there are no rows."""
        from django.utils.html import escape

        if not indexes:
            return ''
        rows = ''
        for ix in indexes:
            label = escape(ix.get('name') or ix.get('code') or '')
            if ix.get('is_new'):
                label += (' <span style="color:#d4af37;font-size:10px;letter-spacing:1px;'
                          'text-transform:uppercase;">new</span>')
            meta = f'{ix.get("members", 0)} members'
            if ix.get('small_sample'):
                meta += ', equal-weighted'
            rows += (
                f'<tr>'
                f'<td style="padding:6px 0;border-bottom:1px solid #1e293b;font-size:13px;">'
                f'<a href="https://juniorminingintelligence.com/indexes/{escape(ix.get("code", ""))}" '
                f'style="color:#f8fafc;text-decoration:none;font-weight:600;">{label}</a>'
                f'<span style="color:#64748b;font-size:11px;">&nbsp;&nbsp;{meta}</span></td>'
                f'<td align="right" style="padding:6px 0;border-bottom:1px solid #1e293b;'
                f'font-size:13px;color:#e2e8f0;font-variant-numeric:tabular-nums;">'
                f'{ix.get("level", 0):,.1f}</td>'
                f'<td align="right" style="padding:6px 0 6px 14px;border-bottom:1px solid #1e293b;'
                f'font-size:13px;">{EmailService._signed_pct(ix.get("week_change_pct"))}</td>'
                f'</tr>'
            )
        intro = ''
        if any(ix.get('is_new') for ix in indexes):
            base = next((ix.get('base_label') for ix in indexes if ix.get('code') == 'jmi'), None) \
                or indexes[0].get('base_label') or ''
            intro = (
                '<p style="color:#94a3b8;font-size:12px;line-height:1.6;margin:8px 0 0;">'
                'New: the JMI indexes track Canadian junior miners on the TSX, TSX-V and '
                'CSE by commodity, built from the platform&#39;s own closes and set to '
                f'{escape(base)}. Each company above is also measured against '
                'its own index. '
                '<a href="https://juniorminingintelligence.com/indexes/methodology" '
                'style="color:#d4af37;">How they are built</a>.</p>'
            )
        return f'''
        <!-- JMI indexes -->
        <tr><td style="padding:4px 32px 16px;">
          <div style="color:#d4af37;font-size:11px;letter-spacing:2px;
                      text-transform:uppercase;margin-bottom:6px;">
            JMI indexes · {window_days}-day change
          </div>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            {rows}
          </table>
          {intro}
        </td></tr>'''

    @staticmethod
    def _render_recurring_answers_html(recurring):
        """The "Your Saturday questions" section: each "Ask this every Saturday"
        dialogue's question, its answer as simple HTML cut to about
        RECURRING_ANSWER_CHARS with a link to the full dialogue, and how many
        sources it rested on. Empty when there are none."""
        if not recurring:
            return ''
        items = ''
        for row in recurring:
            body, truncated = _markdown_email_html(row.get('answer') or '', RECURRING_ANSWER_CHARS)
            path = row.get('url') or '/ask-socrates'
            full_url = escape(path if path.startswith('http') else f'{SITE_URL}{path}')
            # What the answer rested on: not the investor-tool links or the
            # "checked" rows (what was consulted, found or not).
            n_sources = sum(1 for s in (row.get('sources') or [])
                            if s.get('kind') not in ('tool', 'checked'))
            meta = [f'{n_sources} source{"" if n_sources == 1 else "s"}']
            if row.get('company'):
                meta.insert(0, escape(row['company']))
            if row.get('partial'):
                meta.append('partial answer')
            items += f'''
            <tr><td style="padding:14px 0;border-bottom:1px solid #1e293b;">
              <div style="color:#f8fafc;font-size:14px;font-weight:600;line-height:1.5;">
                {escape(row.get('question') or row.get('title') or '')}
              </div>
              <div style="color:#64748b;font-size:12px;margin-top:2px;">{' · '.join(meta)}</div>
              <div style="color:#cbd5e1;font-size:13px;line-height:1.6;margin-top:8px;">{body}</div>
              <div style="margin-top:8px;font-size:13px;">
                <a href="{full_url}" style="color:#d4af37;text-decoration:none;">
                  {'Read the full answer' if truncated else 'Open the dialogue'} →</a>
              </div>
            </td></tr>'''
        return f'''
        <!-- recurring Socrates questions -->
        <tr><td style="padding:8px 32px 16px;">
          <div style="color:#d4af37;font-size:11px;letter-spacing:2px;
                      text-transform:uppercase;margin-bottom:4px;">
            Your Saturday questions
          </div>
          <p style="color:#64748b;font-size:12px;margin:0 0 4px;">
            Asked again on Saturday because you chose &ldquo;Ask this every Saturday&rdquo;.
          </p>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            {items}
          </table>
        </td></tr>'''

    @staticmethod
    def _render_weekly_briefing_html(user, briefing, unsubscribe_url, recurring=(),
                                     postal_address='', first=False):
        """Render the weekly briefing email as dark-themed, inline-styled HTML.
        Without a watchlist (sent only when `recurring` has answers) it is
        the "Your Saturday questions" section alone."""
        from django.utils.html import escape

        first_name = (
            (user.get_full_name() or user.username or 'there').split(' ')[0]
        )
        has_watchlist = bool(briefing.get('has_watchlist'))
        # A reader who watches no company gets the sample list's week
        # (tasks.send_weekly_briefings_task, SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST).
        sample = bool(briefing.get('sample'))
        sample_list = briefing.get('watchlist_name') or 'five companies'
        sample_list = sample_list[:1].lower() + sample_list[1:]
        questions_html = EmailService._render_recurring_answers_html(recurring)
        stats = briefing.get('stats', {}) or {}
        headline = briefing.get('headline') or ''
        active = [
            c for c in briefing.get('companies', []) if c.get('has_activity')
        ][:8]
        dash_url = 'https://juniorminingintelligence.com/dashboard'

        # Stat line
        stat_bits = [
            f"{stats.get('movers_up', 0)} up",
            f"{stats.get('movers_down', 0)} down",
            f"{stats.get('news_count', 0)} news",
        ]
        if stats.get('financing_count'):
            stat_bits.append(f"{stats['financing_count']} financings")

        # Company rows
        rows = ''
        for c in active:
            price = c.get('price') or {}
            chg_html = ''
            cp = price.get('change_pct')
            if cp is not None:
                color = '#34d399' if cp > 0 else '#f87171' if cp < 0 else '#94a3b8'
                chg_html = (
                    f'<span style="color:{color};font-weight:700;">'
                    f'{"+" if cp > 0 else ""}{cp:.1f}%</span>'
                )
            news_html = ''.join(
                f'<li style="margin:3px 0;color:#cbd5e1;font-size:13px;">'
                f'{escape(n["title"])}'
                + (
                    f'<div style="color:#94a3b8;font-size:12px;line-height:1.5;margin-top:2px;">'
                    f'{escape(EmailService._clip(n["summary"]))}</div>'
                    if n.get('summary') else ''
                )
                + '</li>'
                for n in c.get('news', [])[:3]
            )
            extras = []
            if c.get('financings'):
                extras.append(f'{len(c["financings"])} new financing(s)')
            if c.get('documents'):
                extras.append(f'{len(c["documents"])} new report(s)')
            extra_html = (
                f'<div style="color:#d4af37;font-size:12px;margin-top:5px;">'
                f'{" · ".join(extras)}</div>' if extras else ''
            )
            # The company's week against its own JMI index.
            vs = c.get('index') or {}
            vs_html = ''
            if vs.get('index_pct') is not None:
                vs_html = (
                    f'<div style="color:#94a3b8;font-size:12px;margin-top:5px;">'
                    f'vs {escape(vs.get("short_name") or vs.get("name") or "its index")}: '
                    f'{EmailService._signed_pct(vs.get("company_pct"))} against the index&#39;s '
                    f'{EmailService._signed_pct(vs.get("index_pct"))}</div>'
                )
            conviction_html = EmailService._conviction_line(
                c.get('conviction'), c['company_id'],
            )
            rows += f'''
            <tr><td style="padding:14px 0;border-bottom:1px solid #1e293b;">
              <div style="font-size:15px;">
                <a href="https://juniorminingintelligence.com/companies/{c["company_id"]}"
                   style="color:#f8fafc;font-weight:600;text-decoration:none;">
                   {escape(c["name"])}</a>
                <span style="color:#64748b;font-size:13px;">&nbsp;{escape(c.get("ticker", ""))}</span>
                &nbsp;&nbsp;{chg_html}
              </div>
              {f'<ul style="margin:6px 0 0;padding-left:20px;">{news_html}</ul>' if news_html else ''}
              {extra_html}
              {vs_html}
              {conviction_html}
            </td></tr>'''

        if not active:
            rows = (
                '<tr><td style="padding:16px 0;color:#94a3b8;font-size:14px;">'
                + ('A quiet week across these companies — no major moves or news.' if sample
                   else 'A quiet week across your watchlist — no major moves or news.')
                + '</td></tr>'
            )

        indexes_html = EmailService._render_briefing_indexes_html(
            briefing.get('indexes') or [], briefing.get('window_days') or 7,
        )

        sample_html = f'''
        <tr><td style="padding:8px 32px 4px;">
          <p style="color:#cbd5e1;font-size:14px;line-height:1.6;margin:0;">
            You don&#39;t watch any companies yet, so this week&#39;s email shows
            {escape(sample_list)}.
            Pick your metals on your dashboard and next Saturday&#39;s is about
            the companies you choose.
          </p>
        </td></tr>''' if sample else ''

        watchlist_html = f'''
        <!-- headline -->
        <tr><td style="padding:8px 32px 16px;">
          <p style="color:#e2e8f0;font-size:15px;line-height:1.6;margin:0;">
            {escape(headline)}
          </p>
          <p style="color:#64748b;font-size:12px;margin:12px 0 0;">
            {escape(' · '.join(stat_bits))} · across
            {'these ' if sample else ''}{briefing.get('company_count', 0)}
            {'companies' if sample else 'watched companies'}
          </p>
        </td></tr>
        {indexes_html}
        <!-- companies -->
        <tr><td style="padding:8px 32px 16px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
            {rows}
          </table>
        </td></tr>''' if has_watchlist else ''

        return f'''<!doctype html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#0f172a;font-family:system-ui,-apple-system,sans-serif;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
         style="background:#0f172a;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="600" cellpadding="0" cellspacing="0"
             style="max-width:600px;background:#111827;border:1px solid #1e293b;
                    border-radius:16px;overflow:hidden;">
        <!-- header -->
        <tr><td style="padding:28px 32px 8px;">
          <div style="color:#d4af37;font-size:12px;letter-spacing:2px;
                      text-transform:uppercase;">Your Weekly Briefing</div>
          <div style="color:#ffffff;font-size:22px;font-weight:700;margin-top:6px;">
            Good morning, {escape(first_name)}.
          </div>
        </td></tr>
        {EmailService._first_email_notice_html('briefing_sample' if sample else 'briefing', unsubscribe_url) if first and has_watchlist else ''}
        {EmailService._announcements_html(user, dark=True)}
        {sample_html}
        {watchlist_html}
        {questions_html}
        <!-- CTA -->
        <tr><td style="padding:8px 32px 28px;" align="center">
          <a href="{dash_url}"
             style="display:inline-block;background:#d4af37;color:#0f172a;
                    font-weight:700;font-size:14px;text-decoration:none;
                    padding:12px 28px;border-radius:10px;">
            {'Pick your metals →' if sample else 'Open your full dashboard →'}
          </a>
        </td></tr>
        <!-- footer -->
        <tr><td style="padding:20px 32px;background:#0c1322;
                       border-top:1px solid #1e293b;">
          <p style="color:#64748b;font-size:12px;margin:0;line-height:1.6;">
            You're receiving this because the weekly briefing is on for your
            Junior Mining Intelligence account (on by default since December 8, 2026).<br>
            <a href="{unsubscribe_url}" style="color:#94a3b8;">Unsubscribe</a>
            &nbsp;·&nbsp;
            <a href="{SITE_URL}/account/notifications" style="color:#94a3b8;">Notification settings</a><br>
            Junior Mining Intelligence &middot; jmi.rocks &middot; {escape(postal_address)}
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>'''
